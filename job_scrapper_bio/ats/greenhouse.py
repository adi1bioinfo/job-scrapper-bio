"""Greenhouse public job board API fetcher."""

from __future__ import annotations

import html as html_lib
from urllib.parse import parse_qs, urlparse

from job_scrapper_bio.http_client import fetch_url
from job_scrapper_bio.models import JobRecord, format_description, safe_http_url, stable_id


def extract_greenhouse_slug(url: str) -> str | None:
    """Extract the Greenhouse board slug from a job-boards or embed URL."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host not in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
        return None
    query = parse_qs(parsed.query)
    if "for" in query and query["for"]:
        return query["for"][0].strip("/")
    parts = [p for p in parsed.path.split("/") if p and p not in {"embed", "job_board"}]
    return parts[0] if parts else None


def fetch_greenhouse(
    company: str,
    url: str,
    timeout: int = 15,
    description_format: str = "markdown",
) -> tuple[list[JobRecord], int]:
    """Fetch open roles from Greenhouse's public boards API."""
    slug = extract_greenhouse_slug(url)
    if not slug:
        raise ValueError(f"Could not extract Greenhouse board slug from {url}")

    api_url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    resp = fetch_url(api_url, timeout=timeout)
    if resp.status_code != 200:
        return [], resp.status_code

    data = resp.json()
    records: list[JobRecord] = []
    for item in data.get("jobs", []):
        job_url = safe_http_url(item.get("absolute_url"))
        title = (item.get("title") or "").strip()
        if not job_url or not title:
            continue
        location = ((item.get("location") or {}).get("name") or "").strip() or None
        updated = (item.get("updated_at") or "")[:10] or None
        raw_content = html_lib.unescape(item.get("content") or "") or None
        desc, emails = format_description(raw_content, description_format)
        is_remote = bool(location and "remote" in location.lower())
        raw_id = item.get("id")
        depts = [d.get("name") for d in (item.get("departments") or []) if isinstance(d, dict) and d.get("name")]
        records.append(
            JobRecord(
                id=f"gh-{raw_id}" if raw_id else stable_id("gh", job_url),
                site=f"greenhouse:{slug}",
                job_url=job_url,
                title=title,
                company=company,
                location=location,
                date_posted=updated,
                is_remote=is_remote,
                job_function=", ".join(depts) if depts else None,
                emails=emails,
                description=desc,
                company_url=f"https://job-boards.greenhouse.io/{slug}",
            )
        )
    return records, resp.status_code
