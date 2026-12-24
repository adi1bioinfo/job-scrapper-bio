"""Generic career page scraper: embedded ATS discovery, JSON-LD JobPosting, and HTML job links."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from job_scrapper_bio.ats import (
    extract_ashby_slug,
    extract_greenhouse_slug,
    extract_lever_slug,
    fetch_ashby,
    fetch_greenhouse,
    fetch_lever,
    fetch_workday,
    parse_workday_target,
)
from job_scrapper_bio.http_client import fetch_url
from job_scrapper_bio.models import JobRecord, format_description, safe_http_url, stable_id

_ATS_URL_RE = re.compile(
    r"https?://(?:(?:job-)?boards\.greenhouse\.io/[^\s\"'<>]+"
    r"|jobs\.lever\.co/[^\s\"'<>]+"
    r"|jobs\.ashbyhq\.com/[^\s\"'<>]+"
    r"|[a-zA-Z0-9-]+\.wd\d+\.myworkdayjobs\.com/[^\s\"'<>]+)"
)
_JOB_HREF_RE = re.compile(
    r"(/jobs?/|/job[-_]|/positions?/|/openings?/|/vacanc|/requisition|gh_jid=|jobid=|/apply/)",
    re.IGNORECASE,
)
_EXP_RE = re.compile(
    r"(\d+\s*(?:\+|-\s*\d+)?\s*(?:years?|yrs?)(?:\s+of)?\s+experience)",
    re.IGNORECASE,
)
_NAV_STOPWORDS = {
    "about",
    "blog",
    "careers",
    "contact",
    "cookie",
    "faq",
    "home",
    "learn more",
    "login",
    "menu",
    "news",
    "privacy",
    "read more",
    "register",
    "search",
    "sign in",
    "sign up",
    "skip to content",
    "terms",
    "view all",
}


def _extract_experience(text: str | None) -> str | None:
    if not text:
        return None
    m = _EXP_RE.search(text)
    return m.group(1) if m else None


def _iter_jsonld_postings(obj: Any) -> list[dict[str, Any]]:
    """Recursively collect schema.org JobPosting objects from JSON-LD."""
    found: list[dict[str, Any]] = []
    if isinstance(obj, list):
        for item in obj:
            found.extend(_iter_jsonld_postings(item))
    elif isinstance(obj, dict):
        obj_type = obj.get("@type")
        types = obj_type if isinstance(obj_type, list) else [obj_type]
        if any(str(t).endswith("JobPosting") for t in types if t):
            found.append(obj)
        if "@graph" in obj:
            found.extend(_iter_jsonld_postings(obj["@graph"]))
    return found


def _jsonld_location(posting: dict[str, Any]) -> str | None:
    loc = posting.get("jobLocation")
    if isinstance(loc, list) and loc:
        loc = loc[0]
    if not isinstance(loc, dict):
        return None
    addr = loc.get("address")
    if isinstance(addr, str):
        return addr.strip() or None
    if isinstance(addr, dict):
        parts = [
            str(addr.get(k) or "").strip()
            for k in ("addressLocality", "addressRegion", "addressCountry")
        ]
        joined = ", ".join(p for p in parts if p)
        return joined or None
    return None


def parse_jsonld_jobs(
    html: str,
    company: str,
    page_url: str,
    site: str,
    description_format: str = "markdown",
) -> list[JobRecord]:
    """Extract JobPosting records from JSON-LD script tags in HTML."""
    soup = BeautifulSoup(html, "html.parser")
    records: list[JobRecord] = []
    seen: set[str] = set()

    for script in soup.select('script[type="application/ld+json"]'):
        raw = (script.string or "").strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except ValueError:
            continue

        for posting in _iter_jsonld_postings(payload):
            title = str(posting.get("title") or posting.get("name") or "").strip()
            raw_url = str(posting.get("url") or page_url).strip()
            job_url = safe_http_url(urljoin(page_url, raw_url))
            if not title or not job_url:
                continue
            dedup_key = f"{job_url}|{title.lower()}"
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

            extra_parts = [
                str(posting.get(k) or "").strip()
                for k in ("description", "qualifications", "experienceRequirements", "skills", "responsibilities")
                if posting.get(k)
            ]
            raw_desc = "<br/>".join(extra_parts) if extra_parts else None
            desc, emails = format_description(raw_desc, description_format)
            emp_type = posting.get("employmentType")
            if isinstance(emp_type, list):
                emp_type = ", ".join(str(x) for x in emp_type if x)
            loc = _jsonld_location(posting)
            is_remote = (
                str(posting.get("jobLocationType") or "").upper() == "TELECOMMUNICATE"
                or bool(loc and "remote" in loc.lower())
            )
            posted = str(posting.get("datePosted") or "")[:10] or None
            skills_val = posting.get("skills")
            if isinstance(skills_val, list):
                skills_str = ", ".join(str(x) for x in skills_val if x) or None
            elif isinstance(skills_val, str):
                skills_str = skills_val.strip() or None
            else:
                skills_str = None

            records.append(
                JobRecord(
                    id=stable_id("jld", f"{job_url}|{title}"),
                    site=site,
                    job_url=job_url,
                    title=title,
                    company=company,
                    location=loc,
                    date_posted=posted,
                    job_type=str(emp_type) if emp_type else None,
                    is_remote=is_remote,
                    emails=emails,
                    description=desc,
                    company_url=safe_http_url(page_url),
                    skills=skills_str,
                    experience_range=_extract_experience(desc),
                )
            )
    return records


def discover_embedded_ats(html: str, page_url: str) -> list[tuple[str, str]]:
    """Find embedded Greenhouse, Lever, Ashby, or Workday URLs in a career page."""
    soup = BeautifulSoup(html, "html.parser")
    candidates: list[str] = []
    for tag in soup.find_all(["a", "iframe"], href=True):
        candidates.append(urljoin(page_url, str(tag["href"])))
    for tag in soup.find_all("iframe", src=True):
        candidates.append(urljoin(page_url, str(tag["src"])))
    candidates.extend(_ATS_URL_RE.findall(html))

    discovered: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for candidate in candidates:
        cleaned = safe_http_url(candidate)
        if not cleaned:
            continue
        if extract_greenhouse_slug(cleaned):
            item = ("greenhouse", cleaned)
        elif extract_lever_slug(cleaned):
            item = ("lever", cleaned)
        elif extract_ashby_slug(cleaned):
            item = ("ashby", cleaned)
        elif parse_workday_target(cleaned):
            item = ("workday", cleaned)
        else:
            continue
        if item not in seen:
            seen.add(item)
            discovered.append(item)
    return discovered


def parse_html_job_links(html: str, company: str, page_url: str, site: str) -> list[JobRecord]:
    """Extract likely job-opening links from career page HTML."""
    soup = BeautifulSoup(html, "html.parser")
    records: list[JobRecord] = []
    seen_urls: set[str] = set()
    base_host = (urlparse(page_url).hostname or "").lower()

    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        resolved = safe_http_url(urljoin(page_url, href))
        if not resolved or resolved in seen_urls:
            continue

        text = " ".join(anchor.get_text(" ", strip=True).split())
        if len(text) < 4 or len(text) > 140:
            continue
        if text.lower() in _NAV_STOPWORDS:
            continue

        parsed = urlparse(resolved)
        path_and_query = f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
        if not _JOB_HREF_RE.search(path_and_query):
            continue
        if parsed.path.rstrip("/").lower() in {"/jobs", "/job", "/careers", "/career"}:
            if not parsed.query:
                continue
        link_host = (parsed.hostname or "").lower()
        if link_host in {
            "linkedin.com",
            "www.linkedin.com",
            "facebook.com",
            "twitter.com",
            "x.com",
            "instagram.com",
            "youtube.com",
        }:
            continue
        if not link_host:
            continue

        seen_urls.add(resolved)
        records.append(
            JobRecord(
                id=stable_id("web", resolved),
                site=site if link_host == base_host else link_host,
                job_url=resolved,
                title=text,
                company=company,
                is_remote="remote" in text.lower(),
                company_url=safe_http_url(page_url),
            )
        )
    return records


def _enrich_html_job_details(
    jobs: list[JobRecord],
    *,
    company: str,
    timeout: int,
    description_format: str,
    max_detail_fetches: int = 6,
) -> list[JobRecord]:
    """Fetch individual job pages concurrently for description, requirements, and experience text."""
    detail_timeout = min(timeout, 8)
    targets = [idx for idx, job in enumerate(jobs) if not job.description][:max_detail_fetches]
    if not targets:
        return jobs

    def _fetch_one(idx: int) -> tuple[int, JobRecord]:
        job = jobs[idx]
        try:
            resp = fetch_url(job.job_url, timeout=detail_timeout)
            if resp.status_code != 200:
                return idx, job
            html = resp.text
            jsonld = parse_jsonld_jobs(
                html, company, resp.url, job.site, description_format=description_format
            )
            if jsonld:
                return idx, jsonld[0].model_copy(update={"job_url": job.job_url})

            soup = BeautifulSoup(html, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "header"]):
                tag.decompose()
            container = soup.find("main") or soup.find("article") or soup.body or soup
            desc, emails = format_description(str(container), description_format)
            return idx, job.model_copy(
                update={
                    "description": desc[:4000] if desc else None,
                    "emails": emails,
                    "experience_range": _extract_experience(desc),
                }
            )
        except Exception:
            return idx, job

    updated = list(jobs)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for idx, enriched_job in pool.map(_fetch_one, targets):
            updated[idx] = enriched_job
    return updated


def fetch_generic_careers(
    company: str,
    url: str,
    timeout: int = 15,
    description_format: str = "markdown",
    fetch_details: bool = False,
) -> tuple[list[JobRecord], int, str]:
    """Fetch a company career page via embedded ATS, JSON-LD, or HTML links."""
    resp = fetch_url(url, timeout=timeout)
    if resp.status_code in {401, 403, 406, 429}:
        return [], resp.status_code, "blocked"
    if resp.status_code >= 400:
        return [], resp.status_code, f"http_{resp.status_code}"

    site = (urlparse(resp.url).hostname or urlparse(url).hostname or "company").lower()
    html = resp.text

    for ats_kind, ats_url in discover_embedded_ats(html, resp.url):
        if ats_kind == "greenhouse":
            jobs, code = fetch_greenhouse(
                company, ats_url, timeout=timeout, description_format=description_format
            )
        elif ats_kind == "lever":
            jobs, code = fetch_lever(
                company, ats_url, timeout=timeout, description_format=description_format
            )
        elif ats_kind == "ashby":
            jobs, code = fetch_ashby(
                company, ats_url, timeout=timeout, description_format=description_format
            )
        else:
            jobs, code = fetch_workday(
                company,
                ats_url,
                timeout=timeout,
                fetch_description=fetch_details,
                description_format=description_format,
            )
        if jobs:
            return jobs, code, f"embedded_{ats_kind}"

    jsonld_jobs = parse_jsonld_jobs(
        html, company, resp.url, site, description_format=description_format
    )
    if jsonld_jobs:
        return jsonld_jobs, resp.status_code, "jsonld"

    html_jobs = parse_html_job_links(html, company, resp.url, site)
    if html_jobs:
        if fetch_details:
            html_jobs = _enrich_html_job_details(
                html_jobs,
                company=company,
                timeout=timeout,
                description_format=description_format,
            )
        return html_jobs, resp.status_code, "html_links"

    return [], resp.status_code, "empty_or_js_rendered"
