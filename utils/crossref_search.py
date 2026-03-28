# verifier/utils/crossref_search.py
"""
Crossref REST API search utilities
https://api.crossref.org/works

Polite usage requirements:
- Add mailto=your@email in every request
- Set meaningful User-Agent
- Do not exceed ~50 requests / second (but usually much slower is fine)
"""

import requests
from typing import List, Dict, Optional, Any
from django.conf import settings


# ────────────────────────────────────────────────
#   Configuration – recommended to put in settings.py
# ────────────────────────────────────────────────

CROSSREF_API_BASE = "https://api.crossref.org/works"
CROSSREF_USER_AGENT = "CitationVerifier/1.0 (Django app for academic reference checking)"
CROSSREF_MAILTO = getattr(settings, "CROSSREF_MAILTO", "your.email@example.com")  # ← CHANGE THIS!


def search_crossref(
    query: str,
    rows: int = 20,
    offset: int = 0,
    year_from: Optional[int] = None,
    year_to: Optional[int] = None,
    type_filter: Optional[str] = "journal-article",     # journal-article, book-chapter, etc.
    has_doi: bool = True,
    select_fields: Optional[List[str]] = None,
    order: str = "desc",
    sort: str = "score",
) -> Dict[str, Any]:
    """
    Search Crossref works using bibliographic query.

    Args:
        query:          Free-text bibliographic search (title + authors + year + journal ...)
                        Example: "machine learning fairness 2023"
        rows:           Number of results per page (max ~1000, default 20)
        offset:         Pagination offset (use cursor for >10,000 results)
        year_from:      Filter publication year >=
        year_to:        Filter publication year <=
        type_filter:    Filter by type (journal-article, book, posted-content, ...)
        has_doi:        Only return items with DOI
        select_fields:  List of fields to return (saves bandwidth)
                        Example: ["DOI", "title", "author", "published", "container-title"]
        order/sort:     Sorting (score, published, relevance, ...)

    Returns:
        Dict with:
        - success: bool
        - total_results: int
        - items: list of work metadata
        - message: str (error or info)
        - next_cursor: str (for large result sets)
    """
    headers = {
        "User-Agent": CROSSREF_USER_AGENT,
        "mailto": CROSSREF_MAILTO,
    }

    params: Dict[str, Any] = {
        "query.bibliographic": query.strip(),
        "rows": min(max(rows, 1), 1000),
        "offset": offset,
        "order": order,
        "sort": sort,
    }

    if select_fields:
        params["select"] = ",".join(select_fields)

    # Filters
    filters = []
    if has_doi:
        filters.append("has-doi:true")
    if type_filter:
        filters.append(f"type:{type_filter}")
    if year_from:
        filters.append(f"from-pub-date:{year_from}")
    if year_to:
        filters.append(f"until-pub-date:{year_to}")

    if filters:
        params["filter"] = ",".join(filters)

    try:
        resp = requests.get(CROSSREF_API_BASE, params=params, headers=headers, timeout=12)

        if resp.status_code != 200:
            return {
                "success": False,
                "message": f"HTTP {resp.status_code}: {resp.text[:200]}",
                "items": [],
                "total_results": 0,
            }

        data = resp.json()
        message = data.get("message", {})

        return {
            "success": True,
            "total_results": message.get("total-results", 0),
            "items": message.get("items", []),
            "next_cursor": message.get("next-cursor"),
            "message": "Success",
        }

    except requests.RequestException as e:
        return {
            "success": False,
            "message": f"Request failed: {type(e).__name__} - {str(e)}",
            "items": [],
            "total_results": 0,
        }
    except ValueError:
        return {
            "success": False,
            "message": "Invalid JSON response from Crossref",
            "items": [],
            "total_results": 0,
        }


def get_minimal_article_info(item: Dict) -> Dict:
    """Extract most useful fields for display / storage"""
    if not item:
        return {}

    authors = item.get("author", [])
    author_names = [
        f"{a.get('family', '')}, {a.get('given', '')[:1]}."
        for a in authors if a.get("family")
    ]

    return {
        "doi": item.get("DOI"),
        "title": item.get("title", [""])[0] if item.get("title") else "",
        "authors": ", ".join(author_names) if author_names else "",
        "year": item.get("published", {}).get("date-parts", [[None]])[0][0],
        "journal": item.get("container-title", [""])[0] if item.get("container-title") else "",
        "publisher": item.get("publisher"),
        "cited_by_count": item.get("is-referenced-by-count", 0),
        "url": item.get("URL") or f"https://doi.org/{item.get('DOI')}" if item.get("DOI") else None,
    }


# ────────────────────────────────────────────────
#   Convenience wrappers
# ────────────────────────────────────────────────

def search_articles_by_title_author(
    title: str,
    author_last_name: Optional[str] = None,
    year: Optional[int] = None,
    rows: int = 10,
) -> List[Dict]:
    """High-level search: title + author + year"""
    query_parts = [title.strip()]
    if author_last_name:
        query_parts.append(author_last_name.strip())
    if year:
        query_parts.append(str(year))

    query = " ".join(query_parts)

    result = search_crossref(
        query=query,
        rows=rows,
        year_from=year - 1 if year else None,
        year_to=year + 1 if year else None,
        type_filter="journal-article",
        select_fields=["DOI", "title", "author", "published", "container-title", "publisher"],
    )

    if not result["success"]:
        return []

    return [get_minimal_article_info(item) for item in result["items"]]


# # Example usage (you can remove or move to tests)
# if __name__ == "__main__":
    # Test run
    res = search_articles_by_title_author(
        title="Attention is All you Need",
        author_last_name="Vaswani",
        year=2017,
        rows=5,
    )
    for r in res:
        print(f"• {r['title']}")
        print(f"  {r['authors']} ({r['year']})")
        print(f"  DOI: {r['doi']}")
        print()