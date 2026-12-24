# job-scrapper-bio

A general-purpose, extensible job search aggregator for **any domain**—**Computational Biology**, **Bioinformatics**, **Data Science**, **Software Engineering**, and more. It combines major job boards (via [`JobSpy`](https://github.com/speedyapply/JobSpy)), direct ATS & career-page crawlers for your custom company list (`companies.csv` / `.xlsx` plus optional extra company lists), and **past-24h LinkedIn hiring posts**, exporting full job data alongside a concise skill and resume-gap summary CSV.

---

## How It Helps Your Job Search

* **Surface Hidden & Direct-Apply Roles Early:** Many companies post openings on their own ATS or career pages (Greenhouse, Lever, Ashby, Workday) before—or without—promoting them heavily on job boards, and recruiters often announce roles on LinkedIn first. Aggregating direct company crawls alongside past-24h LinkedIn `"hiring"` posts helps you apply early.
* **Replace Manual Tab-Hopping:** Instead of checking LinkedIn, Indeed, Naukri, Glassdoor, and dozens of company career pages one by one, a single command collects, filters, and deduplicates everything into clean, spreadsheet-ready CSVs.
* **Prioritize Actionable Locations Automatically:** Global search with India-first sorting and automatic remote inclusion keeps local, remote, and international opportunities organized without manual spreadsheet cleanup.
* **Tailor Applications Faster with Resume Gap Analysis:** The summary CSV extracts `key_skills` for every role and compares them against your resume PDF (`matched_requirements` and `missing_keywords`), so you can immediately gauge fit and spot keywords to highlight before applying.
* **Run Daily Checks Without Noise:** Use `--only-new` to export only openings that weren't in previous runs (`output/seen_jobs.json`), making daily or scheduled job checks effortless.

---

## Key Features

* **Works for Any Role:** Search **Data Scientist**, **Software Engineer**, **ML Engineer**, **Computational Biologist**, or any title—the skill extractor covers Software Engineering, Data/Cloud, ML/AI, and Bioinformatics/Pharma.
* **Global Search by Default + Remote Always Included:**
  * Omit `--location` and `--country-indeed` to run a **global search** across countries (`india`, `usa`, `uk` configurable in `config.yaml`) and all global company sites.
  * When you search a specific city (e.g. `--location "Hyderabad"`), **remote opportunities are automatically included** alongside city results (`--no-include-remote` to disable).
* **Indian Cities First, Then Global Alphabetical Sorting:** Both output CSVs automatically sort results starting with **Indian cities alphabetically** (`Bengaluru`, `Chennai`, `Hyderabad`, `Mumbai`, `Pune`, ...), followed by **other countries alphabetically** by country and city.
* **Exact Deduplication Across Both CSVs:** Deduplicates by URL and by `(title, company, location)` so only one entry is kept when multiple portals list the same role at the same company and location.
* **Custom Company Lists + On-Demand Extra Companies:**
  * Always includes `companies.csv` (or `.xlsx`), supporting **Greenhouse**, **Lever**, **Ashby**, **Workday**, **Himalayas**, **JSON-LD (`schema.org/JobPosting`)**, embedded ATS discovery, and HTML job-link crawling.
  * Append extra companies anytime without editing `companies.csv` using `--extra-sources extra.csv` or `--add-company "Company=https://..."`.
* **Deep Keyword Matching + Past-24h LinkedIn Hiring Posts:**
  * Matches keywords across **title, description, requirements, skills, and experience**.
  * Includes publicly indexed `linkedin.com/posts` from the last **24 hours** containing `"hiring"` and your keywords.
* **Dual CSV Outputs + Resume PDF Gap Analysis:**
  1. **Full CSV (`output/jobs.csv` or `-o file.csv`):** All 34 standard `JobSpy` columns (or `--fields` subset), formula-escaped for Excel/Sheets.
  2. **Concise Summary CSV (`output/jobs_summary.csv` or `<file>_summary.csv`):**
     * Without resume: `title`, `company`, `location`, `job_url`, `site`, `key_skills`
     * With resume PDF: `title`, `company`, `location`, `job_url`, `site`, `key_skills`, `matched_requirements`, `missing_keywords` *(these 2 columns appear **only** in the second CSV)*.

---

## Project Structure

```text
job-scrapper-bio/
├── companies.csv               # Default company & portal list (.csv or .xlsx)
├── config.yaml                 # Default settings (global search, keywords, resume, exports)
├── filter_options.csv          # Complete CSV reference of every filter flag and its use case
├── job_scrapper_bio/
│   ├── ats/                    # Greenhouse, Lever, Ashby, Workday, Himalayas API fetchers
│   ├── boards.py               # JobSpy integration (global multi-country + remote passes)
│   ├── generic.py              # Embedded ATS discovery, JSON-LD & HTML career scraper
│   ├── http_client.py          # Bounded HTTP client with credential-safe error redaction
│   ├── linkedin_posts.py       # Past-24h public LinkedIn hiring post search
│   ├── loader.py               # CSV/Excel loader + extra-company merging & URL classifier
│   ├── models.py               # 34-column JobRecord & CrawlStatus Pydantic models
│   ├── pipeline.py             # Filtering, (title, company, location) dedup, India-first sorting & exports
│   ├── resume.py               # PDF resume parser, skill extractor & gap matcher
│   └── cli.py                  # `bio-jobs` CLI
├── tests/
│   └── test_pipeline.py        # Offline unit tests
└── output/                     # Local exports (gitignored)
```

---

## Installation

Requires **Python 3.10+**.

```powershell
cd D:\job-scrapper-bio
pip install -e D:\JobSpy
pip install -e ".[dev]"
```

*(Personal resumes `*.pdf` and `output/` are in `.gitignore` so sensitive files are never committed to GitHub.)*

---

## All Filter Options & Use Cases

The full filter matrix is also included as a spreadsheet in [`filter_options.csv`](filter_options.csv).

### Search, Location & Remote Filters
| Flag | Default | Use Case |
| :--- | :--- | :--- |
| `QUERY` | `config.yaml` | Target any job title (e.g. `"Software Engineer"`, `"Data Scientist"`, `"Computational Biology"`). |
| `--location TEXT` | `null` (Global) | Search a specific city/region (remote opportunities are still included automatically). |
| `--country-indeed C` | `null` (Global) | Scope Indeed/Glassdoor/SEEK to one country; omit for global search (`global_countries` in `config.yaml`). |
| `--remote` | `false` | Return remote positions only. |
| `--no-include-remote` | `false` | Disable automatic inclusion of remote jobs alongside a `--location` city search. |
| `--distance N` | `50` | Radius in miles around `--location`. |
| `--job-type T` | All | `fulltime`, `parttime`, `contract`, `temporary`, `internship`, `perdiem`, `other`, `volunteer`. |
| `--hours-old N` | Any | Filter boards to jobs posted within the last *N* hours. |
| `--easy-apply` | `false` | Board-hosted applications only. |
| `-n` / `--results-wanted N` | `20` | Max results per job board per query. |
| `--offset N` | `0` | Skip first *N* results for pagination. |

### Boards, Proxies & Descriptions
| Flag | Default | Use Case |
| :--- | :--- | :--- |
| `--site LIST` | `indeed,linkedin,glassdoor,naukri` | Select boards (e.g. `--site indeed,naukri` to avoid LinkedIn/Glassdoor rate limits). |
| `--fetch-description` | `false` | Fetch full descriptions on boards that omit them in search results. |
| `--description-format F` | `markdown` | `markdown`, `html`, or `plain`. |
| `--enforce-annual-salary` | `false` | Normalize hourly/daily/monthly pay to yearly. |
| `--linkedin-company-ids IDS` | `null` | Restrict LinkedIn search to specific numeric company IDs. |
| `--proxies LIST` | `null` | Proxy URL, comma list, or proxy file path (`user:pass@host:port`) for `403`/`429` mitigation. |
| `--ca-cert PATH` | `null` | Custom CA cert bundle for proxy TLS. |
| `--user-agent TEXT` | `null` | Custom `User-Agent` header. |

### Company Lists, Keywords, LinkedIn Posts & Resume Matching
| Flag | Default | Use Case |
| :--- | :--- | :--- |
| `-c` / `--config PATH` | `config.yaml` | Use separate configs (e.g., `swe_config.yaml` vs `bio_config.yaml`). |
| `-s` / `--sources FILE` | `companies.csv` | Replace `companies.csv` with a completely different `.csv` or `.xlsx` list. |
| `--extra-sources FILE` | `[]` | Merge an extra `.csv`/`.xlsx` company list **alongside** `companies.csv` (repeatable). |
| `--add-company NAME=URL` | `[]` | Add extra `'Company=https://...'` pairs from CLI **alongside** `companies.csv` (repeatable). |
| `--match-keywords LIST` | `QUERY` / `config.yaml` | Match keywords across job title, description, requirements, skills, and experience. |
| `--filter-boards` | `false` | Also apply `--match-keywords` post-filtering to JobSpy board results. |
| `--no-company-filter` | `false` | Keep all openings from `companies.csv` without keyword filtering. |
| `--skip-boards` / `--skip-companies` | `false` | Run only company crawlers+posts or only JobSpy boards+posts. |
| `--posts-hours N` | `24` | Lookback window in hours for public LinkedIn `"hiring"` posts. |
| `--no-linkedin-posts` | `false` | Skip LinkedIn hiring posts. |
| `--only-new` | `false` | Export only jobs not seen in previous runs (`output/seen_jobs.json`). |
| `--resume PDF` | Auto-detect `*.pdf` | Compare job requirements against your resume PDF (`matched_requirements` & `missing_keywords` in CSV #2 only). |
| `--no-resume` | `false` | Omit resume columns from CSV #2. |

### Output & Diagnostics
| Flag | Default | Use Case |
| :--- | :--- | :--- |
| `-o` / `--output FILE` | `output/jobs.csv` | Custom `.csv`, `.json`, or `.jsonl` path for CSV #1. |
| `--summary-output FILE` | `<output>_summary.csv` | Custom path for concise CSV #2 (`title, company, location, job_url, site, key_skills` + resume columns). |
| `--fields LIST` | All 34 columns | Filter columns in CSV #1 (`all` or comma list). |
| `--stdout` | `false` | Print preview JSON Lines to stdout. |
| `-q` / `-v` | `1` (warnings) | Quiet (`errors` only) or verbose (`info` logs). |

---

## Search Examples

### 1. Domain & Multiple-Keyword Searches
```powershell
# Computational Biology with multiple skill keywords (applied to both boards and company crawlers)
bio-jobs "Computational Biology" --match-keywords "computational biology,python,molecular dynamics,data analysis,machine learning,ml" --filter-boards -o output/compbio_jobs.csv

# Target Molecular Dynamics & Structural Biology roles specifically
bio-jobs "Molecular Dynamics" --match-keywords "molecular dynamics,gromacs,amber,structural biology,python" --filter-boards --fetch-description -o output/md_jobs.csv

# Data Science / ML Engineer search with resume gap analysis
bio-jobs "Machine Learning Engineer" --match-keywords "python,pytorch,llm,mlops,machine learning" --filter-boards --resume my_resume.pdf -o output/ml_jobs.csv
```

### 2. Country, City & Remote Filtering
```powershell
# Global search (omit --location and --country-indeed -> searches India, USA, UK + all companies + remote; sorts India first)
bio-jobs "Bioinformatics" --resume my_resume.pdf -o output/bio_global.csv

# Single-country search (India only on Indeed/Glassdoor) + automatic remote roles
bio-jobs "Data Scientist" --country-indeed india --location "Hyderabad" -o output/ds_hyderabad_and_remote.csv

# Single-country search (USA only) for recent full-time roles posted in the last 72 hours
bio-jobs "Computational Biologist" --country-indeed usa --job-type fulltime --hours-old 72 -o output/compbio_usa_72h.csv

# Remote-only roles worldwide
bio-jobs "Bioinformatics Scientist" --remote --match-keywords "python,nextflow,genomics,rna-seq" --filter-boards -o output/bio_remote_only.csv

# Strict city-only search (exclude remote roles)
bio-jobs "Software Engineer" --location "Bengaluru" --no-include-remote --site indeed,naukri -o output/swe_bengaluru_onsite.csv
```

### 3. Multiple Inputs (Extra Company Lists, Boards, LinkedIn Posts & Configs)
```powershell
# Merge multiple extra company files AND inline companies alongside companies.csv
bio-jobs "Computational Biology" --extra-sources biotech_startups.csv --extra-sources pharma_europe.xlsx --add-company "DeepMind=https://job-boards.greenhouse.io/deepmind" --add-company "Recursion=https://boards.greenhouse.io/recursionpharmaceuticals" -o output/compbio_expanded.csv

# Replace companies.csv with a custom list and use a domain-specific config.yaml
bio-jobs "Software Engineer" -c swe_config.yaml -s tech_companies.csv --site indeed,linkedin,naukri -n 30 -o output/swe_custom.csv

# Crawl only your company lists + past-48h LinkedIn hiring posts (skip JobSpy boards)
bio-jobs "Bioinformatics" --skip-boards --posts-hours 48 --no-company-filter -o output/companies_and_posts.csv

# Fetch more results per board with proxies to avoid rate limits
bio-jobs "Data Analyst" --site indeed,naukri --results-wanted 40 --proxies proxies.txt -o output/da_40.csv
```

### 4. Output Filenames, Formats & Incremental Daily Runs
```powershell
# Custom paths for BOTH the full CSV and the concise summary CSV (default summary is <output>_summary.csv)
bio-jobs "Computational Biology" --resume my_resume.pdf -o output/compbio_full.csv --summary-output output/compbio_shortlist.csv

# Export only selected columns to CSV #1, or export as JSON Lines (.jsonl)
bio-jobs "Python Developer" --fields "title,company,location,job_url,date_posted,min_amount,max_amount" -o output/python_slim.csv
bio-jobs "Bioinformatics" -o output/bio_jobs.jsonl --summary-output output/bio_summary.csv

# Daily incremental check: export only jobs not seen in previous runs (tracked in output/seen_jobs.json)
bio-jobs "Computational Biology" --only-new --hours-old 24 --resume my_resume.pdf -o output/daily_new_jobs.csv
```

## Running Tests

```powershell
pytest -v
```
