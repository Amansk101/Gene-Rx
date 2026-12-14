"""Forms for the AI engine UI (repurposing, training, assistant, scoring)."""
from __future__ import annotations

from django import forms

from apps.diseases.models import Disease
from apps.drugs.models import Drug

from .services import TASK_ORDER


class RepurposingForm(forms.Form):
    disease = forms.ModelChoiceField(
        queryset=Disease.objects.order_by("name"),
        label="Disease",
        empty_label="Select a disease…",
        help_text="Only diseases present in the imported catalogue can be scored.",
    )
    top_k = forms.IntegerField(min_value=5, max_value=100, initial=15, label="Candidates to rank")
    approved_only = forms.BooleanField(required=False, initial=False, label="Approved drugs only")
    exclude_documented = forms.BooleanField(
        required=False,
        initial=True,
        label="Hide drugs already documented for this disease",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["disease"].queryset = Disease.objects.order_by("name")


class ScorePairForm(forms.Form):
    drug = forms.ModelChoiceField(queryset=Drug.objects.order_by("name"), label="Drug")
    disease = forms.ModelChoiceField(queryset=Disease.objects.order_by("name"), label="Disease")


class InteractionPairForm(forms.Form):
    drug_a = forms.ModelChoiceField(queryset=Drug.objects.order_by("name"), label="Drug A")
    drug_b = forms.ModelChoiceField(queryset=Drug.objects.order_by("name"), label="Drug B")

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("drug_a") and cleaned.get("drug_a") == cleaned.get("drug_b"):
            raise forms.ValidationError("Choose two different drugs.")
        return cleaned


class ReactionSignalForm(forms.Form):
    drug = forms.ModelChoiceField(queryset=Drug.objects.order_by("name"), label="Drug")
    reaction_category = forms.ChoiceField(
        choices=[],
        label="Reaction category",
        help_text="Categories are the ones present in the imported pharmacovigilance records.",
    )

    def __init__(self, *args, choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reaction_category"].choices = list(choices)


class ResponseContextForm(forms.Form):
    gene_symbol = forms.CharField(max_length=32, label="Gene symbol")
    drug_name = forms.CharField(max_length=200, label="Drug name")
    phenotype = forms.CharField(max_length=120, label="Phenotype", required=False)
    diplotypes = forms.CharField(
        max_length=400,
        required=False,
        label="Diplotypes",
        help_text="Comma-separated diplotypes, e.g. *1/*1, *1/*4",
    )

    def clean_diplotypes(self):
        raw = self.cleaned_data.get("diplotypes") or ""
        return [token.strip() for token in raw.split(",") if token.strip()]


class TrainForm(forms.Form):
    task = forms.ChoiceField(choices=[(task, task.replace("_", " ")) for task in TASK_ORDER], label="Task")
    seed = forms.IntegerField(min_value=0, max_value=100000, initial=42, label="Random seed")
    iterations = forms.IntegerField(
        min_value=1, max_value=80, initial=12, label="Tuning iterations per candidate"
    )
    cv_folds = forms.IntegerField(min_value=2, max_value=10, initial=3, label="Cross-validation folds")


class AssistantForm(forms.Form):
    question = forms.CharField(
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "e.g. What evidence links CYP2D6 poor metabolisers to codeine toxicity?"}),
        label="Research question",
    )
