"""Pharmacogenomic guidance (CPIC/PharmGKB style) and analysis records."""
from __future__ import annotations

from django.db import models


class PharmacogeneGuideline(models.Model):
    """An evidence-based gene–drug recommendation.

    Rows in this table are curated from published pharmacogenomic guidance
    (CPIC / PharmGKB).  Each row records its source and evidence level so the
    platform never presents a recommendation without provenance.
    """

    class EvidenceLevel(models.TextChoices):
        A = "A", "CPIC level A — strong, actionable"
        B = "B", "CPIC level B — actionable"
        C = "C", "CPIC level C — may be actionable"
        D = "D", "CPIC level D — not actionable"
        UNKNOWN = "unknown", "Level not stated by the source"

    gene = models.ForeignKey("diseases.Gene", on_delete=models.CASCADE, related_name="pgx_guidelines")
    drug = models.ForeignKey(
        "drugs.Drug", on_delete=models.SET_NULL, null=True, blank=True, related_name="pgx_guidelines"
    )
    drug_name = models.CharField(max_length=200, db_index=True, help_text="Drug/class name as stated by the guideline")
    drug_class = models.CharField(max_length=160, blank=True)
    phenotype = models.CharField(
        max_length=160, blank=True, help_text="e.g. Poor metabolizer, Intermediate metabolizer, Normal metabolizer"
    )
    diplotype_examples = models.JSONField(
        default=list, blank=True, help_text="Diplotypes the phenotype applies to, e.g. ['*4/*4']"
    )
    recommendation = models.TextField(help_text="Recommendation text as published by the source")
    implication = models.TextField(blank=True, help_text="Pharmacological consequence of the phenotype")
    evidence_level = models.CharField(max_length=8, choices=EvidenceLevel.choices, default=EvidenceLevel.UNKNOWN)
    source = models.CharField(max_length=120, help_text="e.g. CPIC, PharmGKB, DPWG")
    source_guideline_id = models.CharField(max_length=80, blank=True)
    source_url = models.URLField(blank=True)
    citation = models.TextField(blank=True)
    last_reviewed = models.DateField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["gene__symbol", "drug_name", "phenotype"]
        indexes = [models.Index(fields=["gene", "drug_name"])]

    def __str__(self) -> str:
        return f"{self.gene.symbol} / {self.drug_name} / {self.phenotype or 'any phenotype'}"


class DiplotypeInterpretation(models.Model):
    """Gene-level diplotype → phenotype mapping published by a source."""

    gene = models.ForeignKey("diseases.Gene", on_delete=models.CASCADE, related_name="diplotype_interpretations")
    diplotype = models.CharField(max_length=120, help_text="e.g. *1/*1 or *4/*4")
    phenotype = models.CharField(max_length=160)
    activity_score = models.FloatField(null=True, blank=True, help_text="Summed allele activity value, when published")
    source = models.CharField(max_length=120, blank=True)
    source_url = models.URLField(blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["gene__symbol", "diplotype"]
        constraints = [
            models.UniqueConstraint(fields=["gene", "diplotype", "source"], name="uniq_diplotype_source")
        ]

    def __str__(self) -> str:
        return f"{self.gene.symbol} {self.diplotype} → {self.phenotype}"


class PharmacogenomicAnalysis(models.Model):
    """Result of analysing one genetic profile against one drug."""

    profile = models.ForeignKey(
        "genomics.GeneticProfile", on_delete=models.CASCADE, related_name="pgx_analyses"
    )
    user = models.ForeignKey(
        "accounts.User", on_delete=models.CASCADE, related_name="pgx_analyses"
    )
    drug = models.ForeignKey(
        "drugs.Drug", on_delete=models.SET_NULL, null=True, blank=True, related_name="pgx_analyses"
    )
    drug_name_input = models.CharField(max_length=200, blank=True)
    summary = models.TextField(blank=True)
    genes_analysed = models.JSONField(default=list, blank=True)
    findings = models.JSONField(default=list, blank=True, help_text="Per-gene structured findings")
    evidence = models.JSONField(default=list, blank=True)
    warnings = models.JSONField(default=list, blank=True, help_text="Data-quality and coverage caveats")
    coverage_note = models.CharField(max_length=255, blank=True)
    method_note = models.CharField(max_length=255, blank=True)
    model_version = models.ForeignKey(
        "ai_engine.MLModelVersion", on_delete=models.SET_NULL, null=True, blank=True, related_name="pgx_analyses"
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"PGx analysis {self.pk} — {self.drug_name_input or (self.drug.name if self.drug else 'unknown drug')}"
