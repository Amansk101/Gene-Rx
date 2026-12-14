"""Dataset registry: sources, versions, validation and import history."""
from __future__ import annotations

import os

from django.conf import settings
from django.db import models


def dataset_upload_path(instance, filename: str) -> str:
    ext = os.path.splitext(filename)[1].lower()
    return f"datasets/{instance.dataset.slug or 'dataset'}/{instance.version}{ext}"


class Dataset(models.Model):
    """A named biomedical data source registered with the platform."""

    class Kind(models.TextChoices):
        DRUG = "drug", "Drug information"
        DISEASE = "disease", "Disease / phenotype"
        GENE = "gene", "Gene"
        DRUG_DISEASE = "drug_disease", "Drug–disease relationship"
        DISEASE_GENE = "disease_gene", "Disease–gene association"
        DRUG_TARGET = "drug_target", "Drug–target relationship"
        INTERACTION = "interaction", "Drug–drug interaction"
        ADVERSE_EVENT = "adverse_event", "Adverse event report"
        PHARMACOGENOMICS = "pharmacogenomics", "Pharmacogenomic guidance"
        LITERATURE = "literature", "Biomedical literature"

    name = models.CharField(max_length=200, unique=True)
    slug = models.SlugField(max_length=200, unique=True)
    kind = models.CharField(max_length=24, choices=Kind.choices, db_index=True)
    provider = models.CharField(max_length=140, help_text="e.g. OpenFDA, Open Targets Platform, CPIC")
    description = models.TextField(blank=True)
    source_url = models.URLField(blank=True)
    license_name = models.CharField(max_length=200, blank=True)
    license_url = models.URLField(blank=True)
    requires_credentials = models.BooleanField(default=False)
    credential_env_var = models.CharField(max_length=64, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    @property
    def latest_version(self):
        return self.versions.order_by("-version").first()

    @property
    def record_count(self) -> int:
        version = self.latest_version
        return version.record_count if version else 0


class DatasetVersion(models.Model):
    """A concrete imported snapshot of a dataset."""

    class Status(models.TextChoices):
        REGISTERED = "registered", "Registered"
        IMPORTING = "importing", "Importing"
        READY = "ready", "Ready"
        PARTIAL = "partial", "Imported with errors"
        FAILED = "failed", "Failed"
        UNAVAILABLE = "unavailable", "Source unavailable"

    dataset = models.ForeignKey(Dataset, on_delete=models.CASCADE, related_name="versions")
    version = models.CharField(max_length=40, default="1.0")
    upload = models.FileField(upload_to=dataset_upload_path, blank=True, null=True)
    remote_url = models.URLField(blank=True, help_text="URL the snapshot was retrieved from")
    checksum_sha256 = models.CharField(max_length=64, blank=True)
    record_count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.REGISTERED, db_index=True)
    retrieved_at = models.DateTimeField(blank=True, null=True)
    notes = models.TextField(blank=True)
    schema_report = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["dataset__name", "-version"]
        constraints = [
            models.UniqueConstraint(fields=["dataset", "version"], name="uniq_dataset_version")
        ]

    def __str__(self) -> str:
        return f"{self.dataset.name} v{self.version}"

    @property
    def is_ready(self) -> bool:
        return self.status in (self.Status.READY, self.Status.PARTIAL)


class DatasetImportLog(models.Model):
    """Per-import diagnostics so failures are explainable, not hidden."""

    dataset_version = models.ForeignKey(DatasetVersion, on_delete=models.CASCADE, related_name="import_logs")
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="dataset_imports"
    )
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(blank=True, null=True)
    status = models.CharField(max_length=16, default="running")
    rows_total = models.PositiveIntegerField(default=0)
    rows_imported = models.PositiveIntegerField(default=0)
    rows_skipped = models.PositiveIntegerField(default=0)
    rows_failed = models.PositiveIntegerField(default=0)
    duplicates_detected = models.PositiveIntegerField(default=0)
    missing_value_report = models.JSONField(default=dict, blank=True)
    errors = models.JSONField(default=list, blank=True)
    message = models.TextField(blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self) -> str:
        return f"import {self.dataset_version} [{self.status}]"

    @property
    def duration_seconds(self) -> float | None:
        if self.finished_at and self.started_at:
            return round((self.finished_at - self.started_at).total_seconds(), 2)
        return None
