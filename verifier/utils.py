import re
import time
import docx
import pdfplumber
import requests
from io import BytesIO
from rapidfuzz import fuzz
from xhtml2pdf import pisa
from django.template.loader import render_to_string
from .models import Paper, Citation, Reference, VerificationResult


# ====================== TEXT EXTRACTION ======================

def extract_text_from_file(file_path: str) -> str:
    """Extract text from PDF, DOCX or TXT"""
    try:
        if file_path.lower().endswith(".pdf"):
            with pdfplumber.open(file_path) as pdf:
                return "\n\n".join(
                    page.extract_text(x_tolerance=3) or "" for page in pdf.pages
                )
        elif file_path.lower().endswith(".docx"):
            doc = docx.Document(file_path)
            return "\n".join(p.text for p in doc.paragraphs)
        elif file_path.lower().endswith(".txt"):
            with open(file_path, "r", encoding="utf-8") as f:
                return f.read()
        return ""
    except Exception as e:
        return f"[EXTRACTION FAILED: {type(e).__name__}: {str(e)}]"


def find_references_section(text: str) -> str:
    """Try to locate the references/bibliography block"""
    markers = [
        r'\n\s*(references|bibliography|works\s+cited|reference\s+list|literature\s+cited)\b',
        r'\n\s*reference[s]?\s*\n',
    ]
    text_lower = text.lower()
    start = len(text)
    for marker in markers:
        for m in re.finditer(marker, text_lower, re.IGNORECASE):
            if m.start() < start:
                start = m.start()
    return text[start:] if start < len(text) else text


def split_references(section: str) -> list[str]:
    """Split reference entries using common patterns"""
    section = section.strip()
    # Numbered style
    if re.search(r'(?m)^\s*[\[\(]?\d+[\]\)]?\.?\s', section):
        parts = re.split(r'(?m)^(\s*[\[\(]?\d+[\]\)]?\.?\s)', section)
        refs = [parts[i] + (parts[i+1] or '') for i in range(1, len(parts), 2)]
        return [r.strip() for r in refs if len(r.strip()) > 30]

    # Hanging indent / APA style
    lines = section.splitlines()
    refs, current = [], []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            if current:
                refs.append(" ".join(current).strip())
                current = []
        elif re.match(r'^[A-Z\[\(]', stripped) and (not current or len(current) > 2):
            if current:
                refs.append(" ".join(current).strip())
            current = [stripped]
        else:
            current.append(stripped)
    if current:
        refs.append(" ".join(current).strip())
    return [r for r in refs if len(r) > 40]


def parse_reference_fields(ref_text: str) -> dict:
    """Basic parsing of reference string"""
    ref = ref_text.strip()
    doi_match = re.search(r'(10\.\d{4,9}/[-._;()/:A-Z0-9]+)', ref, re.I)
    year_match = re.search(r'\b(19\d{2}|20\d{2})\b', ref)

    title_candidates = re.findall(
        r'(?<=[\)\]]\s)([^.]+?\.[^.]+?)(?=\.\s*(?:[A-Z]|https?|\[))', ref
    )
    title = max(title_candidates, key=len).strip() if title_candidates else ""

    return {
        "authors_str": re.split(r'\.\s', ref)[0] if '.' in ref else "",
        "year": year_match.group(0) if year_match else "",
        "title": title,
        "doi": doi_match.group(0) if doi_match else "",
        "source": ref.split(title, 1)[-1].strip(" .")[:300] if title else ""
    }


def extract_citations(text: str) -> list[str]:
    """Extract in-text citations (APA, numeric styles)"""
    patterns = [
        r'\([A-Z][^()]+?,\s*\d{4}[a-z]?\)',
        r'(?<!\w)[A-Z][\w\s&]+?(?:\s+et\s+al\.)?\s*\(\d{4}[a-z]?\)',
        r'\[\s*\d+(?:[-,]\s*\d+)*\s*\]',
    ]
    citations = set()
    for pat in patterns:
        for m in re.finditer(pat, text):
            citations.add(m.group(0).strip())
    return sorted(list(citations))


