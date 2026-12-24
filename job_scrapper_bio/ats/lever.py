"""Lever public postings API fetcher."""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlparse

from job_scrapper_bio.http_client import fetch_url
from job_scrapper_bio.models import JobRecord, format_description, safe_http_url, stable_id


def extract_lever_slug(url: str) -> str | None:
    """Extract the Lever company slug from jobs.lever.co/<slug>."""
    parsed = urlparse(url)
    if (parsed.hostname or "").lower() != "jobs.lever.co":
        return None
    parts = [p for p in parsed.path.split("/") if p]
    return parts[0] if parts else None


def fetch_lever(
    company: str,
    url: str,
    timeout: int = 15,
    description_format: str = "markdown",
) -> tuple[list[JobRecord], int]:
    """Fetch open roles from Lever's public postings API."""
    slug = extract_lever_slug(url)
    if not slug:
        raise ValueError(f"Could not extract Lever slug from {url}")

    api_url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    resp = fetch_url(api_url, timeout=timeout)
    if resp.status_code != 200:
        return [], resp.status_code

    data = resp.json()
    records: list[JobRecord] = []
    for item in data if isinstance(data, list) else []:
        job_url = safe_http_url(item.get("hostedUrl"))
        title = (item.get("text") or "").strip()
        if not job_url or not title:
            continue
        cats = item.get("categories") or {}
        location = (cats.get("location") or "").strip() or None
        job_type = (cats.get("commitment") or "").strip() or None
        team = (cats.get("team") or cats.get("department") or "").strip() or None
        created_ms = item.get("createdAt")
        posted = (
            datetime.fromtimestamp(created_ms / 1000, tz=timezone.utc).date()
            if isinstance(created_ms, (int, float)) and created_ms > 0
            else None
        )
        raw_desc = item.get("description") or item.get("descriptionPlain")
        desc, emails = format_description(raw_desc, description_format)
        is_remote = bool(location and "remote" in location.lower())
        raw_id = item.get("id")
        records.append(
            JobRecord(
                id=f"lv-{raw_id}" if raw_id else stable_id("lv", job_url),
                site=f"lever:{slug}",
                job_url=job_url,
                title=title,
                company=company,
                location=location,
                date_posted=posted,
                job_type=job_type,
                job_function=team,
                is_remote=is_remote,
                emails=emails,
                description=desc,
                company_url=f"https://jobs.lever.co/{slug}",
            )
        )
    return records, resp.status_code
