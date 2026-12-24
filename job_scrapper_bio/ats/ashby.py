"""Ashby public job-board API fetcher."""

from __future__ import annotations

from urllib.parse import urlparse

from job_scrapper_bio.http_client import fetch_url
from job_scrapper_bio.models import JobRecord, format_description, safe_http_url, stable_id


def extract_ashby_slug(url: str) -> str | None:
    """Extract the Ashby board slug from jobs.ashbyhq.com/<slug>."""
    parsed = urlparse(url)
    if (parsed.hostname or "").lower() != "jobs.ashbyhq.com":
        return None
    parts = [p for p in parsed.path.split("/") if p]
    return parts[0] if parts else None


def fetch_ashby(
    company: str,
    url: str,
    timeout: int = 15,
    description_format: str = "markdown",
) -> tuple[list[JobRecord], int]:
    """Fetch open roles from Ashby's public posting API."""
    slug = extract_ashby_slug(url)
    if not slug:
        raise ValueError(f"Could not extract Ashby slug from {url}")

    api_url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    resp = fetch_url(api_url, timeout=timeout)
    if resp.status_code != 200:
        return [], resp.status_code

    data = resp.json()
    records: list[JobRecord] = []
    for item in data.get("jobs", []):
        job_url = safe_http_url(item.get("jobUrl"))
        title = (item.get("title") or "").strip()
        if not job_url or not title:
            continue
        location = (item.get("location") or "").strip() or None
        published = (item.get("publishedAt") or "")[:10] or None
        raw_desc = item.get("descriptionHtml") or item.get("descriptionPlain")
        desc, emails = format_description(raw_desc, description_format)
        raw_id = item.get("id")
        records.append(
            JobRecord(
                id=f"ab-{raw_id}" if raw_id else stable_id("ab", job_url),
                site=f"ashby:{slug}",
                job_url=job_url,
                title=title,
                company=company,
                location=location,
                date_posted=published,
                job_type=item.get("employmentType"),
                job_function=item.get("department"),
                is_remote=item.get("isRemote"),
                emails=emails,
                description=desc,
                company_url=f"https://jobs.ashbyhq.com/{slug}",
            )
        )
    return records, resp.status_code
