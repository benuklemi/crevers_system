import re
import time
import docx
import pdfplumber
import requests
from io import BytesIO
from rapidfuzz import fuzz
from xhtml2pdf import pisa
from django.conf import settings
from django.template.loader import render_to_string
from django.utils import timezone

from .models import Paper, Citation, Reference, VerificationResult


# ────────────────────────────────────────────────
#   API CONFIG – should be moved to settings.py later
# ────────────────────────────────────────────────

OPENALEX_EMAIL = getattr(settings, "OPENALEX_EMAIL", "no-reply@example.com")
USE_GOOGLE_SCHOLAR = getattr(settings, "USE_GOOGLE_SCHOLAR", False)


def update_progress(paper: Paper, percent: int | None, message: str):
    if percent is not None:
        paper.progress = min(max(percent, 0), 100)
    paper.log += f"[{timezone.now():%H:%M:%S}] {message}\n"
    paper.save(update_fields=["progress", "log"])


def render_to_pdf(html_string: str) -> bytes | None:
    result = BytesIO()
    pdf = pisa.CreatePDF(html_string, dest=result)
    if not pdf.err:
        return result.getvalue()
    return None


# ────────────────────────────────────────────────
#   TEXT EXTRACTION & PARSING
# ────────────────────────────────────────────────

def extract_text_from_file(path: str) -> str:
    try:
        if path.lower().endswith(".pdf"):
            with pdfplumber.open(path) as pdf:
                pages = [p.extract_text(x_tolerance=3) or "" for p in pdf.pages]
                return "\n\n".join(pages)
        elif path.lower().endswith(".docx"):
            doc = docx.Document(path)
            return "\n".join(para.text for para in doc.paragraphs if para.text.strip())
        elif path.lower().endswith(".txt"):
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read()
        return ""
    except Exception as e:
        return f"[EXTRACTION ERROR] {type(e).__name__}: {str(e)}"


def parse_reference_fields(text: str) -> dict:
    text = text.strip()
    doi = re.search(r'(10\.\d{4,9}/[-._;()/:A-Z0-9]+)', text, re.I)
    year = re.search(r'\b(19\d{2}|20\d{2})\b', text)

    # Very simple title heuristic
    title_match = re.search(r'(?<=[\)\]]\s)(.+?)(?=\.\s*(?:[A-Z][a-z]|\d{4}|https?://|\[))', text)
    title = title_match.group(1).strip() if title_match else ""

    # Authors – first part before year or title
    authors_part = re.split(r'\(\d{4}\)', text)[0].strip() if year else text.split('.')[0].strip()

    return {
        "doi": doi.group(1) if doi else "",
        "year": year.group(0) if year else "",
        "title": title,
        "authors_str": authors_part,
    }


def extract_citations(text: str) -> list[str]:
    patterns = [
        r'\([A-Za-z][^()]+?,\s*\d{4}[a-z]?\)',
        r'(?<!\w)[A-Za-z][\w\s&]+?(?:\s+et\s+al\.)?\s*\(\d{4}[a-z]?\)',
        r'\[\s*\d+(?:[-–]\d+)*(?:,\s*\d+)*\s*\]',
    ]
    matches = set()
    for pat in patterns:
        matches.update(re.findall(pat, text))
    return sorted(matches)


