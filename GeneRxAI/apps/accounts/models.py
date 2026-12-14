"""Custom user model, roles and account-related models."""
from __future__ import annotations

import secrets
from datetime import timedelta

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.utils import timezone


class UserRole(models.TextChoices):
    RESEARCHER = "researcher", "Researcher"
    BIOMEDICAL_RESEARCHER = "biomedical_researcher", "Biomedical Researcher"
    CLINICAL_REVIEWER = "clinical_reviewer", "Clinical Reviewer"
    ADMINISTRATOR = "administrator", "Administrator"


#: Capability matrix — the single source of truth for role permissions.
#: Views, templates and the API all consult `User.has_capability`.
ROLE_CAPABILITIES: dict[str, set[str]] = {
    UserRole.RESEARCHER: {
        "view_public_data",
        "run_analysis",
        "manage_own_projects",
        "manage_own_datasets",
        "generate_reports",
        "use_assistant",
    },
    UserRole.BIOMEDICAL_RESEARCHER: {
        "view_public_data",
        "run_analysis",
        "manage_own_projects",
        "manage_own_datasets",
        "generate_reports",
        "use_assistant",
        "upload_genomic_data",
        "view_own_genomic_data",
        "train_models",
        "view_model_registry",
    },
    UserRole.CLINICAL_REVIEWER: {
        "view_public_data",
        "run_analysis",
        "manage_own_projects",
        "generate_reports",
        "use_assistant",
        "upload_genomic_data",
        "view_own_genomic_data",
        "view_all_genomic_data",
        "review_analyses",
        "view_model_registry",
    },
    UserRole.ADMINISTRATOR: {
        "view_public_data",
        "run_analysis",
        "manage_own_projects",
        "manage_own_datasets",
        "generate_reports",
        "use_assistant",
        "upload_genomic_data",
        "view_own_genomic_data",
        "view_all_genomic_data",
        "review_analyses",
        "train_models",
        "view_model_registry",
        "manage_users",
        "manage_datasets",
        "manage_models",
        "view_audit_logs",
        "manage_system_config",
    },
}


