"""Adverse drug reaction records and pharmacovigilance signals."""
from __future__ import annotations

from django.db import models


class AdverseDrugReaction(models.Model):
    """Reported adverse event frequency for a drug / reaction pair.

    Counts are *reports*, not incidence.  Disproportionality statistics
    (PRR / ROR) describe reporting patterns and must never be interpreted as
    proof that a drug caused an event.
    """

    class ReactionCategory(models.TextChoices):
        CARDIAC = "cardiac", "Cardiac disorders"
        GASTROINTESTINAL = "gastrointestinal", "Gastrointestinal disorders"
        HEPATIC = "hepatic", "Hepatobiliary disorders"
        RENAL = "renal", "Renal and urinary disorders"
        NEUROLOGICAL = "neurological", "Nervous system disorders"
        PSYCHIATRIC = "psychiatric", "Psychiatric disorders"
        IMMUNE = "immune", "Immune system disorders"
        DERMATOLOGIC = "dermatologic", "Skin and subcutaneous tissue"
        MUSCULOSKELETAL = "musculoskeletal", "Musculoskeletal disorders"
        RESPIRATORY = "respiratory", "Respiratory and thoracic"
        HAEMATOLOGIC = "haematologic", "Blood and lymphatic system"
        METABOLIC = "metabolic", "Metabolism and nutrition"
        GENERAL = "general", "General disorders"
        OTHER = "other", "Other"

    class SourceType(models.TextChoices):
        REPORTED = "reported", "Reported adverse event (FAERS)"
        LABEL = "label", "Established label safety information"
        PREDICTED = "predicted", "Model-predicted association"

    drug = models.ForeignKey("drugs.Drug", on_delete=models.CASCADE, related_name="adverse_reactions")
    reaction_term = models.CharField(max_length=200, db_index=True, help_text="MedDRA preferred term / event term")
    reaction_category = models.CharField(
        max_length=24, choices=ReactionCategory.choices, default=ReactionCategory.OTHER, db_index=True
    )
    source_type = models.CharField(
        max_length=16, choices=SourceType.choices, default=SourceType.REPORTED, db_index=True
    )
    report_count = models.PositiveIntegerField(default=0, help_text="Number of reports mentioning the reaction")
    serious_count = models.PositiveIntegerField(default=0)
    total_reports_for_drug = models.PositiveIntegerField(default=0)
    prr = models.FloatField(null=True, blank=True, help_text="Proportional reporting ratio")
    ror = models.FloatField(null=True, blank=True, help_text="Reporting odds ratio")
    chi_square = models.FloatField(null=True, blank=True)
    is_signal = models.BooleanField(
        default=False, db_index=True, help_text="Meets the source's disproportionality signal criteria"
    )
    prediction_score = models.FloatField(null=True, blank=True, help_text="Model score when source_type is predicted")
    source = models.CharField(max_length=160, blank=True)
    source_url = models.URLField(blank=True)
    retrieved_at = models.DateTimeField(blank=True, null=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-report_count", "reaction_term"]
        constraints = [
            models.UniqueConstraint(
                fields=["drug", "reaction_term", "source_type", "source"], name="uniq_drug_reaction_source"
            )
        ]
        indexes = [models.Index(fields=["drug", "is_signal"])]

    def __str__(self) -> str:
        return f"{self.drug.name} — {self.reaction_term}"

    @property
    def reporting_frequency(self) -> float | None:
        if not self.total_reports_for_drug:
            return None
        return round(100.0 * self.report_count / self.total_reports_for_drug, 3)
