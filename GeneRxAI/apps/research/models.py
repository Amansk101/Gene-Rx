"""Research workspace: projects, notes and comparisons."""
from __future__ import annotations

from django.conf import settings
from django.db import models


class ResearchProject(models.Model):
    """A researcher-owned investigation container."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        UNDER_REVIEW = "under_review", "Under clinical review"
        COMPLETED = "completed", "Completed"
        ARCHIVED = "archived", "Archived"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="projects")
    title = models.CharField(max_length=250)
    objective = models.TextField(blank=True, help_text="Research question or hypothesis")
    description = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    is_private = models.BooleanField(
        default=True, help_text="Private projects are only visible to the owner and reviewers"
    )
    drugs = models.ManyToManyField("drugs.Drug", blank=True, related_name="research_projects")
    diseases = models.ManyToManyField("diseases.Disease", blank=True, related_name="research_projects")
    tags = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [models.Index(fields=["owner", "status"])]

    def __str__(self) -> str:
        return self.title

    def can_view(self, user) -> bool:
        if self.owner_id == user.pk:
            return True
        if not self.is_private:
            return user.has_capability("view_public_data")
        return user.has_capability("review_analyses")

    @property
    def analysis_count(self) -> int:
        return self.analyses.count()

    @property
    def report_count(self) -> int:
        return self.reports.count()


class ResearchNote(models.Model):
    """Free-text note attached to a project."""

    project = models.ForeignKey(ResearchProject, on_delete=models.CASCADE, related_name="notes")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notes")
    title = models.CharField(max_length=200, blank=True)
    body = models.TextField()
    is_pinned = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_pinned", "-created_at"]

    def __str__(self) -> str:
        return self.title or f"Note #{self.pk}"


class CandidateComparison(models.Model):
    """A saved side-by-side comparison of drug candidates for a disease."""

    project = models.ForeignKey(
        ResearchProject, on_delete=models.CASCADE, related_name="comparisons", null=True, blank=True
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="comparisons")
    disease = models.ForeignKey(
        "diseases.Disease", on_delete=models.SET_NULL, null=True, blank=True, related_name="comparisons"
    )
    title = models.CharField(max_length=250, blank=True)
    drug_ids = models.JSONField(default=list, blank=True)
    table = models.JSONField(default=list, blank=True, help_text="Materialised comparison rows")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.title or f"Comparison #{self.pk}"
