"""Offline unit tests for job-scrapper-bio."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import pandas as pd
from jobspy.records import FIELDS as JOBSPY_FIELDS

from job_scrapper_bio.ats import (
    extract_ashby_slug,
    extract_greenhouse_slug,
    extract_lever_slug,
    parse_workday_target,
)
from job_scrapper_bio.cli import build_parser
from job_scrapper_bio.generic import (
    discover_embedded_ats,
    parse_html_job_links,
    parse_jsonld_jobs,
)
from job_scrapper_bio.http_client import sanitize_error
from job_scrapper_bio.linkedin_posts import parse_linkedin_posts_rss
from job_scrapper_bio.loader import load_sources
from job_scrapper_bio.models import JobRecord, SourceKind, safe_http_url
from job_scrapper_bio.pipeline import (
    deduplicate_jobs,
    matches_keywords,
    matches_location,
    sanitize_dataframe_for_csv,
    sort_jobs_india_first,
)
from job_scrapper_bio.resume import (
    analyze_resume_match,
    build_summary_dataframe,
    discover_resume_pdf,
    extract_job_skills,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_job_record_matches_exact_jobspy_columns() -> None:
    assert list(JobRecord.model_fields) == JOBSPY_FIELDS
    assert len(JOBSPY_FIELDS) == 34


def test_cli_supports_job_title_and_jobspy_flags() -> None:
    parser = build_parser()
    args = parser.parse_args(
        [
            "Bioinformatics Scientist",
            "--site",
            "indeed,naukri",
            "--location",
            "Bengaluru",
            "--country-indeed",
            "india",
            "-n",
            "15",
            "--remote",
            "--fetch-description",
            "--fields",
            "title,company,job_url,skills",
            "-o",
            "bio.csv",
            "--only-new",
        ]
    )
    assert args.search_term == ["Bioinformatics Scientist"]
    assert args.sites == ["indeed", "naukri"]
    assert args.location == "Bengaluru"
    assert args.country_indeed == "india"
    assert args.results_wanted == 15
    assert args.is_remote is True
    assert args.fetch_description is True
    assert args.fields == ["title", "company", "job_url", "skills"]
    assert args.output == "bio.csv"
    assert args.only_new is True


def test_cli_supports_multiple_job_titles() -> None:
    parser = build_parser()
    args = parser.parse_args(
        [
            "Data Scientist",
            "Data Analyst",
            "Research Scientist",
            "--country-indeed",
            "india",
        ]
    )
    assert args.search_term == ["Data Scientist", "Data Analyst", "Research Scientist"]
    assert args.country_indeed == "india"


def test_load_sources_from_repo_csv() -> None:
    sources = load_sources(REPO_ROOT / "companies.csv")
    by_name = {s.company.lower(): s for s in sources}

    assert by_name["natera"].kind == SourceKind.GREENHOUSE
    assert by_name["isomorphic labs"].kind == SourceKind.GREENHOUSE
    assert by_name["quantiphi"].kind == SourceKind.WORKDAY
    assert by_name["himalayas"].kind == SourceKind.HIMALAYAS
    assert by_name["linkedin"].kind == SourceKind.JOBSPY_BOARD
    assert by_name["linkedin"].jobspy_site == "linkedin"
    assert by_name["syneron bio"].kind == SourceKind.NO_URL
    assert "keword" in (by_name["iqvia"].notes or "")
    merck_urls = [s for s in sources if s.url and "careers.merckgroup.com" in s.url]
    assert len(merck_urls) == 1


def test_ats_slug_and_target_parsers() -> None:
    assert extract_greenhouse_slug("https://job-boards.greenhouse.io/natera?") == "natera"
    assert (
        extract_greenhouse_slug("https://job-boards.greenhouse.io/isomorphiclabs?gh_src=abc")
        == "isomorphiclabs"
    )
    assert extract_lever_slug("https://jobs.lever.co/some-biotech") == "some-biotech"
    assert extract_ashby_slug("https://jobs.ashbyhq.com/cool-bio") == "cool-bio"
    assert parse_workday_target(
        "https://quantiphi.wd1.myworkdayjobs.com/Careers_at_Quantiphi"
    ) == ("quantiphi.wd1.myworkdayjobs.com", "quantiphi", "Careers_at_Quantiphi")


def test_discover_embedded_ats() -> None:
    html = """
    <html><body>
      <iframe src="https://boards.greenhouse.io/embed/job_board?for=bioco"></iframe>
      <a href="https://jobs.lever.co/bioco">Careers</a>
    </body></html>
    """
    found = discover_embedded_ats(html, "https://bioco.com/careers")
    assert ("greenhouse", "https://boards.greenhouse.io/embed/job_board?for=bioco") in found
    assert ("lever", "https://jobs.lever.co/bioco") in found


def test_parse_jsonld_jobs() -> None:
    html = """
    <html><head>
    <script type="application/ld+json">
    {
      "@context": "https://schema.org/",
      "@type": "JobPosting",
      "title": "Computational Biologist",
      "url": "/jobs/comp-bio-123",
      "datePosted": "2026-12-20",
      "employmentType": "FULL_TIME",
      "jobLocation": {
        "@type": "Place",
        "address": {
          "@type": "PostalAddress",
          "addressLocality": "Hyderabad",
          "addressCountry": "India"
        }
      },
      "description": "<p>RNA-seq and single-cell genomics pipeline development.</p>"
    }
    </script>
    </head><body></body></html>
    """
    jobs = parse_jsonld_jobs(html, "BioCorp", "https://biocorp.example/careers", "biocorp.example")
    assert len(jobs) == 1
    assert jobs[0].title == "Computational Biologist"
    assert jobs[0].job_url == "https://biocorp.example/jobs/comp-bio-123"
    assert jobs[0].location == "Hyderabad, India"
    assert "RNA-seq" in (jobs[0].description or "")


def test_parse_html_job_links_filters_noise_and_unsafe_schemes() -> None:
    html = """
    <html><body>
      <a href="/privacy">Privacy</a>
      <a href="javascript:alert(1)">Apply Bioinformatics</a>
      <a href="/jobs/senior-bioinformatics-scientist">Senior Bioinformatics Scientist</a>
    </body></html>
    """
    jobs = parse_html_job_links(html, "BioCo", "https://bioco.example/careers", "bioco.example")
    assert len(jobs) == 1
    assert jobs[0].title == "Senior Bioinformatics Scientist"
    assert jobs[0].job_url == "https://bioco.example/jobs/senior-bioinformatics-scientist"


def test_keyword_filter_dedup_and_security_helpers() -> None:
    j1 = JobRecord(
        site="greenhouse:natera",
        company="Natera",
        title="=HYPERLINK(\"http://evil\",\"Bioinformatics Scientist\")",
        job_url="https://job-boards.greenhouse.io/natera/jobs/1",
    )
    j2 = JobRecord(
        site="career_html",
        company="Aggregator",
        title="Bioinformatics Scientist",
        job_url="https://job-boards.greenhouse.io/natera/jobs/1/",
    )
    j3 = JobRecord(
        site="greenhouse:natera",
        company="Natera",
        title="Account Executive",
        job_url="https://job-boards.greenhouse.io/natera/jobs/2",
    )

    assert matches_keywords(j1, ["bioinformatics"])
    assert not matches_keywords(j3, ["bioinformatics", "computational biology"])
    deduped = deduplicate_jobs([j2, j1])
    assert len(deduped) == 1
    assert deduped[0].company == "Natera"  # Direct ATS source wins over aggregator
    assert safe_http_url("javascript:alert(1)") is None
    assert sanitize_error("ProxyError: http://alice:s3cr3t@1.2.3.4:8080") == (
        "ProxyError: http://***:***@1.2.3.4:8080"
    )

    df = pd.DataFrame([j1.model_dump()])
    safe_df = sanitize_dataframe_for_csv(df)
    assert str(safe_df["title"].iloc[0]).startswith("'=HYPERLINK")


def test_matches_keywords_in_requirements_and_experience() -> None:
    by_desc = JobRecord(
        site="workday:bayer",
        company="Bayer",
        title="Research Scientist",
        description="Requirements: PhD with experience in single-cell genomics and RNA-seq.",
        job_url="https://bayer.wd3.myworkdayjobs.com/job/1",
    )
    by_exp = JobRecord(
        site="greenhouse:natera",
        company="Natera",
        title="Senior Associate",
        experience_range="3+ years bioinformatics pipeline experience",
        job_url="https://job-boards.greenhouse.io/natera/jobs/9",
    )
    assert matches_keywords(by_desc, ["genomics"])
    assert matches_keywords(by_exp, ["bioinformatics"])
    assert not matches_keywords(by_exp, ["finance"])


def test_parse_linkedin_posts_rss_filters_age_hiring_and_keywords() -> None:
    now = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)
    recent_pub = format_datetime(now - timedelta(hours=6))
    old_pub = format_datetime(now - timedelta(hours=36))

    rss_xml = f"""<?xml version="1.0" encoding="utf-8" ?>
    <rss version="2.0"><channel>
      <item>
        <title>We are hiring a Computational Biology Scientist in India - LinkedIn</title>
        <link>https://news.google.com/rss/articles/good1</link>
        <pubDate>{recent_pub}</pubDate>
        <description>Exciting computational biology opportunity</description>
      </item>
      <item>
        <title>PhD candidate in Bioinformatics shares holiday update - LinkedIn</title>
        <link>https://news.google.com/rss/articles/nohiring</link>
        <pubDate>{recent_pub}</pubDate>
        <description>Great year in bioinformatics</description>
      </item>
      <item>
        <title>We are hiring a Computational Biology Scientist - LinkedIn</title>
        <link>https://news.google.com/rss/articles/old1</link>
        <pubDate>{old_pub}</pubDate>
        <description>Old computational biology post</description>
      </item>
      <item>
        <title>We are hiring a Sales Executive - LinkedIn</title>
        <link>https://news.google.com/rss/articles/wrongkw</link>
        <pubDate>{recent_pub}</pubDate>
        <description>Hiring sales rep</description>
      </item>
    </channel></rss>"""

    posts = parse_linkedin_posts_rss(
        rss_xml,
        keywords=["computational biology", "bioinformatics"],
        hours_old=24,
        require_hiring=True,
        now=now,
    )
    assert len(posts) == 1
    assert posts[0].site == "linkedin_post"
    assert posts[0].job_url == "https://news.google.com/rss/articles/good1"
    assert posts[0].company == "LinkedIn Post"


def test_skill_extraction_and_resume_gap_analysis(tmp_path: Path) -> None:
    job = JobRecord(
        site="greenhouse:natera",
        company="Natera",
        title="Computational Biologist",
        description=(
            "Requirements: PhD in Bioinformatics or related field with 3+ years of experience. "
            "Strong Python, R, RNA-seq, scRNA-seq, Nextflow, and AWS skills required."
        ),
        job_url="https://job-boards.greenhouse.io/natera/jobs/42",
    )
    skills = extract_job_skills(job)
    assert "Computational Biology" in skills
    assert "Bioinformatics" in skills
    assert "Python" in skills
    assert "R" in skills
    assert "Single-Cell RNA-seq" in skills
    assert "Nextflow" in skills
    assert "AWS" in skills
    assert "PhD" in skills
    assert "3+ years experience" in skills

    resume_text = (
        "PhD in Computational Biology. 4+ years of experience analyzing RNA-seq and "
        "single-cell RNA-seq datasets using Python and R."
    )
    matched, missing = analyze_resume_match(skills, resume_text)
    assert "Python" in matched
    assert "R" in matched
    assert "PhD" in matched
    assert "3+ years experience" in matched
    assert "Nextflow" in missing
    assert "AWS" in missing

    # Summary CSV without resume -> 6 columns (includes location)
    no_res_df = build_summary_dataframe([job])
    assert list(no_res_df.columns) == ["title", "company", "location", "job_url", "site", "key_skills"]

    # Summary CSV with resume -> 8 columns (adds matched_requirements & missing_keywords)
    with_res_df = build_summary_dataframe([job], resume_text=resume_text)
    assert list(with_res_df.columns) == [
        "title",
        "company",
        "location",
        "job_url",
        "site",
        "key_skills",
        "matched_requirements",
        "missing_keywords",
    ]
    assert "Python" in str(with_res_df["matched_requirements"].iloc[0])
    assert "Nextflow" in str(with_res_df["missing_keywords"].iloc[0])

    # Auto-discovery prefers *resume*.pdf in working directory
    (tmp_path / "other.pdf").write_bytes(b"%PDF-1.4")
    resume_file = tmp_path / "my_resume.pdf"
    resume_file.write_bytes(b"%PDF-1.4")
    assert discover_resume_pdf(tmp_path) == resume_file


def test_dedup_by_title_company_location_and_india_first_sorting() -> None:
    hyd_a = JobRecord(
        site="indeed",
        company="Amgen",
        title="Data Scientist",
        location="Hyderabad, India",
        job_url="https://in.indeed.com/viewjob?jk=1",
    )
    hyd_dup = JobRecord(
        site="career_html",
        company="Amgen",
        title="Data Scientist",
        location="Hyderabad, India",
        job_url="https://careers.amgen.com/job/99",
    )
    blr = JobRecord(
        site="linkedin",
        company="IBM",
        title="Data Scientist",
        location="Bengaluru, Karnataka, India",
        job_url="https://www.linkedin.com/jobs/view/2",
    )
    uk = JobRecord(
        site="indeed",
        company="GSK",
        title="Software Engineer",
        location="London, UK",
        job_url="https://uk.indeed.com/viewjob?jk=3",
    )
    us = JobRecord(
        site="greenhouse:natera",
        company="Natera",
        title="Software Engineer",
        location="Austin, TX",
        job_url="https://job-boards.greenhouse.io/natera/jobs/4",
    )
    rem = JobRecord(
        site="himalayas",
        company="RemoteCo",
        title="Software Engineer",
        location="Remote",
        is_remote=True,
        job_url="https://himalayas.app/jobs/5",
    )

    deduped = deduplicate_jobs([hyd_dup, us, hyd_a, blr, uk, rem])
    assert len(deduped) == 5
    # Same (title, company, location) kept the higher-priority Indeed entry
    assert any(j.job_url == "https://in.indeed.com/viewjob?jk=1" for j in deduped)
    assert not any(j.job_url == "https://careers.amgen.com/job/99" for j in deduped)

    ordered = sort_jobs_india_first(deduped)
    assert [j.location for j in ordered] == [
        "Bengaluru, Karnataka, India",
        "Hyderabad, India",
        "London, UK",
        "Austin, TX",
        "Remote",
    ]

    # City filter always keeps remote roles too
    assert matches_location(rem, ["hyderabad"], include_remote=True)
    assert matches_location(hyd_a, ["hyderabad"], include_remote=True)
    assert not matches_location(uk, ["hyderabad"], include_remote=True)


def test_extra_sources_and_inline_company_merging(tmp_path: Path) -> None:
    base_csv = tmp_path / "base.csv"
    base_csv.write_text("Company,link\nNatera,https://job-boards.greenhouse.io/natera\n", encoding="utf-8")
    extra_csv = tmp_path / "extra.csv"
    extra_csv.write_text("Company,link\nStripe,https://stripe.com/jobs\n", encoding="utf-8")

    sources = load_sources(
        base_csv,
        extra_paths=[extra_csv],
        extra_entries=[("OpenAI", "https://openai.com/careers")],
    )
    names = [s.company for s in sources]
    assert names == ["Natera", "Stripe", "OpenAI"]
