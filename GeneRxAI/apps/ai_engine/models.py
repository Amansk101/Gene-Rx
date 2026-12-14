"""AI/ML registry: models, versions, training jobs, predictions and analyses."""
from __future__ import annotations

from django.conf import settings
from django.db import models


class MLModel(models.Model):
    """A logical model (a task) that may have many trained versions."""

    class TaskType(models.TextChoices):
        DRUG_REPURPOSING = "drug_repurposing", "Drug repurposing (drug–disease link prediction)"
        DRUG_RESPONSE = "drug_response", "Drug response prediction"
        ADVERSE_REACTION = "adverse_reaction", "Adverse drug reaction prediction"
        DRUG_INTERACTION = "drug_interaction", "Drug–drug interaction prediction"

    name = models.CharField(max_length=160, unique=True)
    slug = models.SlugField(max_length=160, unique=True)
    task_type = models.CharField(max_length=32, choices=TaskType.choices, db_index=True)
    description = models.TextField(blank=True)
    target_label = models.CharField(
        max_length=200, blank=True, help_text="What the model predicts"
    )
    is_available = models.BooleanField(
        default=False, help_text="True once at least one version has been trained and registered"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    @property
    def active_version(self):
        return self.versions.filter(is_active=True).order_by("-trained_at").first()

    @property
    def version_count(self) -> int:
        return self.versions.count()


class MLModelVersion(models.Model):
    """A trained artifact with its evaluation metrics and provenance."""

    model = models.ForeignKey(MLModel, on_delete=models.CASCADE, related_name="versions")
    version = models.CharField(max_length=32)
    algorithm = models.CharField(max_length=80, help_text="e.g. RandomForestClassifier, XGBClassifier")
    library = models.CharField(max_length=60, blank=True, help_text="scikit-learn | xgboost | torch")
    artifact_path = models.CharField(max_length=500, help_text="Path to the serialised pipeline")
    preprocessing_path = models.CharField(
        max_length=500, blank=True, help_text="Path to the persisted preprocessing pipeline"
    )
    feature_names = models.JSONField(default=list, blank=True)
    hyperparameters = models.JSONField(default=dict, blank=True)
    training_config = models.JSONField(default=dict, blank=True)
    metrics = models.JSONField(default=dict, blank=True, help_text="Metrics computed on held-out data")
    calibration = models.JSONField(
        default=dict, blank=True, help_text="Probability calibration state / reliability summary"
    )
    dataset_version = models.ForeignKey(
        "datasets.DatasetVersion", on_delete=models.SET_NULL, null=True, blank=True, related_name="model_versions"
    )
    training_rows = models.PositiveIntegerField(default=0)
    test_rows = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=False, db_index=True)
    score_interpretation = models.CharField(
        max_length=255,
        blank=True,
        default="Model score is a ranking signal, not a calibrated probability of clinical effectiveness.",
    )
    limitations = models.TextField(blank=True)
    trained_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="trained_versions"
    )
    trained_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-trained_at"]
        constraints = [
            models.UniqueConstraint(fields=["model", "version"], name="uniq_model_version")
        ]

    def __str__(self) -> str:
        return f"{self.model.name} v{self.version}"

    @property
    def metric_summary(self) -> str:
        m = self.metrics or {}
        keys = ["test_roc_auc", "test_pr_auc", "test_f1", "test_accuracy", "test_r2", "test_rmse"]
        parts = [f"{k.replace('test_', '').upper()}={m[k]:.3f}" for k in keys if isinstance(m.get(k), (int, float))]
        return " · ".join(parts) or "metrics unavailable"

    @property
    def primary_metric(self) -> tuple[str, float] | None:
        m = self.metrics or {}
        for key in ("test_roc_auc", "test_pr_auc", "test_f1", "test_accuracy", "test_r2"):
            if isinstance(m.get(key), (int, float)):
                return key.replace("test_", "").upper(), float(m[key])
        return None


class TrainingJob(models.Model):
    """Execution record for a training run (background or synchronous)."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        BLOCKED = "blocked", "Blocked (missing data)"
        CANCELLED = "cancelled", "Cancelled"

    model = models.ForeignKey(MLModel, on_delete=models.CASCADE, related_name="training_jobs")
    dataset_version = models.ForeignKey(
        "datasets.DatasetVersion", on_delete=models.SET_NULL, null=True, blank=True, related_name="training_jobs"
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED, db_index=True)
    execution_mode = models.CharField(
        max_length=16, default="sync", help_text="celery | sync — how the job was executed"
    )
    celery_task_id = models.CharField(max_length=64, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="training_jobs"
    )
    hyperparameters = models.JSONField(default=dict, blank=True)
    random_seed = models.IntegerField(default=42)
    metrics = models.JSONField(default=dict, blank=True)
    produced_version = models.ForeignKey(
        MLModelVersion, on_delete=models.SET_NULL, null=True, blank=True, related_name="produced_by_jobs"
    )
    log = models.TextField(blank=True)
    error_message = models.TextField(blank=True)
    started_at = models.DateTimeField(blank=True, null=True)
    finished_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.model.name} job #{self.pk} [{self.status}]"

    @property
    def duration_seconds(self) -> float | None:
        if self.started_at and self.finished_at:
            return round((self.finished_at - self.started_at).total_seconds(), 2)
        return None


class Prediction(models.Model):
    """A single model inference, stored for reproducibility and auditing."""

    model_version = models.ForeignKey(MLModelVersion, on_delete=models.CASCADE, related_name="predictions")
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="predictions"
    )
    input_payload = models.JSONField()
    input_fingerprint = models.CharField(max_length=64, blank=True, db_index=True)
    output = models.JSONField(default=dict)
    score = models.FloatField(null=True, blank=True, db_index=True)
    predicted_label = models.CharField(max_length=64, blank=True)
    contributions = models.JSONField(default=list, blank=True)
    explanation = models.TextField(blank=True)
    method = models.CharField(max_length=40, blank=True, help_text="shap | permutation | coefficient")
    duration_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.model_version} → {self.predicted_label or self.score}"


class AnalysisResult(models.Model):
    """A saved analysis belonging to a research project (or standalone)."""

    class AnalysisType(models.TextChoices):
        DRUG_REPURPOSING = "drug_repurposing", "Drug repurposing"
        PHARMACOGENOMICS = "pharmacogenomics", "Pharmacogenomics"
        DRUG_RESPONSE = "drug_response", "Drug response"
        INTERACTION = "interaction", "Drug interaction"
        ADVERSE_REACTION = "adverse_reaction", "Adverse reaction"
        LITERATURE = "literature", "Literature review"
        ASSISTANT = "assistant", "GenAI assistant"

    analysis_type = models.CharField(max_length=24, choices=AnalysisType.choices, db_index=True)
    title = models.CharField(max_length=255)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="analysis_results"
    )
    project = models.ForeignKey(
        "research.ResearchProject",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="analyses",
    )
    model_version = models.ForeignKey(
        MLModelVersion, on_delete=models.SET_NULL, null=True, blank=True, related_name="analyses"
    )
    dataset_version = models.ForeignKey(
        "datasets.DatasetVersion", on_delete=models.SET_NULL, null=True, blank=True, related_name="analyses"
    )
    input_payload = models.JSONField(default=dict)
    output = models.JSONField(default=dict)
    evidence = models.JSONField(default=list, blank=True)
    limitations = models.TextField(blank=True)
    method_note = models.CharField(
        max_length=255,
        blank=True,
        help_text="Whether results come from a trained model, an evidence lookup or a deterministic rule",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.title} [{self.get_analysis_type_display()}]"
