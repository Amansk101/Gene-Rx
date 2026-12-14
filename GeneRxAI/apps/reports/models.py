"""Generated PDF report records."""
from __future__ import annotations

from django.conf import settings
from django.db import models


def report_upload_path(instance, filename: str) -> str:
    return f"reports/user_{instance.user_id}/{filename}"


class GeneratedReport(models.Model):
    """A PDF report generated from a *saved* analysis result."""

    class ReportType(models.TextChoices):
        DRUG_REPURPOSING = "drug_repurposing", "Drug repurposing report"
        PHARMACOGENOMICS = "pharmacogenomics", "Pharmacogenomics analysis report"
        INTERACTION = "interaction", "Drug interaction report"
        ADVERSE_REACTION = "adverse_reaction", "Adverse drug reaction report"
        DRUG_COMPARISON = "drug_comparison", "Drug comparison report"
        MODEL_EVALUATION = "model_evaluation", "AI model evaluation report"
        RESEARCH_PROJECT = "research_project", "Research project report"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reports")
    project = models.ForeignKey(
        "research.ResearchProject", on_delete=models.SET_NULL, null=True, blank=True, related_name="reports"
    )
    analysis = models.ForeignKey(
        "ai_engine.AnalysisResult", on_delete=models.SET_NULL, null=True, blank=True, related_name="reports"
    )
    model_version = models.ForeignKey(
        "ai_engine.MLModelVersion", on_delete=models.SET_NULL, null=True, blank=True, related_name="reports"
    )
    report_type = models.CharField(max_length=24, choices=ReportType.choices, db_index=True)
    title = models.CharField(max_length=250)
    file = models.FileField(upload_to=report_upload_path, blank=True, null=True)
    status = models.CharField(max_length=16, default="pending", db_index=True)
    error_message = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.title
