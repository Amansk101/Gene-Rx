"""Disease, gene and variant models."""
from __future__ import annotations

from django.db import models


class Disease(models.Model):
    """A disease or phenotype, ideally ontology-linked."""

    class Category(models.TextChoices):
        NEOPLASM = "neoplasm", "Neoplasm"
        CARDIOVASCULAR = "cardiovascular", "Cardiovascular"
        NEUROLOGICAL = "neurological", "Neurological"
        METABOLIC = "metabolic", "Metabolic / endocrine"
        INFECTIOUS = "infectious", "Infectious"
        IMMUNE = "immune", "Immune / inflammatory"
        RESPIRATORY = "respiratory", "Respiratory"
        GASTROINTESTINAL = "gastrointestinal", "Gastrointestinal"
        PSYCHIATRIC = "psychiatric", "Psychiatric"
        RARE = "rare", "Rare / genetic"
        OTHER = "other", "Other"

    name = models.CharField(max_length=300, db_index=True)
    ontology_id = models.CharField(
        max_length=40, blank=True, db_index=True, help_text="EFO / MONDO / OMIM identifier"
    )
    ontology_source = models.CharField(max_length=40, blank=True, help_text="EFO | MONDO | OMIM")
    category = models.CharField(max_length=24, choices=Category.choices, default=Category.OTHER, db_index=True)
    description = models.TextField(blank=True)
    prevalence = models.CharField(max_length=200, blank=True)
    therapeutic_areas = models.JSONField(default=list, blank=True)
    source = models.CharField(max_length=120, blank=True)
    source_url = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["category", "name"])]

    def __str__(self) -> str:
        return self.name

    @property
    def gene_symbols(self) -> list[str]:
        return [g.gene.symbol for g in self.gene_associations.select_related("gene")]


class Gene(models.Model):
    """A human gene with pharmacogenomic relevance flagged explicitly."""

    symbol = models.CharField(max_length=40, unique=True, db_index=True)
    name = models.CharField(max_length=255, blank=True)
    hgnc_id = models.CharField(max_length=24, blank=True, db_index=True)
    ensembl_id = models.CharField(max_length=32, blank=True)
    entrez_id = models.CharField(max_length=16, blank=True)
    chromosome = models.CharField(max_length=8, blank=True)
    location = models.CharField(max_length=64, blank=True)
    description = models.TextField(blank=True)
    is_pharmacogene = models.BooleanField(
        default=False, db_index=True, help_text="Gene with established pharmacogenomic guidance"
    )
    pgkb_id = models.CharField(max_length=32, blank=True, help_text="PharmGKB accession, e.g. PA128")
    source = models.CharField(max_length=120, blank=True)
    source_url = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["symbol"]

    def __str__(self) -> str:
        return self.symbol


class GeneticVariant(models.Model):
    """A catalogued genetic variant."""

    class ClinicalSignificance(models.TextChoices):
        PATHOGENIC = "pathogenic", "Pathogenic"
        LIKELY_PATHOGENIC = "likely_pathogenic", "Likely pathogenic"
        UNCERTAIN = "uncertain", "Uncertain significance"
        LIKELY_BENIGN = "likely_benign", "Likely benign"
        BENIGN = "benign", "Benign"
        DRUG_RESPONSE = "drug_response", "Drug response"
        UNKNOWN = "unknown", "Not reported"

    gene = models.ForeignKey(Gene, on_delete=models.CASCADE, related_name="variants")
    rsid = models.CharField(max_length=24, blank=True, db_index=True, help_text="dbSNP rs identifier")
    name = models.CharField(max_length=120, blank=True, help_text="e.g. CYP2D6*4")
    chromosome = models.CharField(max_length=8, blank=True)
    position = models.BigIntegerField(null=True, blank=True)
    reference_allele = models.CharField(max_length=255, blank=True)
    alternate_allele = models.CharField(max_length=255, blank=True)
    hgvs_c = models.CharField(max_length=255, blank=True)
    hgvs_p = models.CharField(max_length=255, blank=True)
    clinical_significance = models.CharField(
        max_length=24, choices=ClinicalSignificance.choices, default=ClinicalSignificance.UNKNOWN
    )
    allele_function = models.CharField(max_length=60, blank=True, help_text="e.g. no function, decreased function")
    activity_value = models.FloatField(null=True, blank=True, help_text="PharmVar activity value when published")
    source = models.CharField(max_length=120, blank=True)
    source_url = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["gene__symbol", "name", "rsid"]
        indexes = [models.Index(fields=["rsid"]), models.Index(fields=["name"])]

    def __str__(self) -> str:
        return self.name or self.rsid or f"{self.gene.symbol} variant"


class DiseaseGeneAssociation(models.Model):
    """Disease → gene association with a provenance score."""

    disease = models.ForeignKey(Disease, on_delete=models.CASCADE, related_name="gene_associations")
    gene = models.ForeignKey(Gene, on_delete=models.CASCADE, related_name="disease_associations")
    score = models.FloatField(null=True, blank=True)
    association_type = models.CharField(max_length=60, blank=True, help_text="e.g. genetic_association, somatic_mutation")
    evidence_count = models.PositiveIntegerField(default=0)
    pubmed_ids = models.JSONField(default=list, blank=True)
    source = models.CharField(max_length=120, blank=True)
    source_url = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-score"]
        constraints = [
            models.UniqueConstraint(fields=["disease", "gene", "source"], name="uniq_disease_gene_source")
        ]

    def __str__(self) -> str:
        return f"{self.disease.name} → {self.gene.symbol}"
