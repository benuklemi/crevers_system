import re
import threading
from rapidfuzz import fuzz
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.template.loader import render_to_string
from django.urls import reverse

from django.utils import timezone
from django.contrib import messages
from .forms import PaperUploadForm
from .models import Paper, Citation, Reference, UserActivity, VerificationResult
from .utils import process_paper, render_to_pdf
from django.contrib.auth import get_user_model


User = get_user_model()


def log_user_activity(user, action, description="", paper=None, request=None):
    """Helper to log user actions"""
    ip = None
    user_agent = ""
    if request:
        ip = request.META.get('REMOTE_ADDR')
        user_agent = request.META.get('HTTP_USER_AGENT', '')

    UserActivity.objects.create(
        user=user,
        action=action,
        description=description,
        paper=paper,
        ip_address=ip,
        user_agent=user_agent[:500]  # truncate if too long
    )


def home(request):
    return render(request, "home.html")


@login_required
def manage(request):
    return render(request, "manage/staff_home.html")


def redirect_after_login(request):
    return redirect(reverse("verifier:dashboard"))


@login_required
def dashboard(request):
    """
    Dashboard view for logged-in users.
    Shows statistics and recent papers.
    """
    # Get only papers uploaded by the current user
    papers = Paper.objects.filter(
        uploaded_by=request.user
    ).order_by('-uploaded_at')   # Limit to 6 recent papers for better performance

    # Calculate statistics
    total_papers = papers.count()
    completed = papers.filter(status="completed").count()
    processing = papers.filter(status="processing").count()
    failed = papers.filter(status="failed").count()

    # Calculate missing for the chart (you can adjust logic as needed)
    missing = 0
    if total_papers > 0:
        # Example: missing = total references across all papers that were not found
        # For now, we'll use a simple placeholder based on completed vs total
        missing = total_papers - completed

    context = {
        "papers": papers,
        "total_papers": total_papers,
        "completed": completed,
        "processing": processing,
        "failed": failed,
        "stats": {
            "verified": completed,
            "missing": missing,
        },
        "user": request.user,   # explicitly pass user for template
    }

    return render(request, "dashboard.html", context)


# ────────────────────────────────────────────────
#   Upload & Processing
# ────────────────────────────────────────────────

@login_required
def upload_paper(request):
    if request.method == "POST":
        # IMPORTANT: pass BOTH POST data and uploaded FILES
        file = request.FILES.get("file")
        title = request.POST.get("title")

        if not title or not file:
            messages.error(request, "Please provide both a title and a file.")
            return render(request, "upload.html", {"form": PaperUploadForm()})

        try:
            # Save the paper object
            paper = Paper.objects.get(file=file, title=title, uploaded_by=request.user)
            
            if paper.status == "failed":
                paper.status = "processing"
                paper.progress = 0
                paper.log = f"Upload started at {timezone.now():%Y-%m-%d %H:%M:%S}\n"
                paper.save()
            else:
                paper.title = title
                paper.file = file
                paper.uploaded_by = request.user
                paper.status = "processing"
                paper.progress = 0
                paper.log = f"Upload started at {timezone.now():%Y-%m-%d %H:%M:%S}\n"
                paper.save()


        except Paper.DoesNotExist:
            # No existing paper, will create new below
            paper = Paper.objects.create(
                title=title,
                file=file,
                uploaded_by=request.user,
                status="processing",
                progress=0,
                log=f"Upload started at {timezone.now():%Y-%m-%d %H:%M:%S}\n"
            )

        log_user_activity(
            user=request.user,
            action='upload',
            description=f"Uploaded paper: {paper.title}",
            paper=paper,
            request=request
        )
                   
        # Start processing (synchronous for development)
        process_paper(paper)
        
        # Uncomment this section in Production to run processing in a separate thread
        
        # threading.Thread(
        #         target=process_paper,
        #         args=(paper,),
        #         daemon=True
        #     ).start()


        # Success feedback
        messages.success(
            request,
            f"Paper '{paper.title}' uploaded successfully. Processing has started."
        )

        if request.htmx:
            return render(request, "partials/upload_response.html", {
                "paper": paper,
                "success": True,
                "message": "Upload successful — processing started"
            })

        return redirect("verifier:results", paper.id)

        # except Exception as e:
        #     messages.error(request, f"Error during save or processing: {str(e)}")
        #     if request.htmx:
        #         return render(request, "partials/upload_response.html", {
        #             "success": False,
        #             "message": f"Server error: {str(e)}"
        #         })

        # else:
        #     # Form validation failed → show errors
        #     messages.error(request, "Please correct the errors below.")
        #     if request.htmx:
        #         return render(request, "partials/upload_response.html", {
        #             "success": False,
        #             "message": "Validation failed — check the form",
        #             "form_errors": form.errors.as_data()  # optional: pass errors
        #         })

    else:
        # GET request → show empty form
        form = PaperUploadForm()

    return render(request, "upload.html", {"form": form})

# ────────────────────────────────────────────────
#   Results & Progress
# ────────────────────────────────────────────────

