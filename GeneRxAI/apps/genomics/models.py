"""Genetic profiles uploaded by researchers and their variants."""
from __future__ import annotations

import os

from django.conf import settings
from django.db import models


def profile_upload_path(instance, filename: str) -> str:
    ext = os.path.splitext(filename)[1].lower()
    return f"genomic_profiles/user_{instance.owner_id}/profile_{instance.pk or 'new'}{ext}"


class GeneticProfile(models.Model):
    """A de-identified genetic profile (sensitive: access controlled + audited)."""

    class SourceType(models.TextChoices):
        CSV = "csv", "CSV upload"
        TSV = "tsv", "TSV upload"
        VCF = "vcf", "VCF upload"
        MANUAL = "manual", "Manual entry"
        SAMPLE = "sample", "Bundled synthetic sample"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending parse"
        PARSING = "parsing", "Parsing"
        READY = "ready", "Ready"
        PARTIAL = "partial", "Parsed with warnings"
        FAILED = "failed", "Failed"
        UNSUPPORTED = "unsupported", "Unsupported content"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="genetic_profiles"
    )
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    source_type = models.CharField(max_length=16, choices=SourceType.choices, default=SourceType.CSV)
    upload = models.FileField(upload_to=profile_upload_path, blank=True, null=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    is_synthetic = models.BooleanField(default=True, help_text="True unless the researcher confirms consent")
    consent_confirmed = models.BooleanField(
        default=False, help_text="Researcher confirms consent / de-identification for real data"
    )
    total_variants = models.PositiveIntegerField(default=0)
    recognised_variants = models.PositiveIntegerField(default=0)
    unknown_variants = models.PositiveIntegerField(default=0)
    parse_log = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["owner", "status"])]

    def __str__(self) -> str:
        return f"{self.name} ({self.get_source_type_display()})"

    @property
    def coverage(self) -> float:
        if not self.total_variants:
            return 0.0
        return round(100.0 * self.recognised_variants / self.total_variants, 1)


class GeneticProfileVariant(models.Model):
    """One observed variant call inside a profile."""

    class CallQuality(models.TextChoices):
        HIGH = "high", "High confidence"
        MODERATE = "moderate", "Moderate confidence"
        LOW = "low", "Low confidence / low quality"
        MISSING = "missing", "Missing genotype"

    profile = models.ForeignKey(GeneticProfile, on_delete=models.CASCADE, related_name="variant_calls")
    variant = models.ForeignKey(
        "diseases.GeneticVariant",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="profile_calls",
        help_text="Matched catalogue variant, when recognised",
    )
    gene_symbol = models.CharField(max_length=40, blank=True, db_index=True)
    rsid = models.CharField(max_length=24, blank=True, db_index=True)
    allele_name = models.CharField(max_length=120, blank=True, help_text="e.g. CYP2D6*4, *1")
    chromosome = models.CharField(max_length=8, blank=True)
    position = models.BigIntegerField(null=True, blank=True)
    genotype = models.CharField(max_length=64, blank=True, help_text="e.g. A/G, *1/*4, 0/1")
    quality = models.CharField(max_length=16, choices=CallQuality.choices, default=CallQuality.HIGH)
    raw_line = models.TextField(blank=True)
    is_recognised = models.BooleanField(default=False, db_index=True)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["gene_symbol", "rsid"]
        indexes = [models.Index(fields=["profile", "gene_symbol"])]

    def __str__(self) -> str:
        return f"{self.gene_symbol or '?'} {self.rsid or self.allele_name or ''}".strip()


class GenomicImportLog(models.Model):
    """Audit trail for profile ingestion."""

    profile = models.ForeignKey(GeneticProfile, on_delete=models.CASCADE, related_name="import_logs")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(blank=True, null=True)
    lines_read = models.PositiveIntegerField(default=0)
    lines_imported = models.PositiveIntegerField(default=0)
    lines_skipped = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=16, default="running")
    message = models.TextField(blank=True)

    class Meta:
        ordering = ["-started_at"]
