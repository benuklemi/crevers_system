# verifier/forms.py
from django import forms
from django.core.exceptions import ValidationError
from .models import Paper


class PaperUploadForm(forms.ModelForm):
    class Meta:
        model = Paper
        fields = ['title', 'file']

    def clean_file(self):
        file = self.cleaned_data.get('file')
        if not file:
            return file

        # File type validation
        allowed_extensions = ['.pdf', '.docx', '.txt']
        ext = file.name.lower()[-5:]  # last 5 chars to catch .docx
        if not any(ext.endswith(e) for e in allowed_extensions):
            raise ValidationError(
                "Unsupported file format. Only PDF, DOCX, and TXT are allowed."
            )

        # File size limit (e.g. 20 MB)
        max_size = 20 * 1024 * 1024  # 20 MB
        if file.size > max_size:
            raise ValidationError(
                f"File too large. Maximum allowed size is 20 MB."
            )

        return file