@login_required
def results(request, id):
    paper = get_object_or_404(Paper, id=id)  # Ensure we only fetch papers owned by the user or staff 

    # Security: only owner or staff can view
    if paper.uploaded_by != request.user and not request.user.is_staff:
        return redirect("verifier:dashboard")

    if paper.status != "completed":
        # HTMX polling support
        if request.headers.get("HX-Request"):
            return render(request, "partials/progress_partial.html", {"paper": paper})
        return render(request, "progress.html", {"paper": paper})

    # Fetch all related data
    verification_results = VerificationResult.objects.filter(
        reference__paper=paper
    ).select_related("reference").order_by("reference__id")

    citations = Citation.objects.filter(paper=paper)

    # Build processed list for template
    processed = []
    verified_count = 0
    missing_count = 0

    for vr in verification_results:
        if vr.found_online:
            verified_count += 1
        else:
            missing_count += 1

        processed.append({
            "reference": vr.reference.reference_text,
            "found": vr.found_online,
            "title": vr.matched_title,
            "year": vr.matched_year,
            "source": vr.source_api,
            "confidence": vr.confidence_score,
            "candidates": vr.candidates_json,
            "doi": vr.reference.extracted_doi,
        })

    context = {
        "paper": paper,
        "results": processed,
        "citations": citations,
        "stats": {
            "total": verification_results.count(),
            "verified": verified_count,
            "missing": missing_count,
        },
    }

    return render(request, "results.html", context)


@login_required
def progress_status(request, id):
    paper = get_object_or_404(Paper, id=id)

    # Optional: restrict to owner
    if paper.uploaded_by != request.user and not request.user.is_staff:
        return JsonResponse({"error": "Not authorized"}, status=403)

    return JsonResponse({
        "progress": paper.progress,
        "status": paper.status,
        "log": paper.log.split("\n")[-12:],  # last 12 lines
    })


@login_required
def download_report(request, id):
    paper = get_object_or_404(Paper, id=id)

    if paper.uploaded_by != request.user and not request.user.is_staff:
        return HttpResponse("Not authorized", status=403)

    results = VerificationResult.objects.filter(
        reference__paper=paper
    ).select_related("reference")

    html_string = render_to_string("report.html", {
        "paper": paper,
        "results": results,
        "now": timezone.now(),
    })

    pdf_bytes = render_to_pdf(html_string)

    if pdf_bytes:
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="verification_report_{paper.id}.pdf"'
        return response

    return HttpResponse("Failed to generate PDF report", status=500)


@login_required
def user_activity_log(request):
    """New view to show user's activity history"""
    activities = UserActivity.objects.filter(
        user=request.user
    ).select_related('paper').order_by('-timestamp')[:50]  # last 50 activities

    context = {
        "activities": activities,
        "title": "My Activity Log"
    }
    return render(request, "activity_log.html", context)


def team(request):
    team_members = [
        {
            'name': 'Dr. Adaora Okoro',
            'title': 'Lead AI Researcher',
            'bio': 'PhD in Artificial Intelligence. Passionate about academic integrity and NLP.',
            'image': 'images/team/adaora.jpg',  # put images in static/images/team/
            'linkedin': '#',
            'email': 'adaora@citeverify.com'
        },
        {
            'name': 'Engr. Chinedu Eze',
            'title': 'Backend & ML Engineer',
            'bio': 'Expert in Python, Django, and deep learning models for text analysis.',
            'image': 'images/team/chinedu.jpg',
            'linkedin': '#',
            'email': 'chinedu@citeverify.com'
        },
        {
            'name': 'Ms. Fatima Bello',
            'title': 'Research & Data Analyst',
            'bio': 'Specializes in data validation and large-scale academic dataset processing.',
            'image': 'images/team/fatima.jpg',
            'linkedin': '#',
            'email': 'fatima@citeverify.com'
        },
        {
            'name': 'Mr. Kingsley Nwosu',
            'title': 'Full-Stack Developer',
            'bio': 'Builds beautiful, responsive interfaces with modern web technologies.',
            'image': 'images/team/kingsley.jpg',
            'linkedin': '#',
            'email': 'kingsley@citeverify.com'
        },
        {
            'name': 'Dr. Ifeoma Adebayo',
            'title': 'Academic Integrity Specialist',
            'bio': 'Former university lecturer focused on citation standards and ethics.',
            'image': 'images/team/ifeoma.jpg',
            'linkedin': '#',
            'email': 'ifeoma@citeverify.com'
        },
    ]
    return render(request, 'verifier/team.html', {'team_members': team_members})


def projects(request):
    projects_list = [
        {
            'title': 'Smart Citation Verifier',
            'category': 'Core Platform',
            'description': 'Our flagship tool that automatically detects missing references and validates citations against global databases.',
            'status': 'Live',
            'progress': 100,
            'image': 'images/projects/citation-verifier.jpg',
            'tags': ['AI', 'NLP', 'Django']
        },
        {
            'title': 'AI-Powered Reference Resolver',
            'category': 'AI Research',
            'description': 'Uses advanced LLMs to intelligently correct and complete incomplete academic references.',
            'status': 'Beta',
            'progress': 85,
            'image': 'images/projects/reference-resolver.jpg',
            'tags': ['LLM', 'Machine Learning']
        },
        {
            'title': 'Academic Plagiarism Shield',
            'category': 'Integrity Tool',
            'description': 'Advanced similarity detection combined with citation pattern analysis.',
            'status': 'In Development',
            'progress': 45,
            'image': 'images/projects/plagiarism-shield.jpg',
            'tags': ['Plagiarism', 'Security']
        },
        {
            'title': 'Global Database Integrator',
            'category': 'Infrastructure',
            'description': 'Seamless integration with Crossref, Semantic Scholar, and OpenAlex.',
            'status': 'Live',
            'progress': 95,
            'image': 'images/projects/database-integrator.jpg',
            'tags': ['API', 'Data']
        },
    ]
    return render(request, 'verifier/projects.html', {'projects': projects_list})
