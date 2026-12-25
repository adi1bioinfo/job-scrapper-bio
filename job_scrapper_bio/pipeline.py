"""End-to-end scraping, filtering, deduplication, geo-sorting, and dual local export."""

from __future__ import annotations

import json
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from jobspy.records import FIELDS as JOBSPY_FIELDS
from jobspy.records import dumps
from jobspy.util import configure_logging

from job_scrapper_bio.ats import (
    fetch_ashby,
    fetch_greenhouse,
    fetch_himalayas,
    fetch_lever,
    fetch_workday,
)
from job_scrapper_bio.boards import looks_like_india, run_jobspy_boards
from job_scrapper_bio.generic import fetch_generic_careers
from job_scrapper_bio.http_client import sanitize_error
from job_scrapper_bio.linkedin_posts import fetch_linkedin_hiring_posts
from job_scrapper_bio.loader import load_sources
from job_scrapper_bio.models import CompanySource, CrawlStatus, JobRecord, SourceKind
from job_scrapper_bio.resume import (
    build_summary_dataframe,
    discover_resume_pdf,
    extract_resume_text,
)

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_US_STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN",
    "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV",
    "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN",
    "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC",
}
_COUNTRY_ALIASES = {
    "us": "united states",
    "usa": "united states",
    "united states of america": "united states",
    "uk": "united kingdom",
    "great britain": "united kingdom",
    "england": "united kingdom",
    "uae": "united arab emirates",
}


