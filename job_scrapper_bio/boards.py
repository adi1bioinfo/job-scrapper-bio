"""JobSpy major-board integration wrapper with global search and remote inclusion."""

from __future__ import annotations

import time
from typing import Any

import pandas as pd
from jobspy import scrape_jobs

from job_scrapper_bio.http_client import sanitize_error
from job_scrapper_bio.models import CrawlStatus, JobRecord, safe_http_url

INDIA_CITIES_AND_STATES = {
    "india",
    "ahmedabad",
    "andhra pradesh",
    "bangalore",
    "bengaluru",
    "bhubaneswar",
    "chandigarh",
    "chennai",
    "coimbatore",
    "delhi",
    "goa",
    "gujarat",
    "gurgaon",
    "gurugram",
    "haryana",
    "hyderabad",
    "indore",
    "jaipur",
    "karnataka",
    "kerala",
    "kochi",
    "kolkata",
    "lucknow",
    "madhya pradesh",
    "maharashtra",
    "mumbai",
    "nagpur",
    "navi mumbai",
    "new delhi",
    "noida",
    "odisha",
    "pune",
    "punjab",
    "rajasthan",
    "tamil nadu",
    "telangana",
    "thiruvananthapuram",
    "uttar pradesh",
    "vadodara",
    "visakhapatnam",
    "west bengal",
}

# Boards where JobSpy supports is_remote=True natively
REMOTE_SUPPORTED_SITES = {
    "indeed",
    "glassdoor",
    "naukri",
    "zip_recruiter",
    "seek",
    "bayt",
    "bdjobs",
    "hellowork",
}

# Boards scoped to a single country in JobSpy (used when country_indeed differs across global passes)
COUNTRY_SPECIFIC_SITES = {"indeed", "glassdoor", "seek"}


def looks_like_india(text: str | None) -> bool:
    """Return True if a location string refers to India or a known Indian city/state."""
    if not text:
        return False
    lower = text.lower()
    return any(token in lower for token in INDIA_CITIES_AND_STATES)


def _clean_cell(value: object) -> Any:
    if value is None:
        return None
    try:
        if pd.isna(value):  # type: ignore[arg-type]
            return None
    except (TypeError, ValueError):
        pass
    return value


def _str_or_none(value: object) -> str | None:
    cleaned = _clean_cell(value)
    if cleaned is None:
        return None
    text = str(cleaned).strip()
    return text or None


def _float_or_none(value: object) -> float | None:
    cleaned = _clean_cell(value)
    if cleaned is None:
        return None
    try:
        return float(cleaned)
    except (TypeError, ValueError):
        return None


def _int_or_none(value: object) -> int | None:
    cleaned = _clean_cell(value)
    if cleaned is None:
        return None
    try:
        return int(cleaned)
    except (TypeError, ValueError):
        return None


def _bool_or_none(value: object) -> bool | None:
    cleaned = _clean_cell(value)
    return None if cleaned is None else bool(cleaned)


def _df_to_records(df: pd.DataFrame) -> list[JobRecord]:
    out: list[JobRecord] = []
    for row in df.to_dict("records"):
        job_url = safe_http_url(_str_or_none(row.get("job_url")))
        title = _str_or_none(row.get("title"))
        if not job_url or not title:
            continue
        out.append(
            JobRecord(
                id=_str_or_none(row.get("id")),
                site=_str_or_none(row.get("site")) or "jobspy",
                job_url=job_url,
                job_url_direct=safe_http_url(_str_or_none(row.get("job_url_direct"))),
                title=title,
                company=_str_or_none(row.get("company")),
                location=_str_or_none(row.get("location")),
                date_posted=_str_or_none(row.get("date_posted")),
                job_type=_str_or_none(row.get("job_type")),
                salary_source=_str_or_none(row.get("salary_source")),
                interval=_str_or_none(row.get("interval")),
                min_amount=_float_or_none(row.get("min_amount")),
                max_amount=_float_or_none(row.get("max_amount")),
                currency=_str_or_none(row.get("currency")),
                is_remote=_bool_or_none(row.get("is_remote")),
                job_level=_str_or_none(row.get("job_level")),
                job_function=_str_or_none(row.get("job_function")),
                listing_type=_str_or_none(row.get("listing_type")),
                emails=_str_or_none(row.get("emails")),
                description=_str_or_none(row.get("description")),
                company_industry=_str_or_none(row.get("company_industry")),
                company_url=safe_http_url(_str_or_none(row.get("company_url"))),
                company_logo=safe_http_url(_str_or_none(row.get("company_logo"))),
                company_url_direct=safe_http_url(_str_or_none(row.get("company_url_direct"))),
                company_addresses=_str_or_none(row.get("company_addresses")),
                company_num_employees=_str_or_none(row.get("company_num_employees")),
                company_revenue=_str_or_none(row.get("company_revenue")),
                company_description=_str_or_none(row.get("company_description")),
                skills=_str_or_none(row.get("skills")),
                experience_range=_str_or_none(row.get("experience_range")),
                company_rating=_float_or_none(row.get("company_rating")),
                company_reviews_count=_int_or_none(row.get("company_reviews_count")),
                vacancy_count=_int_or_none(row.get("vacancy_count")),
                work_from_home_type=_str_or_none(row.get("work_from_home_type")),
            )
        )
    return out


