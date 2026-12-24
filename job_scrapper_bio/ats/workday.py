"""Workday (*.myworkdayjobs.com) CXS JSON API fetcher."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from job_scrapper_bio.http_client import fetch_url
from job_scrapper_bio.models import JobRecord, format_description, safe_http_url, stable_id

_LOCALE_SEGMENT = re.compile(r"^[a-z]{2}-[A-Z]{2}$")
_EXP_RE = re.compile(
    r"(\d+\s*(?:\+|-\s*\d+)?\s*(?:years?|yrs?)(?:\s+of)?\s+experience)",
    re.IGNORECASE,
)


def parse_workday_target(url: str) -> tuple[str, str, str] | None:
    """Return (host, tenant, site) for a *.myworkdayjobs.com URL."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host.endswith(".myworkdayjobs.com"):
        return None
    tenant = host.split(".")[0]
    parts = [p for p in parsed.path.split("/") if p]
    if parts and _LOCALE_SEGMENT.match(parts[0]):
        parts = parts[1:]
    if not parts:
        return None
    return host, tenant, parts[0]


def fetch_workday(
    company: str,
    url: str,
    timeout: int = 15,
    max_pages: int = 5,
    fetch_description: bool = False,
    description_format: str = "markdown",
    max_detail_fetches: int = 12,
) -> tuple[list[JobRecord], int]:
    """Fetch open roles from a Workday CXS board endpoint."""
    target = parse_workday_target(url)
    if not target:
        raise ValueError(f"Could not parse Workday board URL: {url}")

    host, tenant, site = target
    api_url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    headers = {
        "content-type": "application/json",
        "accept": "application/json",
        "origin": f"https://{host}",
        "referer": url,
    }

    records: list[JobRecord] = []
    detail_paths: list[tuple[int, str]] = []
    seen_urls: set[str] = set()
    limit = 20
    last_status = 200

    for page in range(max_pages):
        offset = page * limit
        resp = fetch_url(
            api_url,
            method="POST",
            json_body={"appliedFacets": {}, "limit": limit, "offset": offset, "searchText": ""},
            headers=headers,
            timeout=timeout,
        )
        last_status = resp.status_code
        if resp.status_code != 200:
            break

        data = resp.json()
        postings = data.get("jobPostings") or []
        if not postings:
            break

        for item in postings:
            title = (item.get("title") or "").strip()
            ext_path = (item.get("externalPath") or "").strip()
            job_url = safe_http_url(f"https://{host}/{site}{ext_path}") if ext_path else None
            if not title or not job_url or job_url in seen_urls:
                continue
            seen_urls.add(job_url)
            location = (item.get("locationsText") or "").strip() or None

            if fetch_description and len(detail_paths) < max_detail_fetches:
                detail_paths.append((len(records), ext_path))

            records.append(
                JobRecord(
                    id=stable_id("wd", job_url),
                    site=f"workday:{tenant}",
                    job_url=job_url,
                    title=title,
                    company=company,
                    location=location,
                    is_remote=bool(location and "remote" in location.lower()),
                    company_url=f"https://{host}/{site}",
                )
            )

        total = int(data.get("total") or 0)
        if offset + limit >= total:
            break

    if detail_paths:
        detail_timeout = min(timeout, 8)

        def _fetch_one(idx_path: tuple[int, str]) -> tuple[int, dict[str, object]]:
            idx, ext_path = idx_path
            detail_url = f"https://{host}/wday/cxs/{tenant}/{site}{ext_path}"
            try:
                d_resp = fetch_url(
                    detail_url,
                    headers={"accept": "application/json", "referer": url},
                    timeout=detail_timeout,
                )
                if d_resp.status_code != 200:
                    return idx, {}
                info = (d_resp.json() or {}).get("jobPostingInfo") or {}
                desc, emails = format_description(info.get("jobDescription"), description_format)
                m = _EXP_RE.search(desc) if desc else None
                return idx, {
                    "description": desc,
                    "emails": emails,
                    "job_type": info.get("timeType"),
                    "date_posted": (info.get("startDate") or "")[:10] or None,
                    "experience_range": m.group(1) if m else None,
                }
            except Exception:
                return idx, {}

        with ThreadPoolExecutor(max_workers=4) as pool:
            for idx, updates in pool.map(_fetch_one, detail_paths):
                if updates:
                    records[idx] = records[idx].model_copy(update=updates)

    return records, last_status