def verify_reference(raw_ref: str) -> dict:
    parsed = parse_reference_fields(raw_ref)
    candidates = []

    # 1. DOI resolver (highest trust)
    if parsed["doi"]:
        try:
            r = requests.head(f"https://doi.org/{parsed['doi']}", timeout=7, allow_redirects=True)
            if r.status_code < 400:
                return {
                    "found": True,
                    "method": "doi",
                    "doi": parsed["doi"],
                    "confidence": 100.0,
                    "url": f"https://doi.org/{parsed['doi']}",
                    "candidates": []
                }
        except:
            pass

    # 2. Crossref
    if parsed["title"] and len(parsed["title"]) > 8:
        try:
            q = f"{parsed['title']} {parsed['authors_str']}"
            r = requests.get(
                "https://api.crossref.org/works",
                params={"query.bibliographic": q, "rows": 4, "select": "DOI,title,author,published"},
                headers={"User-Agent": "CitationVerifier/1.0", "mailto": OPENALEX_EMAIL},
                timeout=10
            )
            if r.status_code == 200:
                items = r.json()["message"].get("items", [])
                for item in items:
                    t = (item.get("title") or [""])[0]
                    conf = fuzz.token_sort_ratio(parsed["title"].lower(), t.lower()) * 100
                    candidates.append({
                        "method": "crossref",
                        "title": t,
                        "year": item.get("published", {}).get("date-parts", [[None]])[0][0],
                        "doi": item.get("DOI"),
                        "url": f"https://doi.org/{item['DOI']}" if item.get("DOI") else None,
                        "confidence": round(conf, 1)
                    })
        except:
            pass

    # 3. OpenAlex (main fallback)
    if parsed["title"] and len(parsed["title"]) > 8:
        try:
            params = {"search": parsed["title"], "per-page": 4, "mailto": OPENALEX_EMAIL}
            if parsed["year"]:
                params["filter"] = f"publication_year:{int(parsed['year'])-1}-{int(parsed['year'])+1}"
            r = requests.get("https://api.openalex.org/works", params=params, timeout=10)
            if r.status_code == 200:
                for item in r.json().get("results", []):
                    t = item.get("title", "")
                    conf = fuzz.token_sort_ratio(parsed["title"].lower(), t.lower()) * 100
                    candidates.append({
                        "method": "openalex",
                        "title": t,
                        "year": item.get("publication_year"),
                        "doi": item.get("doi"),
                        "url": item.get("doi_url") or item.get("openalex"),
                        "confidence": round(conf, 1)
                    })
        except:
            pass

    # 4. Google Scholar (disabled by default – high block risk)
    if USE_GOOGLE_SCHOLAR and parsed["title"]:
        try:
            from scholarly import scholarly
            q = f"{parsed['title']} {parsed['authors_str']}"
            pubs = list(scholarly.search_pubs(q))[:3]
            for p in pubs:
                t = p.bib.get("title", "")
                conf = fuzz.token_sort_ratio(parsed["title"].lower(), t.lower()) * 100
                candidates.append({
                    "method": "google-scholar",
                    "title": t,
                    "year": p.bib.get("pub_year"),
                    "url": p.bib.get("url", ""),
                    "confidence": round(conf, 1)
                })
        except:
            pass

    if not candidates:
        return {"found": False, "method": "none", "candidates": []}

    # Pick best or return multiple
    sorted_cands = sorted(candidates, 
                          key=lambda x: (x.get("confidence") or 0, x.get("year") if isinstance(x.get("year"), int) else 0), 
                          reverse=True
                          )
    best = sorted_cands[0]
    
    if best["confidence"] >= 85:
        return {
            "found": True,
            "method": best["method"],
            "doi": best.get("doi"),
            "title": best["title"],
            "year": best.get("year"),
            "url": best.get("url"),
            "confidence": best["confidence"],
            "candidates": []
        }
    else:
        return {
            "found": False,
            "method": "multiple_candidates",
            "candidates": sorted_cands[:3]
        }


# ────────────────────────────────────────────────
#   MAIN PROCESSING FUNCTION
# ────────────────────────────────────────────────

def process_paper(paper: Paper):
    start = time.time()
    try:
        update_progress(paper, 5, "Starting document processing...")

        # 1. Extract text
        text = extract_text_from_file(paper.file.path)
        if not text or "EXTRACTION ERROR" in text.upper():
            update_progress(paper, 100, "Failed to extract readable text")
            paper.status = "failed"
            paper.save()
            return

        update_progress(paper, 20, f"Text extracted ({len(text):,} chars)")

        # 2. Citations
        citations = extract_citations(text)
        Citation.objects.bulk_create([
            Citation(paper=paper, raw_text=c.strip()) for c in citations
        ])
        update_progress(paper, 35, f"Saved {len(citations)} in-text citations")

        # 3. References section
        section_match = re.search(r'(?is)(references|bibliography|works\s+cited).*?(?=\n\s*$|\Z)', text)
        refs_text = section_match.group(0) if section_match else text[-4000:]

        # 4. Split references (basic heuristic)
        raw_refs = re.split(r'(?m)^\s*(?:\d+\.|\[\d+\])\s*', refs_text)
        references = [r.strip() for r in raw_refs if len(r.strip()) > 40]

        total = len(references)
        if total == 0:
            update_progress(paper, 100, "No reference entries detected")
            paper.status = "completed"
            paper.save()
            return

        update_progress(paper, 40, f"Detected {total} reference candidates")

        # 5. Process each reference
        for i, raw_ref in enumerate(references, 1):
            parsed = parse_reference_fields(raw_ref)

            ref = Reference.objects.create(
                paper=paper,
                reference_text=raw_ref[:2000],
                extracted_authors=parsed.get("authors_str", ""),
                extracted_year=parsed.get("year", ""),
                extracted_title=parsed.get("title", ""),
                extracted_doi=parsed.get("doi", ""),
                verified_at=timezone.now(),
            )

            verification = verify_reference(raw_ref)

            VerificationResult.objects.create(
                reference=ref,
                found_online=verification["found"],
                matched_title=verification.get("title"),
                matched_year=str(verification.get("year")) if verification.get("year") else None,
                source_api=verification.get("method", "unknown"),
                confidence_score=verification.get("confidence"),
                candidates_json=verification.get("candidates", []),
            )

            percent = 40 + int((i / total) * 55)
            update_progress(paper, percent, f"Processed reference {i}/{total}")

            time.sleep(0.7)  # polite delay

        # 6. Finish
        duration = round(time.time() - start, 1)
        paper.status = "completed"
        paper.save()
        update_progress(paper, 100, f"Finished in {duration} seconds")

    except Exception as e:
        paper.status = "failed"
        paper.save()
        update_progress(paper, 100, f"Processing crashed: {type(e).__name__}: {str(e)}")