def run_jobspy_boards(
    search_terms: list[str],
    sites: list[str],
    *,
    location: str | None = None,
    distance: int | None = 50,
    is_remote: bool = False,
    include_remote: bool = True,
    job_type: str | None = None,
    easy_apply: bool | None = None,
    country_indeed: str | None = None,
    global_countries: list[str] | None = None,
    results_wanted: int = 20,
    offset: int = 0,
    hours_old: int | None = None,
    fetch_description: bool = False,
    description_format: str = "markdown",
    enforce_annual_salary: bool = False,
    linkedin_company_ids: list[int] | None = None,
    proxies: list[str] | None = None,
    ca_cert: str | None = None,
    user_agent: str | None = None,
    verbose: int = 1,
    delay_between_terms: float = 5.0,
) -> tuple[list[JobRecord], list[CrawlStatus]]:
    """Run JobSpy across configured search terms, global countries, and remote passes."""
    all_records: list[JobRecord] = []
    statuses: list[CrawlStatus] = []
    blocked_sites: set[str] = set()

    terms = search_terms or [""]

    def _run_batch(
        batch_sites: list[str],
        term: str,
        *,
        batch_location: str | None,
        batch_country: str,
        batch_remote: bool,
        label_suffix: str,
    ) -> None:
        active = [
            s
            for s in batch_sites
            if s not in blocked_sites
            and (s != "zip_recruiter" or batch_country.lower() in {"usa", "canada"})
        ]
        if "zip_recruiter" in batch_sites and "zip_recruiter" not in active and "zip_recruiter" not in blocked_sites:
            statuses.append(
                CrawlStatus(
                    company=f"ZipRecruiter ({label_suffix})",
                    kind="jobspy_board",
                    status="skipped",
                    detail=f"ZipRecruiter only covers USA/Canada (country_indeed={batch_country!r})",
                )
            )
        if not active:
            return

        try:
            df = scrape_jobs(
                site_name=active,
                search_term=term or None,
                location=batch_location,
                distance=distance,
                is_remote=batch_remote,
                job_type=job_type,
                easy_apply=easy_apply,
                results_wanted=results_wanted,
                country_indeed=batch_country,
                proxies=proxies,
                ca_cert=ca_cert,
                description_format=description_format,
                linkedin_company_ids=linkedin_company_ids,
                offset=offset,
                hours_old=hours_old,
                enforce_annual_salary=enforce_annual_salary,
                verbose=verbose,
                user_agent=user_agent,
                fetch_description=fetch_description,
            )
        except Exception as exc:
            statuses.append(
                CrawlStatus(
                    company=f"jobspy:{term} ({label_suffix})",
                    kind="jobspy_board",
                    status="error",
                    detail=sanitize_error(exc),
                )
            )
            return

        errors = df.attrs.get("errors", {})
        warnings = df.attrs.get("warnings", {})
        site_counts = df["site"].value_counts().to_dict() if not df.empty else {}

        for site in active:
            count = int(site_counts.get(site, 0))
            err = errors.get(site)
            warn = "; ".join(warnings.get(site, []))
            err_text = sanitize_error(err) if err else ""
            is_blocked = any(code in err_text for code in ("403", "429", "406"))
            if is_blocked:
                blocked_sites.add(site)
            status = (
                "blocked"
                if (is_blocked and count == 0)
                else ("error" if (err and count == 0) else ("ok" if count > 0 else "empty"))
            )
            detail = err_text or sanitize_error(warn) if (err or warn) else label_suffix
            statuses.append(
                CrawlStatus(
                    company=f"{site} ({term or '*'}, {label_suffix})",
                    kind="jobspy_board",
                    status=status,
                    jobs_found=count,
                    jobs_matched=count,
                    detail=detail,
                )
            )

        all_records.extend(_df_to_records(df))

    for idx, term in enumerate(terms):
        if idx > 0 and delay_between_terms > 0:
            time.sleep(delay_between_terms)

        # Case 1: Global search (neither city/location nor country_indeed was specified)
        if not location and not country_indeed:
            countries = list(global_countries or ["india", "usa", "uk"])
            worldwide_sites = [s for s in sites if s not in COUNTRY_SPECIFIC_SITES]
            regional_sites = [s for s in sites if s in COUNTRY_SPECIFIC_SITES]

            for c_idx, country in enumerate(countries):
                batch_sites = (worldwide_sites + regional_sites) if c_idx == 0 else regional_sites
                if not batch_sites:
                    continue
                if c_idx > 0 and delay_between_terms > 0:
                    time.sleep(min(delay_between_terms, 3.0))
                _run_batch(
                    batch_sites,
                    term,
                    batch_location=None,
                    batch_country=country,
                    batch_remote=is_remote,
                    label_suffix=f"global:{country}",
                )
            continue

        # Case 2: City/location or explicit country_indeed specified
        eff_country = (
            country_indeed
            or ("india" if looks_like_india(location) else "usa")
        )
        _run_batch(
            sites,
            term,
            batch_location=location,
            batch_country=eff_country,
            batch_remote=is_remote,
            label_suffix=location or eff_country,
        )

        # Include remote opportunities alongside city search when not already remote-only
        if location and include_remote and not is_remote:
            remote_sites = [s for s in sites if s in REMOTE_SUPPORTED_SITES and s not in blocked_sites]
            if remote_sites:
                if delay_between_terms > 0:
                    time.sleep(min(delay_between_terms, 3.0))
                _run_batch(
                    remote_sites,
                    term,
                    batch_location=None,
                    batch_country=eff_country,
                    batch_remote=True,
                    label_suffix=f"remote:{eff_country}",
                )

    return all_records, statuses
