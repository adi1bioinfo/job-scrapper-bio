"""Spreadsheet loader (.csv / .xlsx), inline company pairs, and URL source classifier."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd

from job_scrapper_bio.models import CompanySource, SourceKind, safe_http_url

JOBSPY_HOST_MAP = {
    "linkedin.com": "linkedin",
    "indeed.com": "indeed",
    "ziprecruiter.com": "zip_recruiter",
    "ziprecruiter.in": "zip_recruiter",
    "glassdoor.com": "glassdoor",
    "glassdoor.co.in": "glassdoor",
    "naukri.com": "naukri",
}


def classify_url(url: str | None) -> tuple[SourceKind, str | None]:
    """Determine the best scraper strategy for a given career/board URL."""
    cleaned = safe_http_url(url)
    if not cleaned:
        return SourceKind.NO_URL, None

    host = (urlparse(cleaned).hostname or "").lower()

    for domain, site in JOBSPY_HOST_MAP.items():
        if host == domain or host.endswith(f".{domain}"):
            return SourceKind.JOBSPY_BOARD, site

    if host in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
        return SourceKind.GREENHOUSE, None
    if host == "jobs.lever.co":
        return SourceKind.LEVER, None
    if host == "jobs.ashbyhq.com":
        return SourceKind.ASHBY, None
    if host.endswith(".myworkdayjobs.com"):
        return SourceKind.WORKDAY, None
    if host == "himalayas.app" or host.endswith(".himalayas.app"):
        return SourceKind.HIMALAYAS, None

    return SourceKind.GENERIC_CAREERS, None


def _read_table(file_path: Path) -> pd.DataFrame:
    if not file_path.exists():
        raise FileNotFoundError(f"Sources file not found: {file_path}")
    suffix = file_path.suffix.lower()
    if suffix == ".csv":
        return pd.read_csv(file_path, dtype=str).fillna("")
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(file_path, dtype=str).fillna("")
    raise ValueError(f"Unsupported sources format {suffix!r}; use .csv or .xlsx")


def load_sources(
    path: str | Path,
    *,
    extra_paths: Sequence[str | Path] = (),
    extra_entries: Sequence[tuple[str, str]] = (),
) -> list[CompanySource]:
    """Load company targets from CSV/Excel files plus optional inline (company, url) pairs."""
    paths = [Path(path), *(Path(p) for p in extra_paths)]
    sources: list[CompanySource] = []
    seen_urls: set[str] = set()

    def _append(company: str, raw_url: str, notes: str | None = None) -> None:
        cleaned_url = safe_http_url(raw_url)
        if cleaned_url:
            norm_key = cleaned_url.rstrip("/").lower()
            if norm_key in seen_urls:
                return
            seen_urls.add(norm_key)

        kind, jobspy_site = classify_url(cleaned_url)
        sources.append(
            CompanySource(
                company=company or (urlparse(cleaned_url).hostname if cleaned_url else "Unknown"),
                url=cleaned_url,
                kind=kind,
                jobspy_site=jobspy_site,
                notes=notes,
            )
        )

    for file_path in paths:
        df = _read_table(file_path)
        if df.empty:
            continue
        col_map = {str(col).strip().lower(): col for col in df.columns}
        company_col = col_map.get("company") or col_map.get("name") or df.columns[0]
        url_col = col_map.get("link") or col_map.get("url") or (
            df.columns[1] if len(df.columns) > 1 else None
        )
        extra_cols = [c for c in df.columns if c not in {company_col, url_col}]

        for _, row in df.iterrows():
            company = str(row[company_col]).strip()
            raw_url = str(row[url_col]).strip() if url_col is not None else ""
            if not company and not raw_url:
                continue
            notes_parts = [str(row[c]).strip() for c in extra_cols if str(row[c]).strip()]
            _append(company, raw_url, "; ".join(notes_parts) or None)

    for company, raw_url in extra_entries:
        if company.strip() or raw_url.strip():
            _append(company.strip(), raw_url.strip(), "added via CLI")

    return sources