# ====================== VERIFICATION ======================

def verify_reference(query: str) -> dict:
    """Simple Semantic Scholar lookup"""
    params = {"query": query[:400], "limit": 1, "fields": "title,year,venue"}
    try:
        r = requests.get(
            "https://api.semanticscholar.org/graph/v1/paper/search",
            params=params,
            timeout=8,
        )
        if r.status_code == 200:
            data = r.json()
            if data.get("data"):
                paper = data["data"][0]
                return {
                    "found": True,
                    "title": paper.get("title"),
                    "year": paper.get("year"),
                    "source": paper.get("venue"),
                }
    except Exception:
        pass
    return {"found": False}


# ====================== HELPERS ======================

def update_progress(paper: Paper, percent: int | None, message: str):
    if percent is not None:
        paper.progress = percent
    paper.log += f"{message}\n"
    paper.save(update_fields=["progress", "log"])


def render_to_pdf(html_string: str) -> bytes | None:
    result = BytesIO()
    pdf = pisa.CreatePDF(html_string, dest=result)
    if not pdf.err:
        return result.getvalue()
    return None


def correct_citation(citation: str, reference_list: list[str]) -> dict | None:
    best = None
    score = 0
    for ref in reference_list:
        sim = fuzz.token_sort_ratio(citation.lower(), ref.lower())
        if sim > score:
            score = sim
            best = ref
    return {"corrected": best, "confidence": score} if score > 82 else None


# ====================== MAIN PROCESSING ======================

def process_paper(paper: Paper):
    try:
        update_progress(paper, 5, "Starting processing...")

        text = extract_text_from_file(paper.file.path)
        if not text or "EXTRACTION FAILED" in text:
            update_progress(paper, 100, "Failed: Could not extract text")
            paper.status = "failed"
            paper.save()
            return

        update_progress(paper, 20, "Text extracted successfully")

        # Extract & save citations
        citations = extract_citations(text)
        for c in citations:
            Citation.objects.create(paper=paper, raw_text=c)
        update_progress(paper, 35, f"Saved {len(citations)} in-text citations")

        # Extract references section
        refs_section = find_references_section(text)
        refs = split_references(refs_section)
        refs = [r.strip() for r in refs if len(r.strip()) > 40]

        total_refs = len(refs)
        if total_refs == 0:
            update_progress(paper, 100, "No references section found")
            paper.status = "completed"
            paper.save()
            return

        update_progress(paper, 40, f"Found {total_refs} reference entries")

        # Process each reference
        for i, ref_text in enumerate(refs):
            parsed = parse_reference_fields(ref_text)

            ref_obj = Reference.objects.create(
                paper=paper,
                reference_text=ref_text[:1500],
                extracted_authors=parsed["authors_str"],
                extracted_year=parsed["year"],
                extracted_title=parsed["title"],
                extracted_doi=parsed["doi"],
                extracted_source=parsed["source"],
            )

            # Try verification
            result = verify_reference(parsed["title"] or ref_text[:400])

            VerificationResult.objects.create(
                reference=ref_obj,
                found_online=result["found"],
                matched_title=result.get("title"),
                matched_year=str(result.get("year")) if result.get("year") else None,
                source_api="semanticscholar",
            )

            percent = 40 + int(((i + 1) / total_refs) * 55)
            update_progress(paper, percent, f"Processed reference {i+1}/{total_refs}")

            time.sleep(0.8)  # polite delay

        update_progress(paper, 98, "Finalizing results...")
        paper.status = "completed"
        paper.save()
        update_progress(paper, 100, "Processing complete")

    except Exception as e:
        paper.status = "failed"
        paper.save()
        update_progress(paper, 100, f"Processing failed: {type(e).__name__}: {str(e)}")