def neutralize_csv_cell(value: object) -> object:
    """Prefix leading spreadsheet-formula characters with a single quote."""
    if isinstance(value, str) and value and value[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value


def sanitize_dataframe_for_csv(df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of df safe against CSV formula injection when opened in Excel/Sheets."""
    safe_df = df.copy()
    for col in safe_df.columns:
        if pd.api.types.is_string_dtype(safe_df[col]) or safe_df[col].dtype == object:
            safe_df[col] = safe_df[col].map(neutralize_csv_cell)
    return safe_df


def _norm(text: str | None) -> str:
    return " ".join((text or "").strip().lower().split())


def matches_keywords(job: JobRecord, keywords: list[str]) -> bool:
    """Case-insensitive keyword match across title, description, requirements, skills, and experience."""
    if not keywords:
        return True
    haystack = " ".join(
        part
        for part in (
            job.title,
            job.description,
            job.skills,
            job.experience_range,
            job.job_function,
            job.job_level,
        )
        if part
    ).lower()
    return any(kw.lower() in haystack for kw in keywords if kw)


def matches_location(
    job: JobRecord,
    locations: list[str],
    *,
    include_remote: bool = True,
) -> bool:
    """Match configured locations, always keeping remote roles when include_remote is True."""
    if not locations:
        return True
    loc_text = (job.location or "").lower()
    if include_remote and (
        job.is_remote
        or any(tok in loc_text for tok in ("remote", "work from home", "wfh"))
    ):
        return True
    return any(loc.lower() in loc_text for loc in locations)


def deduplicate_jobs(jobs: list[JobRecord]) -> list[JobRecord]:
    """Deduplicate jobs by URL and by (title, company, location), keeping the highest-priority entry."""
    priority_sites = {"indeed", "linkedin", "glassdoor", "naukri", "zip_recruiter"}
    ordered = sorted(
        jobs,
        key=lambda j: (
            0
            if j.site in priority_sites
            else (1 if j.site.startswith(("greenhouse:", "lever:", "ashby:", "workday:")) else 2)
        ),
    )
    deduped: list[JobRecord] = []
    seen_urls: set[str] = set()
    seen_triples: set[tuple[str, str, str]] = set()

    for job in ordered:
        norm_url = job.job_url.rstrip("/").lower()
        triple = (_norm(job.title), _norm(job.company), _norm(job.location))
        if norm_url in seen_urls:
            continue
        if triple[0] and triple[1] and triple in seen_triples:
            continue
        seen_urls.add(norm_url)
        if triple[0] and triple[1]:
            seen_triples.add(triple)
        deduped.append(job)

    return deduped


def _location_sort_key(job: JobRecord) -> tuple[int, str, str, str, str, str]:
    """Sort key: (0=India cities alphabetically, 1=Other countries alphabetically, 2=Unspecified/Remote)."""
    loc = (job.location or "").strip()
    title_key = _norm(job.title)
    company_key = _norm(job.company)

    if looks_like_india(loc) or (not loc and job.site == "naukri"):
        parts = [p.strip() for p in loc.split(",") if p.strip()]
        # Strip trailing 'India' / state if present so city leads alphabetically
        city = parts[0].lower() if parts else "zzz_india"
        if city == "india":
            city = "zzz_india"
        return (0, "india", city, _norm(loc), company_key, title_key)

    if not loc or _norm(loc) in {"remote", "anywhere", "worldwide", "global"}:
        return (2, "zzz", "zzz", _norm(loc), company_key, title_key)

    lower = loc.lower()
    if lower.startswith("us ") or "united states" in lower or lower.endswith(", us") or lower.endswith(", usa"):
        city = loc.split(",")[0].strip().lower()
        return (1, "united states", city, _norm(loc), company_key, title_key)

    parts = [p.strip() for p in loc.split(",") if p.strip()]
    last = parts[-1] if parts else ""
    last_upper = last.upper()
    if last_upper in _US_STATE_CODES:
        country = "united states"
    else:
        country = _COUNTRY_ALIASES.get(last.lower(), last.lower())
    city = parts[0].lower() if parts else ""
    if city == country:
        city = "zzz_" + city
    return (1, country, city, _norm(loc), company_key, title_key)


def sort_jobs_india_first(jobs: list[JobRecord]) -> list[JobRecord]:
    """Sort jobs with Indian cities alphabetically first, then other countries alphabetically."""
    return sorted(jobs, key=_location_sort_key)


def _crawl_company_source(
    source: CompanySource,
    *,
    keywords: list[str],
    location_filter: list[str],
    include_remote: bool,
    filter_by_keywords: bool,
    timeout: int,
    description_format: str,
    fetch_details: bool,
) -> tuple[list[JobRecord], CrawlStatus]:
    if source.kind == SourceKind.NO_URL or not source.url:
        return [], CrawlStatus(
            company=source.company,
            url=source.url,
            kind=source.kind.value,
            status="no_url",
            detail=source.notes or "No URL provided in sources sheet",
        )

    if source.kind == SourceKind.JOBSPY_BOARD:
        return [], CrawlStatus(
            company=source.company,
            url=source.url,
            kind=source.kind.value,
            status="skipped",
            detail=f"Handled via JobSpy ({source.jobspy_site})",
        )

    try:
        if source.kind == SourceKind.GREENHOUSE:
            raw_jobs, code = fetch_greenhouse(
                source.company,
                source.url,
                timeout=timeout,
                description_format=description_format,
            )
            method = "greenhouse_api"
        elif source.kind == SourceKind.LEVER:
            raw_jobs, code = fetch_lever(
                source.company,
                source.url,
                timeout=timeout,
                description_format=description_format,
            )
            method = "lever_api"
        elif source.kind == SourceKind.ASHBY:
            raw_jobs, code = fetch_ashby(
                source.company,
                source.url,
                timeout=timeout,
                description_format=description_format,
            )
            method = "ashby_api"
        elif source.kind == SourceKind.WORKDAY:
            raw_jobs, code = fetch_workday(
                source.company,
                source.url,
                timeout=timeout,
                fetch_description=fetch_details,
                description_format=description_format,
            )
            method = "workday_cxs"
        elif source.kind == SourceKind.HIMALAYAS:
            raw_jobs, code = fetch_himalayas(
                source.company,
                source.url,
                timeout=timeout,
                description_format=description_format,
            )
            method = "himalayas_api"
        else:
            raw_jobs, code, method = fetch_generic_careers(
                source.company,
                source.url,
                timeout=timeout,
                description_format=description_format,
                fetch_details=fetch_details,
            )
    except Exception as exc:
        return [], CrawlStatus(
            company=source.company,
            url=source.url,
            kind=source.kind.value,
            status="error",
            detail=sanitize_error(exc),
        )

    if method == "blocked" or code in {401, 403, 406, 429}:
        return [], CrawlStatus(
            company=source.company,
            url=source.url,
            kind=source.kind.value,
            status="blocked",
            detail=f"HTTP {code} (site blocked automated request; check manually or via browser)",
        )

    filtered = [
        job
        for job in raw_jobs
        if (not filter_by_keywords or matches_keywords(job, keywords))
        and matches_location(job, location_filter, include_remote=include_remote)
    ]

    status_name = "ok" if filtered else ("empty" if not raw_jobs else "ok")
    detail = method if not source.notes else f"{method}; {source.notes}"
    return filtered, CrawlStatus(
        company=source.company,
        url=source.url,
        kind=source.kind.value,
        status=status_name,
        jobs_found=len(raw_jobs),
        jobs_matched=len(filtered),
        detail=detail,
    )


def load_config(config_path: str | Path) -> dict[str, Any]:
    """Load YAML pipeline configuration if present, else return defaults."""
    path = Path(config_path)
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError("config.yaml must contain a YAML mapping")
    return data


def _load_seen(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data) if isinstance(data, list) else set()
    except ValueError:
        return set()


def _save_seen(path: Path, urls: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(urls), indent=2), encoding="utf-8")


def save_jobs_file(df: pd.DataFrame, path: Path) -> Path:
    """Save DataFrame safely as .csv (formula-escaped), .json, or .jsonl."""
    import sys

    path.parent.mkdir(parents=True, exist_ok=True)
    target = path
    for attempt in range(2):
        lower = target.name.lower()
        try:
            if lower.endswith(".csv"):
                sanitize_dataframe_for_csv(df).to_csv(target, index=False)
            elif lower.endswith(".json"):
                records = [
                    {
                        k: v
                        for k, v in rec.items()
                        if v is not None and not (isinstance(v, float) and pd.isna(v))
                    }
                    for rec in df.to_dict("records")
                ]
                target.write_text(dumps(records), encoding="utf-8")
            elif lower.endswith(".jsonl"):
                with open(target, "w", encoding="utf-8") as fh:
                    for rec in df.to_dict("records"):
                        cleaned = {
                            k: v
                            for k, v in rec.items()
                            if v is not None and not (isinstance(v, float) and pd.isna(v))
                        }
                        fh.write(dumps(cleaned) + "\n")
            else:
                raise ValueError(f"{target}: use .csv, .json or .jsonl")
            return target
        except PermissionError:
            if attempt == 1:
                raise
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            target = path.with_name(f"{path.stem}_{stamp}{path.suffix}")
            print(
                f"Warning: {path} is locked (open in another program); writing to {target} instead.",
                file=sys.stderr,
            )
    return target


def run_pipeline(
    config_path: str | Path = "config.yaml",
    *,
    search_term: str | Sequence[str] | None = None,
    sources_override: str | Path | None = None,
    extra_sources: Sequence[str | Path] = (),
    extra_companies: Sequence[tuple[str, str]] = (),
    sites: list[str] | None = None,
    location: str | None = None,
    distance: int | None = None,
    is_remote: bool | None = None,
    include_remote: bool | None = None,
    job_type: str | None = None,
    easy_apply: bool | None = None,
    country_indeed: str | None = None,
    results_wanted: int | None = None,
    offset: int | None = None,
    hours_old: int | None = None,
    fetch_description: bool | None = None,
    description_format: str | None = None,
    enforce_annual_salary: bool | None = None,
    linkedin_company_ids: list[int] | None = None,
    proxies: list[str] | None = None,
    ca_cert: str | None = None,
    user_agent: str | None = None,
    verbose: int | None = None,
    fields: list[str] | None = None,
    output_path: str | Path | None = None,
    summary_output_path: str | Path | None = None,
    resume_path: str | Path | None = None,
    use_resume: bool = True,
    skip_boards: bool = False,
    skip_companies: bool = False,
    only_new: bool | None = None,
    no_company_filter: bool = False,
    match_keywords_override: list[str] | None = None,
    include_linkedin_posts: bool | None = None,
    posts_hours: int | None = None,
    filter_boards: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame, list[Path]]:
    """Run JobSpy + companies.csv (+ optional extra companies) + past-24h LinkedIn posts."""
    cfg_path = Path(config_path)
    base_dir = cfg_path.parent.resolve() if cfg_path.exists() else Path.cwd()
    cfg = load_config(cfg_path)

    js_cfg = cfg.get("jobspy") or {}
    cc_cfg = cfg.get("company_crawler") or {}
    posts_cfg = cfg.get("linkedin_posts") or {}
    resume_cfg = cfg.get("resume") or {}
    export_cfg = cfg.get("export") or {}

    eff_verbose = int(js_cfg.get("verbose", 1)) if verbose is None else verbose
    configure_logging(eff_verbose)

    config_match_kws = [str(kw).strip().lower() for kw in (cfg.get("match_keywords") or []) if str(kw).strip()]
    if search_term is not None:
        raw_items = [search_term] if isinstance(search_term, str) else list(search_term)
        search_terms = list(
            dict.fromkeys(
                part.strip()
                for item in raw_items
                for part in str(item).split(",")
                if part.strip()
            )
        )
        if not search_terms:
            search_terms = list(cfg.get("search_terms") or ["Data Scientist"])
        default_match = [kw.lower() for kw in search_terms]
    else:
        search_terms = list(cfg.get("search_terms") or ["Data Scientist"])
        default_match = list(
            dict.fromkeys([kw.lower() for kw in search_terms] + config_match_kws)
        )

    match_keywords = (
        [kw.strip().lower() for kw in match_keywords_override if kw and kw.strip()]
        if match_keywords_override is not None
        else default_match
    )

    eff_desc_format = str(description_format or js_cfg.get("description_format") or "markdown")
    eff_location = js_cfg.get("location") if location is None else location
    eff_country = country_indeed if country_indeed is not None else js_cfg.get("country_indeed")
    eff_global_countries = list(js_cfg.get("global_countries") or ["india", "usa", "uk"])
    eff_sites = list(sites or js_cfg.get("sites") or ["indeed", "linkedin", "glassdoor", "naukri"])
    eff_results = int(results_wanted if results_wanted is not None else (js_cfg.get("results_wanted") or 20))
    eff_distance = distance if distance is not None else js_cfg.get("distance", 50)
    eff_remote = bool(is_remote if is_remote is not None else js_cfg.get("is_remote", False))
    eff_include_remote = bool(
        include_remote if include_remote is not None else js_cfg.get("include_remote", True)
    )
    eff_job_type = job_type if job_type is not None else js_cfg.get("job_type")
    eff_easy_apply = easy_apply if easy_apply is not None else js_cfg.get("easy_apply")
    eff_offset = int(offset if offset is not None else (js_cfg.get("offset") or 0))
    eff_hours_old = hours_old if hours_old is not None else js_cfg.get("hours_old")
    eff_fetch_desc = bool(
        fetch_description if fetch_description is not None else js_cfg.get("fetch_description", False)
    )
    eff_annual = bool(
        enforce_annual_salary
        if enforce_annual_salary is not None
        else js_cfg.get("enforce_annual_salary", False)
    )
    eff_li_ids = linkedin_company_ids if linkedin_company_ids is not None else js_cfg.get("linkedin_company_ids")
    eff_proxies = proxies if proxies is not None else js_cfg.get("proxies")
    eff_ca_cert = ca_cert if ca_cert is not None else js_cfg.get("ca_cert")
    eff_ua = user_agent if user_agent is not None else js_cfg.get("user_agent")
    delay_between_terms = float(js_cfg.get("delay_between_terms", 5.0))

    all_jobs: list[JobRecord] = []
    all_statuses: list[CrawlStatus] = []

    if not skip_boards:
        board_jobs, board_statuses = run_jobspy_boards(
            search_terms=search_terms,
            sites=eff_sites,
            location=eff_location,
            distance=eff_distance,
            is_remote=eff_remote,
            include_remote=eff_include_remote,
            job_type=eff_job_type,
            easy_apply=eff_easy_apply,
            country_indeed=eff_country,
            global_countries=eff_global_countries,
            results_wanted=eff_results,
            offset=eff_offset,
            hours_old=eff_hours_old,
            fetch_description=eff_fetch_desc,
            description_format=eff_desc_format,
            enforce_annual_salary=eff_annual,
            linkedin_company_ids=eff_li_ids,
            proxies=eff_proxies,
            ca_cert=eff_ca_cert,
            user_agent=eff_ua,
            verbose=eff_verbose,
            delay_between_terms=delay_between_terms,
        )
        if filter_boards and match_keywords:
            board_jobs = [j for j in board_jobs if matches_keywords(j, match_keywords)]
        all_jobs.extend(board_jobs)
        all_statuses.extend(board_statuses)

    if not skip_companies:
        sources_path = Path(sources_override or cfg.get("sources_file", "companies.csv"))
        if not sources_path.is_absolute():
            sources_path = base_dir / sources_path

        cfg_extras = [Path(p) for p in (cfg.get("extra_sources_files") or [])]
        resolved_extras = [
            p if p.is_absolute() else (base_dir / p)
            for p in [*cfg_extras, *(Path(ep) for ep in extra_sources)]
        ]

        sources = load_sources(
            sources_path,
            extra_paths=resolved_extras,
            extra_entries=extra_companies,
        )

        max_workers = max(1, min(int(cc_cfg.get("max_workers") or 6), 16))
        timeout = int(cc_cfg.get("timeout_seconds") or 15)
        filter_kw = False if no_company_filter else bool(cc_cfg.get("filter_by_keywords", True))

        # Location filter: CLI location > config location_filter; empty = global search
        if location is not None:
            loc_filter = [p.strip() for p in location.split(",") if p.strip()]
        elif eff_country:
            loc_filter = [eff_country]
        else:
            loc_filter = [str(x) for x in (cc_cfg.get("location_filter") or [])]

        fetch_company_details = bool(
            fetch_description
            if fetch_description is not None
            else cc_cfg.get("fetch_details", True)
        )

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [
                pool.submit(
                    _crawl_company_source,
                    src,
                    keywords=match_keywords,
                    location_filter=loc_filter,
                    include_remote=eff_include_remote,
                    filter_by_keywords=filter_kw,
                    timeout=timeout,
                    description_format=eff_desc_format,
                    fetch_details=fetch_company_details,
                )
                for src in sources
            ]
            for fut in as_completed(futures):
                jobs, status = fut.result()
                all_jobs.extend(jobs)
                all_statuses.append(status)

    posts_enabled = (
        bool(posts_cfg.get("enabled", True))
        if include_linkedin_posts is None
        else include_linkedin_posts
    )
    if posts_enabled:
        eff_posts_hours = int(
            posts_hours if posts_hours is not None else (posts_cfg.get("hours_old") or 24)
        )
        post_keywords = (
            list(search_terms) if search_term else list(cfg.get("search_terms") or match_keywords)
        )
        for kw in match_keywords:
            if kw not in [p.lower() for p in post_keywords]:
                post_keywords.append(kw)
        posts, post_status = fetch_linkedin_hiring_posts(
            post_keywords,
            hours_old=eff_posts_hours,
            require_hiring=bool(posts_cfg.get("require_hiring", True)),
            timeout=int(posts_cfg.get("timeout_seconds") or 15),
            max_queries=int(posts_cfg.get("max_queries") or 4),
        )
        all_jobs.extend(posts)
        all_statuses.append(post_status)

    deduped = sort_jobs_india_first(deduplicate_jobs(all_jobs))

    out_dir = Path(export_cfg.get("output_dir") or "output")
    if not out_dir.is_absolute():
        out_dir = base_dir / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    seen_path = Path(export_cfg.get("seen_file") or (out_dir / "seen_jobs.json"))
    if not seen_path.is_absolute():
        seen_path = base_dir / seen_path

    use_only_new = bool(export_cfg.get("only_new", False)) if only_new is None else only_new
    seen_urls = _load_seen(seen_path)
    if use_only_new and seen_urls:
        deduped = [j for j in deduped if j.job_url not in seen_urls]
    seen_urls.update(j.job_url for j in deduped)
    _save_seen(seen_path, seen_urls)

    configured_cols = export_cfg.get("columns")
    columns = list(fields or configured_cols or JOBSPY_FIELDS)
    if deduped:
        jobs_df = pd.DataFrame([j.model_dump() for j in deduped])
        valid_cols = [c for c in columns if c in jobs_df.columns]
        jobs_df = jobs_df[valid_cols]
    else:
        jobs_df = pd.DataFrame(columns=[c for c in columns if c in JOBSPY_FIELDS])

    report_df = pd.DataFrame([s.model_dump() for s in all_statuses])
    if not report_df.empty:
        report_df = report_df.sort_values(["status", "company"]).reset_index(drop=True)

    written_files: list[Path] = []
    if output_path is not None:
        written_files.append(save_jobs_file(jobs_df, Path(output_path)))
    else:
        written_files.append(save_jobs_file(jobs_df, out_dir / "jobs.csv"))
        written_files.append(save_jobs_file(jobs_df, out_dir / "jobs.jsonl"))

    resume_text: str | None = None
    resume_enabled = use_resume and bool(resume_cfg.get("enabled", True))
    if resume_enabled:
        explicit_resume = resume_path or resume_cfg.get("path")
        resume_pdf = discover_resume_pdf(base_dir, explicit_resume)
        if resume_pdf is not None:
            resume_text = extract_resume_text(resume_pdf)

    summary_df = build_summary_dataframe(
        deduped,
        resume_text=resume_text,
        extra_keywords=match_keywords,
    )
    if summary_output_path is not None:
        summary_target = Path(summary_output_path)
    elif output_path is not None:
        out_p = Path(output_path)
        summary_target = out_p.with_name(f"{out_p.stem}_summary.csv")
    else:
        summary_cfg = export_cfg.get("summary_file") or (out_dir / "jobs_summary.csv")
        summary_target = Path(summary_cfg)
        if not summary_target.is_absolute():
            summary_target = base_dir / summary_target

    written_files.append(save_jobs_file(summary_df, summary_target))

    report_path = out_dir / "crawl_report.csv"
    try:
        sanitize_dataframe_for_csv(report_df).to_csv(report_path, index=False)
    except PermissionError:
        pass

    return jobs_df, report_df, written_files
