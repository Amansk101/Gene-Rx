"""DRF serializers for the AI-engine API."""
from __future__ import annotations

from rest_framework import serializers

from .models import AnalysisResult, MLModel, MLModelVersion, Prediction, TrainingJob


class MLModelVersionSerializer(serializers.ModelSerializer):
    model_name = serializers.CharField(source="model.name", read_only=True)
    task_type = serializers.CharField(source="model.task_type", read_only=True)
    dataset_version_label = serializers.StringRelatedField(source="dataset_version", read_only=True)
    trained_by_username = serializers.CharField(source="trained_by.username", read_only=True, default=None)
    primary_metric = serializers.SerializerMethodField()

    class Meta:
        model = MLModelVersion
        fields = [
            "id",
            "model",
            "model_name",
            "task_type",
            "version",
            "algorithm",
            "library",
            "artifact_path",
            "feature_names",
            "hyperparameters",
            "training_config",
            "metrics",
            "calibration",
            "dataset_version",
            "dataset_version_label",
            "training_rows",
            "test_rows",
            "is_active",
            "score_interpretation",
            "limitations",
            "trained_by_username",
            "trained_at",
            "primary_metric",
        ]
        read_only_fields = fields

    def get_primary_metric(self, obj):
        metric = obj.primary_metric
        if not metric:
            return None
        name, value = metric
        return {"name": name, "value": value}


class MLModelSerializer(serializers.ModelSerializer):
    active_version = serializers.SerializerMethodField()
    version_count = serializers.IntegerField(read_only=True)
    task_label = serializers.CharField(source="get_task_type_display", read_only=True)

    class Meta:
        model = MLModel
        fields = [
            "id",
            "name",
            "slug",
            "task_type",
            "task_label",
            "description",
            "target_label",
            "is_available",
            "version_count",
            "active_version",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_active_version(self, obj):
        version = obj.active_version
        if version is None:
            return None
        return {
            "id": version.pk,
            "version": version.version,
            "algorithm": version.algorithm,
            "library": version.library,
            "trained_at": version.trained_at,
            "metrics": version.metrics,
            "score_interpretation": version.score_interpretation,
            "limitations": version.limitations,
        }


class TrainingJobSerializer(serializers.ModelSerializer):
    model_name = serializers.CharField(source="model.name", read_only=True)
    task_type = serializers.CharField(source="model.task_type", read_only=True)
    requested_by_username = serializers.CharField(source="requested_by.username", read_only=True, default=None)
    produced_version_label = serializers.CharField(source="produced_version.version", read_only=True, default=None)
    duration_seconds = serializers.FloatField(read_only=True)

    class Meta:
        model = TrainingJob
        fields = [
            "id",
            "model",
            "model_name",
            "task_type",
            "dataset_version",
            "status",
            "execution_mode",
            "requested_by_username",
            "hyperparameters",
            "random_seed",
            "metrics",
            "produced_version",
            "produced_version_label",
            "log",
            "error_message",
            "started_at",
            "finished_at",
            "duration_seconds",
            "created_at",
        ]
        read_only_fields = fields


class PredictionSerializer(serializers.ModelSerializer):
    model_name = serializers.CharField(source="model_version.model.name", read_only=True)
    version = serializers.CharField(source="model_version.version", read_only=True)
    algorithm = serializers.CharField(source="model_version.algorithm", read_only=True)

    class Meta:
        model = Prediction
        fields = [
            "id",
            "model_version",
            "model_name",
            "version",
            "algorithm",
            "input_payload",
            "input_fingerprint",
            "output",
            "score",
            "predicted_label",
            "contributions",
            "explanation",
            "method",
            "duration_ms",
            "created_at",
        ]
        read_only_fields = fields


class AnalysisResultSerializer(serializers.ModelSerializer):
    analysis_type_label = serializers.CharField(source="get_analysis_type_display", read_only=True)
    username = serializers.CharField(source="user.username", read_only=True)
    project_title = serializers.CharField(source="project.title", read_only=True, default=None)
    model_version_label = serializers.SerializerMethodField()

    class Meta:
        model = AnalysisResult
        fields = [
            "id",
            "analysis_type",
            "analysis_type_label",
            "title",
            "username",
            "project",
            "project_title",
            "model_version",
            "model_version_label",
            "dataset_version",
            "input_payload",
            "output",
            "evidence",
            "limitations",
            "method_note",
            "created_at",
        ]
        read_only_fields = fields

    def get_model_version_label(self, obj):
        if obj.model_version is None:
            return None
        return f"{obj.model_version.model.name} v{obj.model_version.version}"


# ---------------------------------------------------------------------------
# Request serializers (validation + browsable API documentation)
# ---------------------------------------------------------------------------
class RepurposingRequestSerializer(serializers.Serializer):
    disease = serializers.IntegerField(help_text="Disease primary key")
    top_k = serializers.IntegerField(min_value=5, max_value=100, default=15)
    approved_only = serializers.BooleanField(default=False)
    exclude_documented = serializers.BooleanField(default=True)
    save = serializers.BooleanField(default=False, help_text="Persist the run as an AnalysisResult")


class PairScoreRequestSerializer(serializers.Serializer):
    drug = serializers.IntegerField(help_text="Drug primary key")
    disease = serializers.IntegerField(help_text="Disease primary key")


class InteractionScoreRequestSerializer(serializers.Serializer):
    drug_a = serializers.IntegerField(help_text="First drug primary key")
    drug_b = serializers.IntegerField(help_text="Second drug primary key")

    def validate(self, attrs):
        if attrs["drug_a"] == attrs["drug_b"]:
            raise serializers.ValidationError("Choose two different drugs.")
        return attrs


class ReactionSignalRequestSerializer(serializers.Serializer):
    drug = serializers.IntegerField(help_text="Drug primary key")
    reaction_category = serializers.CharField(max_length=120)


class ResponseContextRequestSerializer(serializers.Serializer):
    gene_symbol = serializers.CharField(max_length=32)
    drug_name = serializers.CharField(max_length=200)
    phenotype = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    diplotypes = serializers.ListField(child=serializers.CharField(max_length=64), required=False, default=list)


class TrainRequestSerializer(serializers.Serializer):
    task = serializers.ChoiceField(choices=[("drug_repurposing", "drug_repurposing"),
                                            ("drug_response", "drug_response"),
                                            ("adverse_reaction", "adverse_reaction"),
                                            ("drug_interaction", "drug_interaction")])
    seed = serializers.IntegerField(min_value=0, max_value=100000, default=42)
    iterations = serializers.IntegerField(min_value=1, max_value=80, default=12)
    cv_folds = serializers.IntegerField(min_value=2, max_value=10, default=3)


class AssistantRequestSerializer(serializers.Serializer):
    question = serializers.CharField(max_length=1000)
    max_sources = serializers.IntegerField(min_value=1, max_value=12, default=6)
    save = serializers.BooleanField(default=False)
