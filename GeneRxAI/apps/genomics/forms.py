"""Forms for uploading genetic profiles."""
from __future__ import annotations

import os

from django import forms
from django.conf import settings

from .models import GeneticProfile

TEXT = {"class": "form-control"}
SELECT = {"class": "form-select"}

#: Only file-upload source types can be parsed by the ingestion service.
UPLOAD_SOURCE_TYPES = [
    GeneticProfile.SourceType.CSV,
    GeneticProfile.SourceType.TSV,
    GeneticProfile.SourceType.VCF,
]


def allowed_extensions() -> set[str]:
    return {ext.lower() for ext in getattr(settings, "ALLOWED_UPLOAD_EXTENSIONS", set())}


class GeneticProfileForm(forms.ModelForm):
    """Validate a de-identified profile upload before the parser runs."""

    consent_confirmed = forms.BooleanField(
        required=False,
        label="I confirm consent / de-identification",
        help_text=(
            "Only tick this if you are authorised to process this material and it has "
            "been de-identified. Leave unticked for synthetic or bundled sample data."
        ),
        widget=forms.CheckboxInput(),
    )

    class Meta:
        model = GeneticProfile
        fields = ["name", "description", "source_type", "upload", "consent_confirmed"]
        widgets = {
            "name": forms.TextInput(
                attrs={**TEXT, "placeholder": "e.g. CYP2D6 / CYP2C19 panel — sample 01"}
            ),
            "description": forms.Textarea(
                attrs={
                    **TEXT,
                    "rows": 3,
                    "placeholder": "Assay, cohort or provenance notes (avoid personal identifiers).",
                }
            ),
            "source_type": forms.Select(attrs=SELECT),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # This form always ingests a file.
        self.fields["upload"].required = True
        extensions = sorted(allowed_extensions())
        self.fields["upload"].widget = forms.ClearableFileInput(
            attrs={
                "class": "form-control",
                "accept": ",".join(extensions),
                "data-dropzone-target": "genomic-upload",
            }
        )
        # Restrict the source type picker to the parseable upload formats.
        self.fields["source_type"].choices = [
            (choice.value, choice.label) for choice in UPLOAD_SOURCE_TYPES
        ]
        if not self.instance.pk:
            self.fields["source_type"].initial = GeneticProfile.SourceType.CSV

    def clean_upload(self):
        upload = self.cleaned_data.get("upload")
        if upload is None:
            return upload
        extension = os.path.splitext(upload.name)[1].lower()
        allowed = allowed_extensions()
        if extension not in allowed:
            pretty = ", ".join(sorted(allowed))
            raise forms.ValidationError(
                f"Unsupported file extension '{extension or '(none)'}'. Allowed: {pretty}."
            )
        max_mb = int(getattr(settings, "MAX_UPLOAD_SIZE_MB", 20))
        if upload.size and upload.size > max_mb * 1024 * 1024:
            raise forms.ValidationError(
                f"File is {upload.size / (1024 * 1024):.1f} MB, which exceeds the "
                f"{max_mb} MB limit."
            )
        return upload
