"""Public LinkedIn hiring post discovery via time-bounded RSS search."""

from __future__ import annotations

import html as html_lib
import math
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode

from bs4 import BeautifulSoup

import requests

from job_scrapper_bio.http_client import sanitize_error
from job_scrapper_bio.models import CrawlStatus, JobRecord, safe_http_url, stable_id

_HIRING_RE = re.compile(r"\bhiring\b", re.IGNORECASE)
_GNEWS_RSS = "https://news.google.com/rss/search"
_BING_RSS = "https://www.bing.com/search"


def _clean_rss_text(raw: str | None) -> str:
    if not raw:
        return ""
    unescaped = html_lib.unescape(raw)
    text = BeautifulSoup(unescaped, "html.parser").get_text(" ", strip=True)
    return " ".join(text.split())


def parse_linkedin_posts_rss(
    xml_text: str,
    *,
    keywords: list[str],
    hours_old: int = 24,
    require_hiring: bool = True,
    now: datetime | None = None,
) -> list[JobRecord]:
    """Parse RSS XML items into JobRecord entries filtered by age, 'hiring', and keywords."""
    root = ET.fromstring(xml_text)
    current = now or datetime.now(timezone.utc)
    cutoff = current - timedelta(hours=hours_old)

    records: list[JobRecord] = []
    seen_links: set[str] = set()
    kw_lower = [k.strip().lower() for k in keywords if k.strip()]

    for item in root.findall(".//item"):
        raw_title = (item.findtext("title") or "").strip()
        raw_link = (item.findtext("link") or "").strip()
        raw_desc = item.findtext("description")
        raw_pub = (item.findtext("pubDate") or "").strip()

        link = safe_http_url(raw_link)
        if not link or link in seen_links:
            continue
        link_lower = link.lower()
        if "news.google.com/" not in link_lower and not (
            "linkedin.com/posts/" in link_lower or "linkedin.com/pulse/" in link_lower
        ):
            continue

        # Enforce time window (default: past 1 day / 24 hours)
        posted_dt: datetime | None = None
        if raw_pub:
            try:
                posted_dt = parsedate_to_datetime(raw_pub)
                if posted_dt.tzinfo is None:
                    posted_dt = posted_dt.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                posted_dt = None
        if posted_dt is not None and posted_dt < cutoff:
            continue

        title_clean = re.sub(r"\s*-\s*LinkedIn\s*$", "", raw_title, flags=re.IGNORECASE).strip()
        desc_clean = _clean_rss_text(raw_desc)
        combined = f"{title_clean} {desc_clean}".strip()
        if not combined:
            continue

        if require_hiring and not _HIRING_RE.search(combined):
            continue

        combined_lower = combined.lower()
        if kw_lower and not any(kw in combined_lower for kw in kw_lower):
            continue

        seen_links.add(link)
        short_title = title_clean[:140] if title_clean else desc_clean[:140]
        records.append(
            JobRecord(
                id=stable_id("lipost", link),
                site="linkedin_post",
                job_url=link,
                title=short_title,
                company="LinkedIn Post",
                date_posted=posted_dt.date() if posted_dt else current.date(),
                listing_type="linkedin_post",
                is_remote="remote" in combined_lower,
                description=desc_clean or title_clean,
            )
        )

    return records


def fetch_linkedin_hiring_posts(
    keywords: list[str],
    *,
    hours_old: int = 24,
    require_hiring: bool = True,
    timeout: int = 15,
    max_queries: int = 4,
) -> tuple[list[JobRecord], CrawlStatus]:
    """Search publicly indexed LinkedIn hiring posts from the past `hours_old` hours."""
    days = max(1, math.ceil(hours_old / 24))
    terms = [k.strip() for k in keywords if k.strip()][:max_queries]
    if not terms:
        terms = ["computational biology"]

    all_posts: list[JobRecord] = []
    seen_urls: set[str] = set()
    errors: list[str] = []

    for term in terms:
        q = f'site:linkedin.com/posts hiring "{term}" when:{days}d'
        gnews_url = f"{_GNEWS_RSS}?{urlencode({'q': q, 'hl': 'en', 'gl': 'US', 'ceid': 'US:en'})}"
        bing_q = f'site:linkedin.com/posts hiring "{term}"'
        bing_url = f"{_BING_RSS}?{urlencode({'q': bing_q, 'filters': 'ex1:\"ez1\"', 'format': 'rss'})}"
        try:
            resp = requests.get(
                gnews_url,
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=timeout,
            )
            if resp.status_code != 200:
                resp = requests.get(
                    bing_url,
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=timeout,
                )
            if resp.status_code != 200:
                errors.append(f"{term}: HTTP {resp.status_code}")
                continue
            parsed = parse_linkedin_posts_rss(
                resp.text,
                keywords=keywords,
                hours_old=hours_old,
                require_hiring=require_hiring,
            )
            for post in parsed:
                if post.job_url not in seen_urls:
                    seen_urls.add(post.job_url)
                    all_posts.append(post)
        except Exception as exc:
            errors.append(f"{term}: {sanitize_error(exc)}")

    status = "ok" if all_posts else ("error" if errors and len(errors) == len(terms) else "empty")
    detail = f"last {hours_old}h RSS ({len(terms)} queries)"
    if errors:
        detail = f"{detail}; errors: {'; '.join(errors[:2])}"

    return all_posts, CrawlStatus(
        company="LinkedIn Hiring Posts",
        url="https://www.linkedin.com/posts/",
        kind="linkedin_posts",
        status=status,
        jobs_found=len(all_posts),
        jobs_matched=len(all_posts),
        detail=detail,
    )
