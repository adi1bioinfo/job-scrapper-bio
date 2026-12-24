"""Data models and validation helpers for job-scrapper-bio."""

from __future__ import annotations

import hashlib
from datetime import date
from enum import Enum
from urllib.parse import urlparse

from jobspy.model import DescriptionFormat
from jobspy.records import FIELDS as JOBSPY_FIELDS
from jobspy.util import description_fields
from pydantic import BaseModel, Field, field_validator


def safe_http_url(url: str | None) -> str | None:
    """Return the URL only if it uses an http or https scheme with a valid host."""
    if not url:
        return None
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        return cleaned
    return None


def stable_id(prefix: str, key: str) -> str:
    """Generate a deterministic JobSpy-style id when a board does not provide one."""
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{digest}"


def format_description(
    html: str | None,
    description_format: DescriptionFormat | str = DescriptionFormat.MARKDOWN,
) -> tuple[str | None, str | None]:
    """Format HTML/text description and extract emails using JobSpy's own formatter."""
    if not html:
        return None, None
    fmt = (
        description_format
        if isinstance(description_format, DescriptionFormat)
        else DescriptionFormat(str(description_format).lower())
    )
    fields = description_fields(html, fmt)
    desc = fields.get("description")
    emails = fields.get("emails")
    emails_str = ", ".join(emails) if isinstance(emails, list) and emails else None
    return (str(desc) if desc else None), emails_str


class SourceKind(str, Enum):
    """Classification of a job source row from the companies spreadsheet."""

    JOBSPY_BOARD = "jobspy_board"
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"
    WORKDAY = "workday"
    HIMALAYAS = "himalayas"
    GENERIC_CAREERS = "generic_careers"
    NO_URL = "no_url"


class CompanySource(BaseModel):
    """Normalized entry from companies.csv or companies.xlsx."""

    company: str
    url: str | None = None
    kind: SourceKind
    jobspy_site: str | None = None
    notes: str | None = None


class JobRecord(BaseModel):
    """Unified job posting record matching all 34 JobSpy JobPost CSV columns."""

    id: str | None = None
    site: str
    job_url: str
    job_url_direct: str | None = None
    title: str
    company: str | None = None
    location: str | None = None
    date_posted: date | str | None = None
    job_type: str | None = None
    salary_source: str | None = None
    interval: str | None = None
    min_amount: float | None = None
    max_amount: float | None = None
    currency: str | None = None
    is_remote: bool | None = None
    job_level: str | None = None
    job_function: str | None = None
    listing_type: str | None = None
    emails: str | None = None
    description: str | None = None
    company_industry: str | None = None
    company_url: str | None = None
    company_logo: str | None = None
    company_url_direct: str | None = None
    company_addresses: str | None = None
    company_num_employees: str | None = None
    company_revenue: str | None = None
    company_description: str | None = None
    skills: str | None = None
    experience_range: str | None = None
    company_rating: float | None = None
    company_reviews_count: int | None = None
    vacancy_count: int | None = None
    work_from_home_type: str | None = None

    @field_validator("job_url")
    @classmethod
    def _validate_job_url(cls, value: str) -> str:
        validated = safe_http_url(value)
        if not validated:
            raise ValueError(f"Unsafe or invalid job URL: {value!r}")
        return validated


assert list(JobRecord.model_fields) == JOBSPY_FIELDS


class CrawlStatus(BaseModel):
    """Per-source execution summary for crawl_report.csv."""

    company: str
    url: str | None = None
    kind: str
    status: str = Field(description="ok | empty | blocked | no_url | skipped | error")
    jobs_found: int = 0
    jobs_matched: int = 0
    detail: str | None = None
