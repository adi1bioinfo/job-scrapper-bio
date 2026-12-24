"""Concise skill/requirement extraction and resume PDF gap-analysis."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

import pandas as pd
from pypdf import PdfReader

from job_scrapper_bio.models import JobRecord

# Canonical skill display name -> list of regex patterns (matched case-insensitively)
SKILL_LEXICON: tuple[tuple[str, tuple[str, ...]], ...] = (
    # Computational Biology / Bioinformatics / Omics
    ("Computational Biology", (r"\bcomputational\s+biolog(?:y|ist)s?\b",)),
    ("Bioinformatics", (r"\bbioinformatics\b",)),
    ("Genomics", (r"\bgenomics?\b",)),
    ("Transcriptomics", (r"\btranscriptomics?\b",)),
    ("Spatial Transcriptomics", (r"\bspatial\s+transcriptomics?\b",)),
    ("Proteomics", (r"\bproteomics?\b",)),
    ("Metabolomics", (r"\bmetabolomics?\b",)),
    ("Epigenomics", (r"\bepigenomics?\b",)),
    ("Metagenomics", (r"\bmetagenomics?\b",)),
    ("Single-Cell RNA-seq", (r"\b(?:scrna-?seq|single[- ]cell\s+(?:rna[- ]?seq|genomics|transcriptomics))\b",)),
    ("RNA-seq", (r"\brna-?seq\b",)),
    ("NGS", (r"\b(?:ngs|next[- ]generation\s+sequencing)\b",)),
    ("WGS", (r"\b(?:wgs|whole[- ]genome\s+sequencing)\b",)),
    ("WES", (r"\b(?:wes|whole[- ]exome\s+sequencing)\b",)),
    ("GWAS", (r"\bgwas\b",)),
    ("Variant Calling", (r"\bvariant\s+calling\b",)),
    ("Phylogenetics", (r"\bphylogenetics?\b",)),
    ("Structural Biology", (r"\bstructural\s+biology\b",)),
    ("Molecular Dynamics", (r"\bmolecular\s+dynamics\b",)),
    ("Molecular Docking", (r"\bmolecular\s+docking\b",)),
    ("Molecular Modeling", (r"\bmolecular\s+modeling\b",)),
    ("Drug Discovery", (r"\bdrug\s+discovery\b",)),
    ("Cheminformatics", (r"\bchem(?:o)?informatics\b",)),
    ("QSAR", (r"\bqsar\b",)),
    ("AlphaFold", (r"\balphafold\b",)),
    ("Rosetta", (r"\brosetta\b",)),
    ("GROMACS", (r"\bgromacs\b",)),
    ("Bioconductor", (r"\bbioconductor\b",)),
    ("Biopython", (r"\bbiopython\b",)),
    ("DESeq2", (r"\bdeseq2\b",)),
    ("Seurat", (r"\bseurat\b",)),
    ("Scanpy", (r"\bscanpy\b",)),
    ("GATK", (r"\bgatk\b",)),
    ("SAMtools", (r"\bsamtools\b",)),
    ("BWA", (r"\bbwa\b",)),
    ("STAR", (r"\bstar\s+aligner\b",)),
    ("BLAST", (r"\bblast\b",)),
    ("Nextflow", (r"\bnextflow\b",)),
    ("Snakemake", (r"\bsnakemake\b",)),
    ("WDL", (r"\bwdl\b",)),
    ("CWL", (r"\bcwl\b",)),
    # ML / AI / Statistics
    ("Machine Learning", (r"\bmachine\s+learning\b",)),
    ("Deep Learning", (r"\bdeep\s+learning\b",)),
    ("PyTorch", (r"\bpytorch\b",)),
    ("TensorFlow", (r"\btensorflow\b",)),
    ("Scikit-learn", (r"\b(?:scikit-learn|sklearn)\b",)),
    ("NLP", (r"\b(?:nlp|natural\s+language\s+processing)\b",)),
    ("LLM", (r"\b(?:llms?|large\s+language\s+models?)\b",)),
    ("RAG", (r"\brag\b|\bretrieval[- ]augmented\s+generation\b",)),
    ("Generative AI", (r"\bgenerative\s+ai\b",)),
    ("Computer Vision", (r"\bcomputer\s+vision\b",)),
    ("Graph Neural Networks", (r"\b(?:gnns?|graph\s+neural\s+networks?)\b",)),
    ("Transformers", (r"\btransformers?\b",)),
    ("MLOps", (r"\bmlops\b",)),
    ("A/B Testing", (r"\ba/b\s+testing\b",)),
    ("Biostatistics", (r"\bbiostatistics?\b",)),
    ("Statistical Modeling", (r"\bstatistical\s+modeling\b",)),
    ("Survival Analysis", (r"\bsurvival\s+analysis\b",)),
    ("Bayesian Statistics", (r"\bbayesian\b",)),
    # Software Engineering, Data & Cloud
    ("Python", (r"\bpython\b",)),
    ("R", (r"(?<![A-Za-z0-9_])R(?![A-Za-z0-9_])",)),
    ("SQL", (r"\bsql\b",)),
    ("C++", (r"(?<![A-Za-z0-9_])c\+\+(?![A-Za-z0-9_])",)),
    ("C#", (r"(?<![A-Za-z0-9_])c#(?![A-Za-z0-9_])",)),
    ("Go", (r"\bgolang\b",)),
    ("Rust", (r"\brust\b",)),
    ("TypeScript", (r"\btypescript\b",)),
    ("JavaScript", (r"\bjavascript\b",)),
    ("Java", (r"\bjava\b",)),
    ("Perl", (r"\bperl\b",)),
    ("React", (r"\breact(?:\.js|js)?\b",)),
    ("Node.js", (r"\bnode(?:\.js|js)\b",)),
    ("FastAPI", (r"\bfastapi\b",)),
    ("Django", (r"\bdjango\b",)),
    ("Flask", (r"\bflask\b",)),
    ("Spring Boot", (r"\bspring\s+boot\b",)),
    ("REST API", (r"\brest(?:ful)?\s+apis?\b",)),
    ("GraphQL", (r"\bgraphql\b",)),
    ("Microservices", (r"\bmicroservices?\b",)),
    ("System Design", (r"\bsystem\s+design\b",)),
    ("PostgreSQL", (r"\bpostgres(?:ql)?\b",)),
    ("MySQL", (r"\bmysql\b",)),
    ("MongoDB", (r"\bmongodb\b",)),
    ("Redis", (r"\bredis\b",)),
    ("Kafka", (r"\b(?:apache\s+)?kafka\b",)),
    ("Airflow", (r"\b(?:apache\s+)?airflow\b",)),
    ("dbt", (r"\bdbt\b",)),
    ("Snowflake", (r"\bsnowflake\b",)),
    ("Tableau", (r"\btableau\b",)),
    ("Power BI", (r"\bpower\s*bi\b",)),
    ("Pytest", (r"\bpytest\b",)),
    ("Terraform", (r"\bterraform\b",)),
    ("CI/CD", (r"\bci/cd\b",)),
    ("Bash", (r"\b(?:bash|shell\s+scripting)\b",)),
    ("Linux", (r"\blinux\b",)),
    ("Git", (r"\bgit\b",)),
    ("Docker", (r"\bdocker\b",)),
    ("Kubernetes", (r"\b(?:kubernetes|k8s)\b",)),
    ("Singularity", (r"\bsingularity\b",)),
    ("AWS", (r"\b(?:aws|amazon\s+web\s+services)\b",)),
    ("GCP", (r"\b(?:gcp|google\s+cloud)\b",)),
    ("Azure", (r"\bazure\b",)),
    ("PySpark", (r"\bpyspark\b",)),
    ("Spark", (r"\bapache\s+spark\b|\bspark\b",)),
    ("Databricks", (r"\bdatabricks\b",)),
    ("Pandas", (r"\bpandas\b",)),
    ("NumPy", (r"\bnumpy\b",)),
    ("SciPy", (r"\bscipy\b",)),
    # Domain / Translational / Wet-Lab
    ("Oncology", (r"\boncology\b",)),
    ("Immunology", (r"\bimmunology\b",)),
    ("Biomarkers", (r"\bbiomarkers?\b",)),
    ("Clinical Trials", (r"\bclinical\s+trials?\b",)),
    ("Translational Research", (r"\btranslational\s+(?:research|science|medicine)\b",)),
    ("Target Identification", (r"\btarget\s+(?:identification|discovery|validation)\b",)),
    ("CRISPR", (r"\bcrispr\b",)),
    ("Flow Cytometry", (r"\bflow\s+cytometry\b",)),
    ("Mass Spectrometry", (r"\bmass\s+spectrometry\b",)),
    ("Pharmacokinetics", (r"\b(?:pharmacokinetics|pk/pd)\b",)),
    ("Real-World Evidence", (r"\b(?:real[- ]world\s+evidence|rwe|rwd)\b",)),
)

_COMPILED_LEXICON: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = tuple(
    (
        label,
        tuple(
            re.compile(pat, 0 if label == "R" else re.IGNORECASE)
            for pat in patterns
        ),
    )
    for label, patterns in SKILL_LEXICON
)

_DEGREE_RULES: tuple[tuple[str, int, re.Pattern[str]], ...] = (
    ("PhD", 3, re.compile(r"\b(?:ph\.?d\.?|doctorate|doctoral)\b", re.IGNORECASE)),
    ("Master's", 2, re.compile(r"\b(?:master'?s|m\.?s\.?|m\.?sc\.?|m\.?tech)\b", re.IGNORECASE)),
    ("Bachelor's", 1, re.compile(r"\b(?:bachelor'?s|b\.?s\.?|b\.?sc\.?|b\.?tech|b\.?e\.?)\b", re.IGNORECASE)),
)

_YEARS_RE = re.compile(r"(\d+)\s*(?:\+|-\s*\d+)?\s*(?:years?|yrs?)(?:\s+of)?(?:\s+\w+){0,2}\s+experience", re.IGNORECASE)
_RESUME_YEARS_RE = re.compile(r"\b(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b", re.IGNORECASE)
_REQ_YEARS_RE = re.compile(r"^(\d+)\s*\+?\s*(?:-\s*\d+\s*)?(?:years?|yrs?)", re.IGNORECASE)


def extract_resume_text(pdf_path: str | Path) -> str:
    """Extract normalized plain text from a resume PDF."""
    path = Path(pdf_path)
    if not path.is_file():
        raise FileNotFoundError(f"Resume PDF not found: {path}")
    reader = PdfReader(str(path))
    pages = [page.extract_text() or "" for page in reader.pages]
    text = " ".join(" ".join(pages).split())
    if not text:
        raise ValueError(f"Could not extract any text from resume PDF: {path}")
    return text


def discover_resume_pdf(base_dir: Path, explicit_path: str | Path | None = None) -> Path | None:
    """Resolve an explicit resume PDF path or auto-detect one in the working repository."""
    if explicit_path is not None:
        candidate = Path(explicit_path)
        if not candidate.is_absolute() and not candidate.exists():
            candidate = base_dir / candidate
        if not candidate.is_file():
            raise FileNotFoundError(f"Resume PDF not found: {explicit_path}")
        return candidate

    search_dirs = [base_dir]
    if (base_dir / "resume").is_dir():
        search_dirs.append(base_dir / "resume")

    pdfs: list[Path] = []
    for folder in search_dirs:
        pdfs.extend(sorted(folder.glob("*.pdf")))

    if not pdfs:
        return None
    preferred = [p for p in pdfs if any(tag in p.stem.lower() for tag in ("resume", "cv"))]
    if preferred:
        return preferred[0]
    return pdfs[0] if len(pdfs) == 1 else None


def _extract_skills_from_text(text: str, extra_keywords: Sequence[str] = ()) -> list[str]:
    found: list[str] = []
    seen_lower: set[str] = set()

    def _add(item: str) -> None:
        key = item.strip().lower()
        if key and key not in seen_lower:
            seen_lower.add(key)
            found.append(item.strip())

    for label, patterns in _COMPILED_LEXICON:
        if any(pat.search(text) for pat in patterns):
            _add(label)

    for kw in extra_keywords:
        cleaned = kw.strip()
        if not cleaned:
            continue
        pat = re.compile(rf"(?<!\w){re.escape(cleaned)}(?!\w)", re.IGNORECASE)
        if pat.search(text):
            _add(cleaned)

    for degree, _, pat in _DEGREE_RULES:
        if pat.search(text):
            _add(degree)

    return found


def extract_job_skills(job: JobRecord, extra_keywords: Sequence[str] = ()) -> list[str]:
    """Extract concise skills, degrees, and experience requirements from a job posting."""
    skills: list[str] = []
    seen_lower: set[str] = set()

    def _add(item: str) -> None:
        cleaned = " ".join(item.split()).strip(" ,;|")
        if not cleaned or len(cleaned) > 60:
            return
        key = cleaned.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            skills.append(cleaned)

    if job.skills:
        for part in job.skills.split(","):
            _add(part)

    combined = " ".join(
        part
        for part in (job.title, job.description, job.skills, job.job_function, job.experience_range)
        if part
    )
    for token in _extract_skills_from_text(combined, extra_keywords=extra_keywords):
        _add(token)

    if job.experience_range:
        _add(job.experience_range)
    elif combined:
        m = _YEARS_RE.search(combined)
        if m:
            _add(f"{m.group(1)}+ years experience")

    return skills


def analyze_resume_match(
    job_skills: list[str],
    resume_text: str,
    extra_keywords: Sequence[str] = (),
) -> tuple[list[str], list[str]]:
    """Split a job's extracted requirements into satisfied vs missing relative to resume_text."""
    resume_skills = {s.lower() for s in _extract_skills_from_text(resume_text, extra_keywords)}
    resume_degree_rank = max(
        (rank for _, rank, pat in _DEGREE_RULES if pat.search(resume_text)),
        default=0,
    )
    resume_years = max(
        (int(m.group(1)) for m in _YEARS_RE.finditer(resume_text)),
        default=0,
    )
    if resume_years == 0:
        resume_years = max(
            (int(m.group(1)) for m in _RESUME_YEARS_RE.finditer(resume_text) if int(m.group(1)) <= 40),
            default=0,
        )
    degree_rank_map = {label.lower(): rank for label, rank, _ in _DEGREE_RULES}

    matched: list[str] = []
    missing: list[str] = []

    for req in job_skills:
        req_lower = req.lower()
        is_match = False

        if req_lower in degree_rank_map:
            is_match = resume_degree_rank >= degree_rank_map[req_lower]
        elif m_req := _REQ_YEARS_RE.match(req):
            required_years = int(m_req.group(1))
            is_match = resume_years >= required_years
        elif req_lower in resume_skills:
            is_match = True
        else:
            pat = re.compile(rf"(?<!\w){re.escape(req)}(?!\w)", re.IGNORECASE)
            is_match = bool(pat.search(resume_text))

        if is_match:
            matched.append(req)
        else:
            missing.append(req)

    return matched, missing


def build_summary_dataframe(
    jobs: Sequence[JobRecord],
    *,
    resume_text: str | None = None,
    extra_keywords: Sequence[str] = (),
) -> pd.DataFrame:
    """Build the concise second CSV DataFrame (with location and optional resume gap analysis)."""
    base_cols = ["title", "company", "location", "job_url", "site", "key_skills"]
    cols = base_cols + (["matched_requirements", "missing_keywords"] if resume_text else [])

    rows: list[dict[str, object]] = []
    for job in jobs:
        job_skills = extract_job_skills(job, extra_keywords=extra_keywords)
        row: dict[str, object] = {
            "title": job.title,
            "company": job.company,
            "location": job.location,
            "job_url": job.job_url,
            "site": job.site,
            "key_skills": ", ".join(job_skills) if job_skills else None,
        }
        if resume_text:
            matched, missing = analyze_resume_match(
                job_skills, resume_text, extra_keywords=extra_keywords
            )
            row["matched_requirements"] = ", ".join(matched) if matched else None
            row["missing_keywords"] = ", ".join(missing) if missing else None
        rows.append(row)

    return pd.DataFrame(rows, columns=cols)
