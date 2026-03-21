import re
from rapidfuzz import fuzz
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.template.loader import render_to_string
from django.urls import reverse

from .forms import PaperUploadForm
from .models import Paper, Citation, Reference, VerificationResult
from .utils import process_paper, render_to_pdf, correct_citation


@login_required
def home(request):
    return render(request, "home.html")


@login_required
def student(request):
    return render(request, "manage/dashboard.html")


@login_required
def manage(request):
    return render(request, "manage/staff_home.html")


def redirect_after_login(request):
    if request.user.is_staff or request.user.is_superuser:
        return redirect(reverse("verifier:manage"))
    return redirect(reverse("verifier:dashboard"))


@login_required
def dashboard(request):
    # Optional: only show user's own papers
    papers = Paper.objects.filter(uploaded_by=request.user)

    context = {
        "total_papers": papers.count(),
        "completed": papers.filter(status="completed").count(),
        "processing": papers.filter(status="processing").count(),
    }
    return render(request, "dashboard/analytics.html", context)


@login_required
def upload_paper(request):
    if request.method == "POST":
        form = PaperUploadForm(request.POST, request.FILES)
        if form.is_valid():
            paper = form.save(commit=False)
            paper.uploaded_by = request.user
            paper.status = "processing"
            paper.progress = 0
            paper.log = ""
            paper.save()

            process_paper(paper)  # synchronous – consider background task in production

            if request.htmx:
                return render(request, "upload_response.html", {"paper": paper})

            return redirect("verifier:results", paper.id)
    else:
        form = PaperUploadForm()

    return render(request, "upload.html", {"form": form})


@login_required
def results(request, id):
    paper = get_object_or_404(Paper, id=id)

    # Security: only allow access to own papers (or staff)
    if paper.uploaded_by != request.user and not request.user.is_staff:
        return redirect("verifier:dashboard")

    if paper.status != "completed":
        if request.headers.get("HX-Request"):
            return render(request, "partials/progress_partial.html", {"paper": paper})
        return render(request, "progress.html", {"paper": paper})

    # Load related objects
    citations = Citation.objects.filter(paper=paper)
    references = Reference.objects.filter(paper=paper)
    verification_results = VerificationResult.objects.filter(
        reference__paper=paper
    ).select_related("reference")

    # Orphan / unused detection
    citation_texts = [c.raw_text for c in citations]
    ref_parsed = list(references.values("extracted_authors", "extracted_year"))

    missing_references = []
    for cit in citation_texts:
        m = re.search(r'([A-Za-z][^,(]+?)\s*\((\d{4})\)', cit)
        if m:
            author, year = m.groups()
            matched = any(
                year == ref["extracted_year"]
                and fuzz.token_sort_ratio(author.lower(), ref["extracted_authors"].lower()) > 75
                for ref in ref_parsed if ref["extracted_year"]
            )
            if not matched:
                missing_references.append(cit)

    unused_references = []
    for ref in references:
        cited = any(
            ref.extracted_year and ref.extracted_year in cit
            and fuzz.token_sort_ratio(ref.extracted_authors.lower(), cit.lower()) > 70
            for cit in citation_texts
        )
        if not cited:
            unused_references.append(ref.reference_text[:120])

    # Build results list
    processed = []
    verified_count = missing_count = 0
    reference_list = [r.reference_text for r in references]

    for vr in verification_results:
        suggestion = None
        if not vr.found_online:
            suggestion = correct_citation(vr.reference.reference_text, reference_list)
            missing_count += 1
        else:
            verified_count += 1

        processed.append({
            "reference": vr.reference.reference_text,
            "found": vr.found_online,
            "title": vr.matched_title,
            "year": vr.matched_year,
            "source": vr.source_api,
            "suggestion": suggestion,
            "doi": vr.reference.extracted_doi,
        })

    context = {
        "paper": paper,
        "results": processed,
        "stats": {
            "total": len(processed),
            "verified": verified_count,
            "missing": missing_count,
        },
        "missing_references": missing_references,
        "unused_references": unused_references,
        "citations": citations,
    }
    return render(request, "results.html", context)


@login_required
def progress_status(request, id):
    paper = get_object_or_404(Paper, id=id)
    # Optional: permission check
    if paper.uploaded_by != request.user and not request.user.is_staff:
        return JsonResponse({"error": "Not authorized"}, status=403)

    return JsonResponse({
        "progress": paper.progress,
        "log": paper.log.split("\n")[-8:],  # last 8 lines
        "status": paper.status
    })


@login_required
def download_report(request, id):
    paper = get_object_or_404(Paper, id=id)
    # Optional: permission check
    if paper.uploaded_by != request.user and not request.user.is_staff:
        return HttpResponse("Not authorized", status=403)

    results = VerificationResult.objects.filter(
        reference__paper=paper
    ).select_related("reference")

    html_string = render_to_string("report.html", {
        "paper": paper,
        "results": results,
    })

    pdf_bytes = render_to_pdf(html_string)
    if pdf_bytes:
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="report_{paper.id}.pdf"'
        return response

    return HttpResponse("PDF generation failed", status=500)