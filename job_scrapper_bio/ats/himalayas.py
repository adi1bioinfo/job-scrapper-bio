"""Himalayas remote jobs API fetcher."""

from __future__ import annotations

from datetime import datetime, timezone

from job_scrapper_bio.http_client import fetch_url
from job_scrapper_bio.models import JobRecord, format_description, safe_http_url, stable_id


def fetch_himalayas(
    company: str = "Himalayas",
    url: str = "https://himalayas.app/jobs/api",
    timeout: int = 15,
    max_pages: int = 3,
    description_format: str = "markdown",
) -> tuple[list[JobRecord], int]:
    """Fetch open remote roles from Himalayas' public JSON API."""
    records: list[JobRecord] = []
    limit = 50
    last_status = 200

    for page in range(max_pages):
        offset = page * limit
        resp = fetch_url(
            f"https://himalayas.app/jobs/api?limit={limit}&offset={offset}",
            headers={"accept": "application/json"},
            timeout=timeout,
        )
        last_status = resp.status_code
        if resp.status_code != 200:
            break

        data = resp.json()
        jobs = data.get("jobs") or []
        if not jobs:
            break

        for item in jobs:
            title = (item.get("title") or "").strip()
            job_url = safe_http_url(item.get("guid"))
            direct_url = safe_http_url(item.get("applicationLink"))
            if not job_url:
                job_url = direct_url
                direct_url = None
            if not title or not job_url:
                continue
            employer = (item.get("companyName") or "").strip() or company
            locs = item.get("locationRestrictions") or []
            location = ", ".join(str(x) for x in locs if x) or "Remote"
            pub_date = item.get("pubDate")
            posted = (
                datetime.fromtimestamp(pub_date, tz=timezone.utc).date()
                if isinstance(pub_date, (int, float)) and pub_date > 0
                else None
            )
            desc, emails = format_description(item.get("description"), description_format)
            min_amt = item.get("minSalary")
            max_amt = item.get("maxSalary")
            records.append(
                JobRecord(
                    id=stable_id("him", job_url),
                    site="himalayas",
                    job_url=job_url,
                    job_url_direct=direct_url if direct_url != job_url else None,
                    title=title,
                    company=employer,
                    location=location,
                    date_posted=posted,
                    job_type=item.get("employmentType"),
                    salary_source="direct_data" if (min_amt or max_amt) else None,
                    interval="yearly" if (min_amt or max_amt) else None,
                    min_amount=min_amt,
                    max_amount=max_amt,
                    currency=item.get("currency"),
                    is_remote=True,
                    emails=emails,
                    description=desc,
                    company_logo=safe_http_url(item.get("companyLogo")),
                )
            )

    return records, last_status
