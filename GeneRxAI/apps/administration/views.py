"""Administration console: users, audit trail, configuration and retention.

Every view is restricted to administrators.  A denied access attempt is
recorded in the audit log before the request is rejected.
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.models import User, UserRole
from apps.ai_engine.models import MLModelVersion
from apps.datasets.models import Dataset
from apps.reports.models import GeneratedReport

from .models import AuditLog, DataRetentionPolicy, SystemConfig

logger = logging.getLogger("generx.administration")

#: Badge styling per audit action, keyed by the raw stored value.
_ACTION_BADGE = {
    "login": "badge-info",
    "register": "badge-info",
    "logout": "badge-muted",
    "password_reset": "badge-muted",
    "role_changed": "badge-warn",
    "account_status": "badge-warn",
    "config_changed": "badge-warn",
    "data_import": "badge-teal",
    "training": "badge-teal",
    "prediction": "badge-teal",
    "report": "badge-teal",
    "genomic_access": "badge-violet",
    "login_failed": "badge-danger",
    "permission_denied": "badge-danger",
    "error": "badge-danger",
}


def _ensure_administrator(request):
    """Raise PermissionDenied for non-administrators, auditing the attempt first."""
    if not request.user.is_administrator:
        AuditLog.record(
            AuditLog.Action.PERMISSION_DENIED,
            user=request.user,
            request=request,
            entity_type="administration",
            description="Administration console access denied",
            status_code=403,
        )
        raise PermissionDenied("Administrator access required.")


def _annotate_badges(logs):
    for log in logs:
        log.badge_class = _ACTION_BADGE.get(log.action, "badge-muted")


def _parse_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _validate_config_value(value_type, raw):
    """Return ``(ok, normalized_value, error_message)`` for a typed config value."""
    if value_type == SystemConfig.ValueType.INT:
        try:
            int(raw)
        except (TypeError, ValueError):
            return False, raw, "Value must be an integer."
        return True, raw, ""
    if value_type == SystemConfig.ValueType.FLOAT:
        try:
            float(raw)
        except (TypeError, ValueError):
            return False, raw, "Value must be a number."
        return True, raw, ""
    if value_type == SystemConfig.ValueType.BOOL:
        if raw.strip().lower() not in {"true", "false", "1", "0"}:
            return False, raw, "Boolean value must be true, false, 1 or 0."
        return True, raw, ""
    if value_type == SystemConfig.ValueType.JSON:
        try:
            json.loads(raw or "null")
        except (TypeError, ValueError):
            return False, raw, "Value must be valid JSON."
        return True, raw, ""
    return True, raw, ""


# --------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------
@login_required
def home(request):
    _ensure_administrator(request)

    since = timezone.now() - timedelta(hours=24)
    recent_audit = list(AuditLog.objects.select_related("user")[:20])
    _annotate_badges(recent_audit)

    context = {
        "total_users": User.objects.count(),
        "active_users": User.objects.filter(is_active=True).count(),
        "administrators": User.objects.filter(
            Q(role=UserRole.ADMINISTRATOR) | Q(is_superuser=True)
        ).count(),
        "audit_events_24h": AuditLog.objects.filter(created_at__gte=since).count(),
        "dataset_count": Dataset.objects.count(),
        "model_versions": MLModelVersion.objects.count(),
        "report_count": GeneratedReport.objects.count(),
        "configs": SystemConfig.objects.all(),
        "policies": DataRetentionPolicy.objects.all(),
        "recent_audit": recent_audit,
        "page_title": "Administration console",
        "page_subtitle": "Users, audit trail, configuration and data retention",
    }
    return render(request, "administration/home.html", context)


# --------------------------------------------------------------------------
# Users
# --------------------------------------------------------------------------
@login_required
def users(request):
    _ensure_administrator(request)

    if request.method == "POST":
        return _user_action(request)

    query = request.GET.get("q", "").strip()
    role = request.GET.get("role", "").strip()

    user_qs = User.objects.all()
    if query:
        user_qs = user_qs.filter(
            Q(username__icontains=query)
            | Q(email__icontains=query)
            | Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
        )
    if role in dict(UserRole.choices):
        user_qs = user_qs.filter(role=role)

    paginator = Paginator(user_qs, 25)
    page = paginator.get_page(request.GET.get("page"))

    context = {
        "page_obj": page,
        "roles": UserRole.choices,
        "q": query,
        "role": role,
        "page_title": "Users",
        "page_subtitle": f"{paginator.count} account(s)",
    }
    return render(request, "administration/users.html", context)


@login_required
@require_POST
def _user_action(request):
    _ensure_administrator(request)

    action = request.GET.get("action") or request.POST.get("action", "")
    target = User.objects.filter(pk=request.POST.get("user_id")).first()
    if target is None:
        messages.error(request, "The requested user was not found.")
        return redirect("administration:users")

    if action == "set_role":
        new_role = request.POST.get("role", "")
        if new_role not in dict(UserRole.choices):
            messages.error(request, "Unknown role requested.")
            return redirect("administration:users")
        if target.pk == request.user.pk and new_role != UserRole.ADMINISTRATOR:
            messages.error(request, "You cannot change your own administrator role.")
            return redirect("administration:users")
        previous = target.get_role_display()
        target.role = new_role
        target.save(update_fields=["role"])
        AuditLog.record(
            AuditLog.Action.ROLE_CHANGED,
            user=request.user,
            request=request,
            entity_type="user",
            entity_id=target.pk,
            description=f"Role for {target.username} changed from {previous} to {target.get_role_display()}",
        )
        messages.success(
            request, f"Role for {target.display_name} updated to {target.get_role_display()}."
        )

    elif action == "toggle_active":
        if target.pk == request.user.pk:
            messages.error(request, "You cannot deactivate your own account.")
            return redirect("administration:users")
        target.is_active = not target.is_active
        target.save(update_fields=["is_active"])
        AuditLog.record(
            AuditLog.Action.ACCOUNT_STATUS,
            user=request.user,
            request=request,
            entity_type="user",
            entity_id=target.pk,
            description=f"Account {target.username} {'activated' if target.is_active else 'deactivated'}",
        )
        messages.success(
            request,
            f"{target.display_name} has been {'activated' if target.is_active else 'deactivated'}.",
        )

    elif action == "toggle_verified":
        target.is_email_verified = not target.is_email_verified
        target.save(update_fields=["is_email_verified"])
        AuditLog.record(
            AuditLog.Action.ACCOUNT_STATUS,
            user=request.user,
            request=request,
            entity_type="user",
            entity_id=target.pk,
            description=(
                f"Email verification for {target.username} "
                f"{'set to verified' if target.is_email_verified else 'cleared'}"
            ),
        )
        messages.success(
            request,
            f"Email verification for {target.display_name} "
            f"{'confirmed' if target.is_email_verified else 'cleared'}.",
        )

    else:
        messages.error(request, "Unknown user action.")

    return redirect("administration:users")


# --------------------------------------------------------------------------
# Audit log
# --------------------------------------------------------------------------
@login_required
def audit_log(request):
    _ensure_administrator(request)

    action = request.GET.get("action", "").strip()
    user_filter = request.GET.get("user", "").strip()
    query = request.GET.get("q", "").strip()
    date_from = request.GET.get("from", "").strip()
    date_to = request.GET.get("to", "").strip()

    logs = AuditLog.objects.select_related("user")
    if action in dict(AuditLog.Action.choices):
        logs = logs.filter(action=action)
    if user_filter:
        if user_filter.isdigit():
            logs = logs.filter(user_id=user_filter)
        else:
            logs = logs.filter(user__username__iexact=user_filter)
    if query:
        logs = logs.filter(description__icontains=query)

    parsed_from = _parse_date(date_from)
    if parsed_from:
        logs = logs.filter(created_at__date__gte=parsed_from)
    parsed_to = _parse_date(date_to)
    if parsed_to:
        logs = logs.filter(created_at__date__lte=parsed_to)

    paginator = Paginator(logs, 50)
    page = paginator.get_page(request.GET.get("page"))
    for log in page.object_list:
        log.details_json = (
            json.dumps(log.details, indent=2, sort_keys=True) if log.details else ""
        )
        log.badge_class = _ACTION_BADGE.get(log.action, "badge-muted")

    context = {
        "page_obj": page,
        "actions": AuditLog.Action.choices,
        "action": action,
        "user_filter": user_filter,
        "q": query,
        "date_from": date_from,
        "date_to": date_to,
        "page_title": "Audit log",
        "page_subtitle": f"{paginator.count} event(s)",
    }
    return render(request, "administration/audit_log.html", context)


# --------------------------------------------------------------------------
# System configuration
# --------------------------------------------------------------------------
@login_required
def config(request):
    _ensure_administrator(request)

    if request.method == "POST":
        return _config_action(request)

    context = {
        "configs": SystemConfig.objects.all(),
        "value_types": SystemConfig.ValueType.choices,
        "page_title": "System configuration",
        "page_subtitle": f"{SystemConfig.objects.count()} key(s)",
    }
    return render(request, "administration/config.html", context)


@login_required
@require_POST
def _config_action(request):
    _ensure_administrator(request)

    config_id = request.POST.get("config_id")
    if config_id:
        entry = SystemConfig.objects.filter(pk=config_id).first()
        if entry is None:
            messages.error(request, "The requested configuration key was not found.")
            return redirect("administration:config")
        raw = request.POST.get("value", "")
        ok, normalized, error = _validate_config_value(entry.value_type, raw)
        if not ok:
            messages.error(request, f"{entry.key}: {error}")
            return redirect("administration:config")
        previous = entry.value
        entry.value = normalized
        entry.save(update_fields=["value", "updated_at"])
        AuditLog.record(
            AuditLog.Action.CONFIG_CHANGED,
            user=request.user,
            request=request,
            entity_type="system_config",
            entity_id=entry.pk,
            description=f"Updated configuration '{entry.key}'",
            previous=previous[:200],
            new=normalized[:200],
        )
        messages.success(request, f"Configuration '{entry.key}' updated.")
        return redirect("administration:config")

    key = request.POST.get("key", "").strip()
    if not key:
        messages.error(request, "A configuration key is required.")
        return redirect("administration:config")
    if SystemConfig.objects.filter(key=key).exists():
        messages.error(request, f"A configuration key '{key}' already exists.")
        return redirect("administration:config")

    value_type = request.POST.get("value_type", SystemConfig.ValueType.STRING)
    if value_type not in dict(SystemConfig.ValueType.choices):
        value_type = SystemConfig.ValueType.STRING
    raw = request.POST.get("value", "")
    ok, normalized, error = _validate_config_value(value_type, raw)
    if not ok:
        messages.error(request, f"{key}: {error}")
        return redirect("administration:config")

    entry = SystemConfig.objects.create(
        key=key,
        value=normalized,
        value_type=value_type,
        description=request.POST.get("description", "")[:255],
        is_public=request.POST.get("is_public") == "on",
    )
    AuditLog.record(
        AuditLog.Action.CONFIG_CHANGED,
        user=request.user,
        request=request,
        entity_type="system_config",
        entity_id=entry.pk,
        description=f"Created configuration '{entry.key}'",
        value_type=value_type,
    )
    messages.success(request, f"Configuration '{entry.key}' created.")
    return redirect("administration:config")


# --------------------------------------------------------------------------
# Data retention
# --------------------------------------------------------------------------
@login_required
def retention(request):
    _ensure_administrator(request)

    if request.method == "POST":
        return _retention_action(request)

    context = {
        "policies": DataRetentionPolicy.objects.all(),
        "page_title": "Data retention",
        "page_subtitle": "Privacy-by-design retention windows",
    }
    return render(request, "administration/retention.html", context)


@login_required
@require_POST
def _retention_action(request):
    _ensure_administrator(request)

    policy = DataRetentionPolicy.objects.filter(pk=request.POST.get("policy_id")).first()
    if policy is None:
        messages.error(request, "The requested retention policy was not found.")
        return redirect("administration:retention")

    raw_days = request.POST.get("retention_days", "").strip()
    try:
        days = int(raw_days)
        if days < 0:
            raise ValueError
    except (TypeError, ValueError):
        messages.error(request, "Retention days must be a non-negative integer.")
        return redirect("administration:retention")

    policy.retention_days = days
    policy.auto_purge = request.POST.get("auto_purge") == "on"
    policy.save(update_fields=["retention_days", "auto_purge"])
    AuditLog.record(
        AuditLog.Action.CONFIG_CHANGED,
        user=request.user,
        request=request,
        entity_type="data_retention_policy",
        entity_id=policy.pk,
        description=(
            f"Retention for {policy.get_entity_display()} set to {days} days "
            f"(auto-purge {'on' if policy.auto_purge else 'off'})"
        ),
    )
    messages.success(
        request, f"Retention policy for {policy.get_entity_display()} updated."
    )
    return redirect("administration:retention")
