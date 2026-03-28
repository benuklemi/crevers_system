from django.db import models
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

User = get_user_model()


class Paper(models.Model):
    title = models.CharField(max_length=500, verbose_name=_("Title"))
    file = models.FileField(upload_to="papers/%Y/%m/%d/", verbose_name=_("File"))
    uploaded_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Uploaded at"))
    uploaded_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_papers",
        verbose_name=_("Uploaded by"),
    )
    status = models.CharField(
        max_length=20,
        default="processing",
        choices=[
            ("processing", _("Processing")),
            ("completed", _("Completed")),
            ("failed", _("Failed")),
        ],
        verbose_name=_("Status"),
    )
    progress = models.IntegerField(default=0, verbose_name=_("Progress (%)"))
    log = models.TextField(blank=True, default="", verbose_name=_("Processing Log"))

    class Meta:
        ordering = ["-uploaded_at"]
        verbose_name = _("Paper")
        verbose_name_plural = _("Papers")
        permissions = [("can_view_all_papers", "Can view all papers")]

    def __str__(self):
        return f"{self.title} ({self.uploaded_at:%Y-%m-%d})"


class Reference(models.Model):
    STATUS_PENDING = "pending"
    STATUS_AVAILABLE = "available"
    STATUS_NOT_FOUND = "not_found"
    STATUS_ERROR = "error"
    STATUS_PARTIAL = "partial_match"

    STATUS_CHOICES = [
        (STATUS_PENDING, _("Pending")),
        (STATUS_AVAILABLE, _("Available Online")),
        (STATUS_NOT_FOUND, _("Not Found")),
        (STATUS_ERROR, _("Verification Error")),
        (STATUS_PARTIAL, _("Partial Match")),
    ]

    paper = models.ForeignKey(
        Paper, on_delete=models.CASCADE, related_name="references", verbose_name=_("Paper")
    )
    reference_text = models.TextField(verbose_name=_("Reference Text"))

    # Parsed / extracted fields
    extracted_authors = models.TextField(
        blank=True, null=True, verbose_name=_("Extracted Authors")
    )
    extracted_year = models.CharField(
        max_length=4, blank=True, null=True, verbose_name=_("Year")
    )
    extracted_title = models.CharField(
        max_length=500, blank=True, null=True, verbose_name=_("Title")
    )
    extracted_doi = models.CharField(
        max_length=200, blank=True, null=True, verbose_name=_("DOI")
    )
    extracted_source = models.CharField(
        max_length=500, blank=True, null=True, verbose_name=_("Source / Journal / Publisher")
    )

    # Verification outcome
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        verbose_name=_("Verification Status"),
    )
    resolved_url = models.URLField(
        blank=True, null=True, verbose_name=_("Resolved URL")
    )
    message = models.TextField(blank=True, verbose_name=_("Message / Details"))

    # Metadata
    source = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_("Extraction Method"),
        help_text=_("e.g. pdfplumber, GROBID, manual"),
    )
    verified_at = models.DateTimeField(
        auto_now_add=True, verbose_name=_("Verified At")
    )

    class Meta:
        ordering = ["-verified_at"]
        indexes = [
            models.Index(fields=["paper", "status"]),
            models.Index(fields=["extracted_doi"]),
        ]
        verbose_name = _("Reference")
        verbose_name_plural = _("References")

    def __str__(self):
        prefix = dict(self.STATUS_CHOICES).get(self.status, self.status).upper()
        text = self.reference_text[:70]
        return f"[{prefix}] {text}{'...' if len(self.reference_text) > 70 else ''}"

    def mark_as_available(self, url: str, message: str = ""):
        self.status = self.STATUS_AVAILABLE
        self.resolved_url = url
        self.message = message.strip()
        self.save(update_fields=["status", "resolved_url", "message"])

    def mark_as_failed(self, message: str):
        self.status = (
            self.STATUS_NOT_FOUND
            if "not found" in message.lower()
            else self.STATUS_ERROR
        )
        self.message = message.strip()
        self.save(update_fields=["status", "message"])


class Citation(models.Model):
    paper = models.ForeignKey(
        Paper,
        on_delete=models.CASCADE,
        related_name="citations",
        verbose_name=_("Paper"),
    )
    reference = models.ForeignKey(
        Reference,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="used_in_citations",
        verbose_name=_("Linked Reference"),
    )
    raw_text = models.TextField(verbose_name=_("In-text Citation"))
    location = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_("Location (page/section)"),
    )

    class Meta:
        verbose_name = _("In-text Citation")
        verbose_name_plural = _("In-text Citations")

    def __str__(self):
        return f"Citation in {self.paper}: {self.raw_text[:60]}"


class VerificationResult(models.Model):
    reference = models.ForeignKey(
        Reference, on_delete=models.CASCADE, verbose_name=_("Reference")
    )
    found_online = models.BooleanField(default=False, verbose_name=_("Found Online"))
    matched_title = models.CharField(
        max_length=500, blank=True, null=True, verbose_name=_("Matched Title")
    )
    matched_year = models.CharField(
        max_length=4, blank=True, null=True, verbose_name=_("Matched Year")
    )
    source_api = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name=_("Source API / Database"),
    )
    
    # These two fields were added later – make sure they exist
    confidence_score = models.FloatField(null=True, blank=True)          # 0.0–100.0
    candidates_json = models.JSONField(default=dict, blank=True)        # list of alternative matches

    # optional extra fields you might have
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        verbose_name = _("Verification Result")
        verbose_name_plural = _("Verification Results")

    def __str__(self):
        return f"Result for {self.reference} – {'Found' if self.found_online else 'Not found'}"
    
# verifier/models.py

class UserActivity(models.Model):
    """Track user actions across the system"""
    ACTION_CHOICES = [
        ('upload', 'Paper Upload'),
        ('verify', 'Reference Verification'),
        ('download', 'Report Download'),
        ('view', 'Viewed Results'),
        ('login', 'Login'),
        ('other', 'Other Action'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='activities')
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    description = models.TextField(blank=True)
    paper = models.ForeignKey('Paper', on_delete=models.SET_NULL, null=True, blank=True, related_name='activities')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-timestamp']
        verbose_name_plural = "User Activities"

    def __str__(self):
        return f"{self.user.username} - {self.get_action_display()} at {self.timestamp}"