class UserManager(BaseUserManager):
    """Email-first user manager."""

    use_in_migrations = True

    def _create_user(self, username, email, password, **extra_fields):
        if not email:
            raise ValueError("An email address is required")
        email = self.normalize_email(email)
        user = self.model(username=username, email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(username, email, password, **extra_fields)

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("role", UserRole.ADMINISTRATOR)
        extra_fields.setdefault("is_email_verified", True)
        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True")
        return self._create_user(username, email, password, **extra_fields)


class User(AbstractUser):
    """Platform user with a biomedical research role."""

    email = models.EmailField(unique=True)
    role = models.CharField(
        max_length=32, choices=UserRole.choices, default=UserRole.RESEARCHER, db_index=True
    )
    organization = models.CharField(max_length=200, blank=True)
    position = models.CharField(max_length=140, blank=True)
    orcid = models.CharField(max_length=32, blank=True, help_text="ORCID identifier, e.g. 0000-0002-1825-0097")
    phone = models.CharField(max_length=40, blank=True)
    bio = models.TextField(blank=True)
    avatar = models.ImageField(upload_to="avatars/", blank=True, null=True)
    is_email_verified = models.BooleanField(default=False)
    last_login_ip = models.GenericIPAddressField(blank=True, null=True)
    search_quota_used = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    # ---------------------------------------------------- user preferences
    class Theme(models.TextChoices):
        SYSTEM = "system", "Match system"
        DARK = "dark", "Dark"
        LIGHT = "light", "Light"

    class Visibility(models.TextChoices):
        PRIVATE = "private", "Private"
        INSTITUTION = "institution", "Visible to my institution"
        PUBLIC = "public", "Public"

    theme = models.CharField(max_length=10, choices=Theme.choices, default=Theme.SYSTEM)
    email_notifications = models.BooleanField(default=True)
    analysis_notifications = models.BooleanField(default=True)
    profile_visibility = models.CharField(
        max_length=16, choices=Visibility.choices, default=Visibility.PRIVATE
    )
    notifications_seen_at = models.DateTimeField(blank=True, null=True)

    objects = UserManager()

    REQUIRED_FIELDS = ["email"]

    class Meta:
        ordering = ["-date_joined"]
        indexes = [models.Index(fields=["role"]), models.Index(fields=["email"])]

    # ------------------------------------------------------------- helpers
    def __str__(self) -> str:
        return self.display_name

    @property
    def display_name(self) -> str:
        full = f"{self.first_name} {self.last_name}".strip()
        return full or self.username

    @property
    def initials(self) -> str:
        parts = [p for p in (self.first_name, self.last_name) if p]
        if len(parts) >= 2:
            return (parts[0][0] + parts[1][0]).upper()
        if parts:
            return parts[0][:2].upper()
        return self.username[:2].upper()

    @property
    def is_administrator(self) -> bool:
        return self.role == UserRole.ADMINISTRATOR or self.is_superuser

    @property
    def is_clinical_reviewer(self) -> bool:
        return self.role == UserRole.CLINICAL_REVIEWER or self.is_administrator

    @property
    def is_biomedical_researcher(self) -> bool:
        return self.role == UserRole.BIOMEDICAL_RESEARCHER

    def capabilities(self) -> set[str]:
        caps = set(ROLE_CAPABILITIES.get(self.role, set()))
        if self.is_superuser:
            for role_caps in ROLE_CAPABILITIES.values():
                caps |= role_caps
        return caps

    def has_capability(self, capability: str) -> bool:
        return capability in self.capabilities()

    def can_view_genomic_profile(self, profile) -> bool:
        """Owners always; reviewers/administrators with the global capability."""
        if profile.owner_id == self.pk:
            return True
        return self.has_capability("view_all_genomic_data")

    # --------------------------------------------------- notification feed
    @property
    def unseen_activities(self):
        """Real per-user events recorded since the feed was last opened."""
        queryset = self.activities.all()
        if self.notifications_seen_at:
            queryset = queryset.filter(created_at__gt=self.notifications_seen_at)
        return queryset

    @property
    def unread_notification_count(self) -> int:
        return self.unseen_activities.count()


class EmailVerificationToken(models.Model):
    """Single-use, time-limited email verification token."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="verification_tokens")
    token = models.CharField(max_length=64, unique=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"verify:{self.user_id}:{self.token[:8]}"

    @classmethod
    def issue(cls, user, ttl_hours: int = 48) -> "EmailVerificationToken":
        return cls.objects.create(
            user=user,
            token=secrets.token_urlsafe(32),
            expires_at=timezone.now() + timedelta(hours=ttl_hours),
        )

    @property
    def is_valid(self) -> bool:
        return self.used_at is None and self.expires_at > timezone.now()

    def consume(self) -> None:
        self.used_at = timezone.now()
        self.save(update_fields=["used_at"])


class UserActivity(models.Model):
    """Coarse-grained activity log used by the dashboard timeline."""

    class Action(models.TextChoices):
        LOGIN = "login", "Signed in"
        LOGOUT = "logout", "Signed out"
        REGISTER = "register", "Registered"
        ANALYSIS = "analysis", "Ran analysis"
        DATASET = "dataset", "Imported dataset"
        TRAINING = "training", "Trained model"
        REPORT = "report", "Generated report"
        PROJECT = "project", "Updated project"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="activities")
    action = models.CharField(max_length=20, choices=Action.choices, db_index=True)
    description = models.CharField(max_length=255, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "user activity"

    def __str__(self) -> str:
        return f"{self.user.display_name} — {self.get_action_display()}"

    @classmethod
    def record(cls, user, action: str, description: str = "", **metadata) -> "UserActivity":
        return cls.objects.create(
            user=user if getattr(user, "is_authenticated", False) else None,
            action=action,
            description=description[:255],
            metadata=metadata or {},
        )
