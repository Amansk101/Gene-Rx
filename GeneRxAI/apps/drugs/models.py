"""Drug, target and drug–disease relationship models."""
from __future__ import annotations

from django.db import models


class DrugCategory(models.Model):
    """Anatomical Therapeutic Chemical (ATC) style category."""

    name = models.CharField(max_length=200, unique=True)
    code = models.CharField(max_length=20, blank=True, db_index=True, help_text="ATC code, e.g. N02BE")
    description = models.TextField(blank=True)
    parent = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="children"
    )

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "drug categories"

    def __str__(self) -> str:
        return f"{self.name} ({self.code})" if self.code else self.name


class Drug(models.Model):
    """A therapeutic agent with cross-provider identifiers."""

    class DrugType(models.TextChoices):
        SMALL_MOLECULE = "small_molecule", "Small molecule"
        BIOTECH = "biotech", "Biologic"
        UNKNOWN = "unknown", "Unknown"

    name = models.CharField(max_length=255, db_index=True)
    generic_name = models.CharField(max_length=255, blank=True)
    chembl_id = models.CharField(max_length=32, blank=True, unique=True, null=True, db_index=True)
    drugbank_id = models.CharField(max_length=16, blank=True)
    pubchem_cid = models.CharField(max_length=24, blank=True, db_index=True)
    rxcui = models.CharField(max_length=16, blank=True, db_index=True)
    unii = models.CharField(max_length=24, blank=True)
    smiles = models.TextField(blank=True)
    inchi_key = models.CharField(max_length=64, blank=True, db_index=True)
    molecular_formula = models.CharField(max_length=255, blank=True)
    molecular_weight = models.FloatField(null=True, blank=True)
    drug_type = models.CharField(max_length=20, choices=DrugType.choices, default=DrugType.UNKNOWN)
    max_clinical_phase = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Highest phase reached (0-4), when reported"
    )
    is_approved = models.BooleanField(default=False, db_index=True)
    description = models.TextField(blank=True)
    mechanism_of_action = models.TextField(blank=True)
    half_life = models.CharField(max_length=120, blank=True)
    protein_binding = models.CharField(max_length=120, blank=True)
    categories = models.ManyToManyField(DrugCategory, blank=True, related_name="drugs")

    # provenance
    source = models.CharField(max_length=120, blank=True, help_text="Originating data provider")
    source_url = models.URLField(blank=True)
    source_id = models.CharField(max_length=64, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["name"]),
            models.Index(fields=["is_approved", "name"]),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def target_symbols(self) -> list[str]:
        return [t.gene.symbol for t in self.targets.select_related("gene")]

    @property
    def evidence_summary(self) -> str:
        parts = []
        if self.chembl_id:
            parts.append(f"ChEMBL:{self.chembl_id}")
        if self.pubchem_cid:
            parts.append(f"PubChem CID {self.pubchem_cid}")
        if self.rxcui:
            parts.append(f"RxCUI {self.rxcui}")
        return " · ".join(parts)


class DrugTarget(models.Model):
    """Drug → gene (protein target) relationship."""

    class ActionType(models.TextChoices):
        INHIBITOR = "inhibitor", "Inhibitor"
        AGONIST = "agonist", "Agonist"
        ANTAGONIST = "antagonist", "Antagonist"
        MODULATOR = "modulator", "Modulator"
        SUBSTRATE = "substrate", "Substrate"
        BINDER = "binder", "Binder"
        UNKNOWN = "unknown", "Unknown"

    drug = models.ForeignKey(Drug, on_delete=models.CASCADE, related_name="targets")
    gene = models.ForeignKey("diseases.Gene", on_delete=models.CASCADE, related_name="drug_targets")
    action_type = models.CharField(max_length=20, choices=ActionType.choices, default=ActionType.UNKNOWN)
    affinity_value = models.FloatField(null=True, blank=True)
    affinity_type = models.CharField(max_length=32, blank=True, help_text="e.g. IC50, Kd, Ki")
    affinity_units = models.CharField(max_length=16, blank=True)
    mechanism = models.TextField(blank=True)
    source = models.CharField(max_length=120, blank=True)
    source_url = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["drug__name", "gene__symbol"]
        constraints = [
            models.UniqueConstraint(fields=["drug", "gene", "action_type"], name="uniq_drug_target_action")
        ]

    def __str__(self) -> str:
        return f"{self.drug.name} → {self.gene.symbol} ({self.get_action_type_display()})"


class DrugDiseaseAssociation(models.Model):
    """Known or computed relationship between a drug and a disease."""

    class AssociationType(models.TextChoices):
        APPROVED_INDICATION = "approved_indication", "Approved indication"
        CLINICAL_TRIAL = "clinical_trial", "Clinical trial evidence"
        CURATED_EVIDENCE = "curated_evidence", "Curated association"
        INFERRED_EVIDENCE = "inferred_evidence", "Inferred association"
        MODEL_PREDICTION = "model_prediction", "Model prediction"

    drug = models.ForeignKey(Drug, on_delete=models.CASCADE, related_name="disease_associations")
    disease = models.ForeignKey(
        "diseases.Disease", on_delete=models.CASCADE, related_name="drug_associations"
    )
    association_type = models.CharField(
        max_length=24, choices=AssociationType.choices, default=AssociationType.CURATED_EVIDENCE, db_index=True
    )
    score = models.FloatField(null=True, blank=True, help_text="Provider association score, when reported")
    evidence_count = models.PositiveIntegerField(default=0)
    is_approved_indication = models.BooleanField(default=False, db_index=True)
    details = models.TextField(blank=True)
    pubmed_ids = models.JSONField(default=list, blank=True)
    source = models.CharField(max_length=120, blank=True)
    source_url = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-score", "drug__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["drug", "disease", "association_type", "source"],
                name="uniq_drug_disease_assoc",
            )
        ]
        indexes = [models.Index(fields=["association_type", "is_approved_indication"])]

    def __str__(self) -> str:
        return f"{self.drug.name} — {self.disease.name} ({self.get_association_type_display()})"
