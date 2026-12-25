"""CLI entry point for job-scrapper-bio with full JobSpy parity + company sheet & LinkedIn posts."""

from __future__ import annotations

import argparse
import io
import logging
import os
import signal
import sys
from collections.abc import Sequence
from functools import partial
from pathlib import Path

from jobspy.model import JobType
from jobspy.records import FIELDS, PREVIEW, commas, dumps, save_path

from job_scrapper_bio.pipeline import run_pipeline


def _parse_proxies(text: str) -> list[str]:
    if not os.path.isfile(text):
        return commas(text)
    try:
        rows = Path(text).read_text(encoding="utf-8").splitlines()
    except OSError as error:
        reason = error.strerror or error
        raise argparse.ArgumentTypeError(f"cannot read {text}: {reason}") from None
    return [entry for row in rows if (entry := row.strip()) and entry[0] != "#"]


def _parse_output(text: str) -> str:
    try:
        return save_path(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _parse_fields(text: str) -> list[str]:
    names = FIELDS if text == "all" else commas(text)
    if unknown := [name for name in names if name not in FIELDS]:
        raise argparse.ArgumentTypeError(
            f"unknown {', '.join(unknown)}; use all or any of {', '.join(FIELDS)}"
        )
    return list(dict.fromkeys(names))


def _parse_int_list(text: str) -> list[int]:
    try:
        return [int(item) for item in commas(text)]
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected comma-separated integers, got {text!r}") from None


def _parse_company_pair(text: str) -> tuple[str, str]:
    if "=" not in text:
        raise argparse.ArgumentTypeError(
            f"expected 'Company=https://...' format, got {text!r}"
        )
    company, url = text.split("=", 1)
    if not company.strip() or not url.strip():
        raise argparse.ArgumentTypeError(f"both company and URL are required in {text!r}")
    return company.strip(), url.strip()


def build_parser() -> argparse.ArgumentParser:
    formatter = partial(argparse.RawDescriptionHelpFormatter, max_help_position=30)
    p = argparse.ArgumentParser(
        prog="bio-jobs",
        usage="%(prog)s [QUERY ...] [options]",
        description=(
            "Search job boards via JobSpy, all companies in companies.csv/.xlsx (plus\n"
            "optional extra companies), and past-24h LinkedIn hiring posts across any domain\n"
            "(Computational Biology, Data Science, Software Engineering, etc.)."
        ),
        epilog=f"available --fields (default exports all {len(FIELDS)} JobSpy columns):\n  {', '.join(FIELDS)}",
        formatter_class=formatter,
        allow_abbrev=False,
    )

    search = p.add_argument_group("search (overrides config.yaml)")
    search.add_argument(
        "search_term",
        nargs="*",
        metavar="QUERY",
        help="one or more job titles / search terms (or comma-separated)",
    )
    search.add_argument("--location", metavar="TEXT", help="city, state or country (default: global)")
    search.add_argument("--distance", type=int, metavar="N", help="miles (default 50)")
    search.add_argument("--remote", dest="is_remote", action="store_true", default=None, help="remote jobs only")
    search.add_argument(
        "--no-include-remote",
        dest="include_remote",
        action="store_false",
        default=None,
        help="do not also include remote roles alongside city searches",
    )
    search.add_argument(
        "--job-type",
        choices=[t.value for t in JobType],
        metavar="T",
        help="fulltime, parttime, contract, temporary, internship, perdiem, other, volunteer",
    )
    search.add_argument("--hours-old", type=int, metavar="N", help="posted in the last N hours")
    search.add_argument("--easy-apply", action="store_true", default=None, help="jobs hosted on the board")
    search.add_argument("--country-indeed", metavar="C", help="Indeed, Glassdoor, SEEK country (default: global)")
    search.add_argument("-n", "--results-wanted", type=int, metavar="N", help="results per board")
    search.add_argument("--offset", type=int, metavar="N", help="skip the first N results")

    boards = p.add_argument_group("boards & proxies")
    boards.add_argument("--site", dest="sites", type=commas, metavar="LIST", help="comma list of JobSpy boards")
    boards.add_argument("--fetch-description", action="store_true", default=None, help="fetch each job page")
    boards.add_argument("--description-format", metavar="F", help="markdown (default), html, plain")
    boards.add_argument("--enforce-annual-salary", action="store_true", default=None, help="convert pay to yearly")
    boards.add_argument("--linkedin-company-ids", type=_parse_int_list, metavar="IDS", help="LinkedIn company ids")
    boards.add_argument("--proxies", type=_parse_proxies, metavar="LIST", help="URL, comma list, or proxy file")
    boards.add_argument("--ca-cert", metavar="PATH", help="CA bundle for the proxy")
    boards.add_argument("--user-agent", metavar="TEXT", help="User-Agent header")

    custom = p.add_argument_group("company sheet, keyword matching & LinkedIn posts")
    custom.add_argument("-c", "--config", default="config.yaml", help="YAML config path (default: config.yaml)")
    custom.add_argument("-s", "--sources", default=None, help="replace companies.csv with another .csv or .xlsx")
    custom.add_argument(
        "--extra-sources",
        action="append",
        default=[],
        metavar="FILE",
        help="additional .csv/.xlsx company list to include alongside companies.csv (repeatable)",
    )
    custom.add_argument(
        "--add-company",
        type=_parse_company_pair,
        action="append",
        default=[],
        metavar="NAME=URL",
        help="extra company and career URL to include alongside companies.csv (repeatable)",
    )
    custom.add_argument("--skip-boards", action="store_true", help="skip JobSpy boards; crawl companies + posts")
    custom.add_argument("--skip-companies", action="store_true", help="skip company URLs in companies.csv")
    custom.add_argument("--no-linkedin-posts", action="store_true", help="skip LinkedIn hiring posts search")
    custom.add_argument("--posts-hours", type=int, metavar="N", help="LinkedIn posts lookback in hours (default 24)")
    custom.add_argument("--only-new", action="store_true", help="export only jobs not in seen_jobs.json")
    custom.add_argument("--no-company-filter", action="store_true", help="do not filter company pages by keyword")
    custom.add_argument("--filter-boards", action="store_true", help="also filter JobSpy board results by keywords")
    custom.add_argument(
        "--match-keywords",
        type=commas,
        metavar="LIST",
        help="comma list of keywords to match in title, description, requirements, or experience",
    )

    output = p.add_argument_group("output & resume matching")
    output.add_argument("--fields", type=_parse_fields, metavar="LIST", help="subset of JobSpy columns (or 'all')")
    output.add_argument("-o", "--output", type=_parse_output, metavar="FILE", help="output file (.csv, .json, .jsonl)")
    output.add_argument(
        "--summary-output",
        type=_parse_output,
        metavar="FILE",
        help="second concise CSV path (default: <output>_summary.csv or output/jobs_summary.csv)",
    )
    output.add_argument(
        "--resume",
        metavar="PDF",
        help="path to resume PDF (auto-detects resume PDF in repo folder if omitted)",
    )
    output.add_argument(
        "--no-resume",
        action="store_true",
        help="disable resume matching columns in the second CSV",
    )
    output.add_argument("--stdout", action="store_true", help="also print JSON Lines to stdout")

    diag = p.add_argument_group("diagnostics").add_mutually_exclusive_group()
    diag.add_argument("-q", "--quiet", action="store_const", dest="verbose", const=0, help="errors only")
    diag.add_argument("-v", "--verbose", action="store_const", dest="verbose", const=2, help="verbose info logs")

    return p


def main(argv: Sequence[str] | None = None) -> int:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    parser = build_parser()
    args = parser.parse_args(argv)

    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(format="%(levelname)s: %(name)s: %(message)s")

    try:
        jobs_df, report_df, written_files = run_pipeline(
            config_path=args.config,
            search_term=args.search_term or None,
            sources_override=args.sources,
            extra_sources=args.extra_sources,
            extra_companies=args.add_company,
            sites=args.sites,
            location=args.location,
            distance=args.distance,
            is_remote=args.is_remote,
            include_remote=args.include_remote,
            job_type=args.job_type,
            easy_apply=args.easy_apply,
            country_indeed=args.country_indeed,
            results_wanted=args.results_wanted,
            offset=args.offset,
            hours_old=args.hours_old,
            fetch_description=args.fetch_description,
            description_format=args.description_format,
            enforce_annual_salary=args.enforce_annual_salary,
            linkedin_company_ids=args.linkedin_company_ids,
            proxies=args.proxies,
            ca_cert=args.ca_cert,
            user_agent=args.user_agent,
            verbose=args.verbose,
            fields=args.fields,
            output_path=args.output,
            summary_output_path=args.summary_output,
            resume_path=args.resume,
            use_resume=not args.no_resume,
            skip_boards=args.skip_boards,
            skip_companies=args.skip_companies,
            only_new=True if args.only_new else None,
            no_company_filter=args.no_company_filter,
            match_keywords_override=args.match_keywords,
            include_linkedin_posts=False if args.no_linkedin_posts else None,
            posts_hours=args.posts_hours,
            filter_boards=args.filter_boards,
        )
    except (ValueError, OSError) as error:
        parser.error(str(error))

    saved_list = ", ".join(str(p) for p in written_files)
    print(f"Exported {len(jobs_df)} jobs to {saved_list}", file=sys.stderr)
    if not report_df.empty:
        summary = report_df["status"].value_counts().to_dict()
        print(f"Source crawl summary (output/crawl_report.csv): {summary}", file=sys.stderr)

    if args.stdout and not jobs_df.empty:
        cols = args.fields or [c for c in PREVIEW if c in jobs_df.columns]
        for rec in jobs_df[cols].to_dict("records"):
            cleaned = {k: v for k, v in rec.items() if v is not None}
            sys.stdout.write(dumps(cleaned) + "\n")
        sys.stdout.flush()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
