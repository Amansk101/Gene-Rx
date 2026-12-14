"""Administration: audit logging and system configuration."""
from __future__ import annotations

from django.conf import settings
from django.db import models


class AuditLog(models.Model):
    """Append-only record of security-relevant actions."""

    class Action(models.TextChoices):
        LOGIN = "login", "Sign in"
        LOGIN_FAILED = "login_failed", "Failed sign in"
        LOGOUT = "logout", "Sign out"
        REGISTER = "register", "Account created"
        PASSWORD_RESET = "password_reset", "Password reset"
        ROLE_CHANGED = "role_changed", "Role changed"
        ACCOUNT_STATUS = "account_status", "Account activated/deactivated"
        DATA_IMPORT = "data_import", "Dataset imported"
        TRAINING = "training", "Model trained"
        PREDICTION = "prediction", "Prediction executed"
        GENOMIC_ACCESS = "genomic_access", "Genomic data accessed"
        REPORT = "report", "Report generated"
        CONFIG_CHANGED = "config_changed", "Configuration changed"
        PERMISSION_DENIED = "permission_denied", "Permission denied"
        ERROR = "error", "Application error"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="audit_logs"
    )
    action = models.CharField(max_length=24, choices=Action.choices, db_index=True)
    entity_type = models.CharField(max_length=60, blank=True)
    entity_id = models.CharField(max_length=64, blank=True)
    description = models.CharField(max_length=255, blank=True)
    details = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(blank=True, null=True)
    user_agent = models.CharField(max_length=300, blank=True)
    path = models.CharField(max_length=300, blank=True)
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["action", "created_at"])]

    def __str__(self) -> str:
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {self.get_action_display()} — {self.user or 'anonymous'}"

    @classmethod
    def record(
        cls,
        action: str,
        user=None,
        request=None,
        entity_type: str = "",
        entity_id: str = "",
        description: str = "",
        **details,
    ) -> "AuditLog":
        ip = None
        agent = ""
        path = ""
        if request is not None:
            ip = request.META.get("REMOTE_ADDR")
            forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
            if forwarded:
                ip = forwarded.split(",")[0].strip()
            agent = request.META.get("HTTP_USER_AGENT", "")[:300]
            path = request.path[:300]
        if user is not None and not getattr(user, "is_authenticated", False):
            user = None
        return cls.objects.create(
            user=user,
            action=action,
            entity_type=entity_type[:60],
            entity_id=str(entity_id)[:64],
            description=description[:255],
            details=details or {},
            ip_address=ip,
            user_agent=agent,
            path=path,
        )


class SystemConfig(models.Model):
    """Operator-editable key/value configuration (non-secret)."""

    class ValueType(models.TextChoices):
        STRING = "string", "String"
        INT = "int", "Integer"
        FLOAT = "float", "Float"
        BOOL = "bool", "Boolean"
        JSON = "json", "JSON"

    key = models.CharField(max_length=120, unique=True)
    value = models.TextField(blank=True)
    value_type = models.CharField(max_length=10, choices=ValueType.choices, default=ValueType.STRING)
    description = models.CharField(max_length=255, blank=True)
    is_public = models.BooleanField(default=False, help_text="Expose to non-staff templates")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["key"]
        verbose_name = "system configuration"
        verbose_name_plural = "system configuration"

    def __str__(self) -> str:
        return self.key

    def typed_value(self):
        raw = self.value
        try:
            if self.value_type == self.ValueType.INT:
                return int(raw)
            if self.value_type == self.ValueType.FLOAT:
                return float(raw)
            if self.value_type == self.ValueType.BOOL:
                return raw.strip().lower() in {"1", "true", "yes", "on"}
            if self.value_type == self.ValueType.JSON:
                import json

                return json.loads(raw or "null")
        except (TypeError, ValueError):
            return None
        return raw


class DataRetentionPolicy(models.Model):
    """Privacy-conscious retention windows (R19)."""

    class Entity(models.TextChoices):
        GENOMIC_PROFILE = "genomic_profile", "Genetic profiles"
        ANALYSIS = "analysis", "Analysis results"
        PREDICTION = "prediction", "Prediction logs"
        AUDIT_LOG = "audit_log", "Audit logs"
        REPORT = "report", "Generated reports"

    entity = models.CharField(max_length=24, choices=Entity.choices, unique=True)
    retention_days = models.PositiveIntegerField(default=365)
    auto_purge = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    class Meta:
        verbose_name_plural = "data retention policies"

    def __str__(self) -> str:
        return f"{self.get_entity_display()} — {self.retention_days} days"
