"""ATS fetcher registry."""

from job_scrapper_bio.ats.ashby import extract_ashby_slug, fetch_ashby
from job_scrapper_bio.ats.greenhouse import extract_greenhouse_slug, fetch_greenhouse
from job_scrapper_bio.ats.himalayas import fetch_himalayas
from job_scrapper_bio.ats.lever import extract_lever_slug, fetch_lever
from job_scrapper_bio.ats.workday import fetch_workday, parse_workday_target

__all__ = [
    "extract_ashby_slug",
    "extract_greenhouse_slug",
    "extract_lever_slug",
    "fetch_ashby",
    "fetch_greenhouse",
    "fetch_himalayas",
    "fetch_lever",
    "fetch_workday",
    "parse_workday_target",
]
