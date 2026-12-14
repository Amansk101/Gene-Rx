"""Forms for the research workspace."""
from __future__ import annotations

from django import forms

from apps.diseases.models import Disease
from apps.drugs.models import Drug

from .models import ResearchProject

TEXT = {"class": "form-control"}
SELECT = {"class": "form-select"}


class ResearchProjectForm(forms.ModelForm):
    """Create/update a research project with linked drugs and diseases."""

    tags = forms.CharField(
        required=False,
        label="Tags",
        help_text="Comma-separated keywords, e.g. oncology, repurposing, EGFR",
        widget=forms.TextInput(attrs={**TEXT, "placeholder": "oncology, repurposing, EGFR"}),
    )
    drugs = forms.ModelMultipleChoiceField(
        queryset=Drug.objects.all(),
        required=False,
        label="Drugs",
        help_text="Hold Ctrl (Cmd on macOS) to select more than one drug.",
        widget=forms.SelectMultiple(attrs={**SELECT, "size": 8}),
    )
    diseases = forms.ModelMultipleChoiceField(
        queryset=Disease.objects.all(),
        required=False,
        label="Diseases",
        help_text="Hold Ctrl (Cmd on macOS) to select more than one disease.",
        widget=forms.SelectMultiple(attrs={**SELECT, "size": 8}),
    )

    class Meta:
        model = ResearchProject
        fields = [
            "title",
            "objective",
            "description",
            "status",
            "is_private",
            "tags",
            "drugs",
            "diseases",
        ]
        widgets = {
            "title": forms.TextInput(
                attrs={**TEXT, "placeholder": "e.g. Metformin repurposing in glioblastoma"}
            ),
            "objective": forms.Textarea(
                attrs={**TEXT, "rows": 3, "placeholder": "Research question or hypothesis"}
            ),
            "description": forms.Textarea(
                attrs={**TEXT, "rows": 5, "placeholder": "Context, methodology and planned analyses."}
            ),
            "status": forms.Select(attrs=SELECT),
            "is_private": forms.CheckboxInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Populate the drug/disease pickers from the database.
        self.fields["drugs"].queryset = Drug.objects.order_by("name")
        self.fields["diseases"].queryset = Disease.objects.order_by("name")
        if self.instance and self.instance.pk:
            existing = self.instance.tags or []
            if isinstance(existing, list):
                self.initial["tags"] = ", ".join(str(tag) for tag in existing)

    def clean_tags(self) -> list[str]:
        """Accept a comma-separated string and store a clean list of strings."""
        raw = self.cleaned_data.get("tags") or ""
        if isinstance(raw, list):
            parts = [str(part) for part in raw]
        else:
            parts = raw.split(",")
        return [part.strip() for part in parts if part.strip()]
