"""Authentication, registration and profile views."""
from __future__ import annotations

import json
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import (
    SESSION_KEY,
    login as auth_login,
    logout as auth_logout,
    update_session_auth_hash,
)
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.sessions.models import Session
from django.core.mail import send_mail
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.administration.models import AuditLog
from .forms import LoginForm, PreferencesForm, ProfileForm, RegistrationForm, SettingsForm
from .models import EmailVerificationToken, User, UserActivity

logger = logging.getLogger("generx.accounts")


def _client_ip(request) -> str | None:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def _send_verification_email(request, user, token: EmailVerificationToken) -> None:
    """Send (or console-print) a verification link.  Never blocks signup."""
    link = request.build_absolute_uri(reverse("accounts:verify_email", args=[token.token]))
    try:
        send_mail(
            subject="GeneRx AI — confirm your email address",
            message=(
                f"Hello {user.display_name},\n\n"
                "Confirm your GeneRx AI research account by opening the link below:\n"
                f"{link}\n\n"
                "If you did not request this account you can ignore this message.\n"
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=True,
        )
    except Exception:  # pragma: no cover - SMTP not configured in development
        logger.exception("Verification email delivery failed")


@require_http_methods(["GET", "POST"])
def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard:home")

    form = LoginForm(request=request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.user
        auth_login(request, user)
        if not form.cleaned_data.get("remember_me"):
            request.session.set_expiry(0)
        # Remember lightweight device metadata so the settings page can list
        # and revoke individual sessions.
        request.session["user_agent"] = request.META.get("HTTP_USER_AGENT", "")[:200]
        request.session["login_ip"] = _client_ip(request) or ""
        user.last_login_ip = _client_ip(request)
        user.save(update_fields=["last_login_ip"])
        AuditLog.record(AuditLog.Action.LOGIN, user=user, request=request, description="Signed in")
        UserActivity.record(user, UserActivity.Action.LOGIN, "Signed in", ip=_client_ip(request))
        messages.success(request, f"Welcome back, {user.display_name}.")
        next_url = request.GET.get("next") or request.POST.get("next")
        if next_url and next_url.startswith("/"):
            return redirect(next_url)
        return redirect("dashboard:home")

    if request.method == "POST":
        AuditLog.record(
            AuditLog.Action.LOGIN_FAILED,
            request=request,
            description=f"Failed sign-in for '{(request.POST.get('identifier') or '')[:60]}'",
        )
    return render(request, "accounts/login.html", {"form": form, "page_title": "Sign in"})


@require_http_methods(["GET", "POST"])
def register_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard:home")

    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        token = EmailVerificationToken.issue(user)
        _send_verification_email(request, user, token)
        AuditLog.record(AuditLog.Action.REGISTER, user=user, request=request, description="Account created")
        UserActivity.record(user, UserActivity.Action.REGISTER, "Account created")
        auth_login(request, user)
        messages.success(
            request,
            "Your research account is ready. Please confirm your email address to unlock all features.",
        )
        return redirect("dashboard:home")
    return render(request, "accounts/register.html", {"form": form, "page_title": "Create account"})


@require_POST
def logout_view(request):
    user = request.user
    if user.is_authenticated:
        AuditLog.record(AuditLog.Action.LOGOUT, user=user, request=request, description="Signed out")
        UserActivity.record(user, UserActivity.Action.LOGOUT, "Signed out")
    auth_logout(request)
    messages.info(request, "You have been signed out.")
    return redirect("core:landing")


@login_required
def profile_view(request):
    return render(
        request,
        "accounts/profile.html",
        {
            "profile_user": request.user,
            "activities": request.user.activities.all()[:20],
            "capabilities": sorted(request.user.capabilities()),
            "page_title": "My profile",
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def profile_edit(request):
    form = ProfileForm(request.POST or None, request.FILES or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profile updated.")
        return redirect("accounts:profile")
    return render(
        request,
        "accounts/profile_edit.html",
        {"form": form, "page_title": "Edit profile"},
    )


@login_required
@require_http_methods(["GET", "POST"])
def settings_view(request):
    # Each card posts its own form, so only bind the form whose button fired.
    settings_form = SettingsForm(request.POST if "update_email" in request.POST else None, instance=request.user)
    preferences_form = PreferencesForm(request.POST if "update_preferences" in request.POST else None, instance=request.user)
    password_form = PasswordChangeForm(user=request.user, data=request.POST if "change_password" in request.POST else None)
    if request.method == "POST":
        if "update_email" in request.POST and settings_form.is_valid():
            settings_form.save()
            messages.success(request, "Account settings saved.")
            return redirect("accounts:settings")
        if "update_preferences" in request.POST and preferences_form.is_valid():
            preferences_form.save()
            AuditLog.record(
                AuditLog.Action.CONFIG_CHANGED,
                user=request.user,
                request=request,
                description="Preferences updated",
                theme=preferences_form.cleaned_data.get("theme"),
                profile_visibility=preferences_form.cleaned_data.get("profile_visibility"),
            )
            messages.success(request, "Preferences saved.")
            return redirect("accounts:settings")
        if "update_preferences" in request.POST:
            messages.error(request, "Please correct the preference errors below.")
        if "revoke_session" in request.POST:
            _revoke_session(request, request.POST.get("session_key", ""))
            return redirect("accounts:settings")
        if "change_password" in request.POST and password_form.is_valid():
            user = password_form.save()
            update_session_auth_hash(request, user)
            AuditLog.record(AuditLog.Action.PASSWORD_RESET, user=user, request=request, description="Password changed")
            messages.success(request, "Password changed successfully.")
            return redirect("accounts:settings")
        if "change_password" in request.POST:
            messages.error(request, "Please correct the password errors below.")
    return render(
        request,
        "accounts/settings.html",
        {
            "settings_form": settings_form,
            "preferences_form": preferences_form,
            "password_form": password_form,
            "sessions": _user_sessions(request),
            "page_title": "Account settings",
        },
    )


# --------------------------------------------------------------------------
# JSON endpoints — theme preference and the notification centre
# --------------------------------------------------------------------------
@login_required
@require_POST
def theme_preference(request):
    """Persist the interface theme chosen in the top navigation bar."""
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": "Malformed request body."}, status=400)
    theme = str(payload.get("theme", "")).strip()
    valid = {choice for choice, _ in User.Theme.choices}
    if theme not in valid:
        return JsonResponse({"detail": "Unknown theme."}, status=400)
    if request.user.theme != theme:
        request.user.theme = theme
        request.user.save(update_fields=["theme"])
    return JsonResponse({"theme": theme})


@login_required
@require_http_methods(["GET"])
def notifications_list(request):
    """Full-page notification centre for the signed-in user."""
    return render(
        request,
        "accounts/notifications.html",
        {
            "activities": request.user.activities.all()[:50],
            "unread": request.user.unread_notification_count,
            "page_title": "Notifications",
        },
    )


@login_required
@require_POST
def notifications_read(request):
    """Mark the notification feed as seen for the signed-in user."""
    request.user.notifications_seen_at = timezone.now()
    request.user.save(update_fields=["notifications_seen_at"])
    return JsonResponse({"unread": 0})


# --------------------------------------------------------------------------
# Session management
# --------------------------------------------------------------------------
def _user_sessions(request) -> list[dict]:
    """Active sessions belonging to the signed-in user, newest login first."""
    current_key = request.session.session_key
    rows: list[dict] = []
    for session in Session.objects.filter(expire_date__gte=timezone.now()).order_by("-expire_date"):
        data = session.get_decoded()
        if data.get(SESSION_KEY) != str(request.user.pk):
            continue
        rows.append(
            {
                "key": session.session_key,
                "preview": f"{session.session_key[:6]}…{session.session_key[-4:]}",
                "is_current": session.session_key == current_key,
                "expires_at": session.expire_date,
                "user_agent": data.get("user_agent", "") or "Unknown device",
                "ip_address": data.get("login_ip", ""),
            }
        )
    return rows


def _revoke_session(request, session_key: str) -> None:
    """Delete another session owned by the current user (never the current one)."""
    if not session_key or session_key == request.session.session_key:
        messages.error(request, "The current session cannot be revoked from here.")
        return
    session = Session.objects.filter(session_key=session_key).first()
    if session is None or session.get_decoded().get(SESSION_KEY) != str(request.user.pk):
        messages.error(request, "That session could not be found.")
        return
    session.delete()
    AuditLog.record(
        AuditLog.Action.CONFIG_CHANGED,
        user=request.user,
        request=request,
        description="Session revoked",
    )
    messages.success(request, "Session signed out.")


@require_http_methods(["GET"])
def verify_email(request, token: str):
    record = EmailVerificationToken.objects.filter(token=token).select_related("user").first()
    if record is None:
        messages.error(request, "This verification link is not recognised.")
        return redirect("accounts:login")
    if not record.is_valid:
        messages.warning(request, "This verification link has expired. Request a new one from your profile.")
        return redirect("accounts:profile" if request.user.is_authenticated else "accounts:login")
    record.consume()
    user = record.user
    if not user.is_email_verified:
        user.is_email_verified = True
        user.save(update_fields=["is_email_verified"])
    messages.success(request, "Email address confirmed. Thank you.")
    return redirect("dashboard:home" if request.user.is_authenticated else "accounts:login")


@login_required
@require_POST
def resend_verification(request):
    if request.user.is_email_verified:
        messages.info(request, "Your email address is already confirmed.")
        return redirect("accounts:profile")
    token = EmailVerificationToken.issue(request.user)
    _send_verification_email(request, request.user, token)
    messages.success(request, "A new confirmation link has been sent.")
    return redirect("accounts:profile")


# --------------------------------------------------------------------------
# Password reset (function views wrapping Django's built-in forms/templates)
# --------------------------------------------------------------------------
@require_http_methods(["GET", "POST"])
def password_reset(request):
    from django.contrib.auth.views import PasswordResetView

    return PasswordResetView.as_view(
        template_name="accounts/password_reset.html",
        email_template_name="accounts/password_reset_email.txt",
        subject_template_name="accounts/password_reset_subject.txt",
        success_url=reverse("accounts:password_reset_done"),
    )(request)


@require_http_methods(["GET"])
def password_reset_done(request):
    from django.contrib.auth.views import PasswordResetDoneView

    return PasswordResetDoneView.as_view(template_name="accounts/password_reset_done.html")(request)


@require_http_methods(["GET", "POST"])
def password_reset_confirm(request, uidb64=None, token=None):
    from django.contrib.auth.views import PasswordResetConfirmView

    return PasswordResetConfirmView.as_view(
        template_name="accounts/password_reset_confirm.html",
        success_url=reverse("accounts:password_reset_complete"),
    )(request, uidb64=uidb64, token=token)


@require_http_methods(["GET"])
def password_reset_complete(request):
    from django.contrib.auth.views import PasswordResetCompleteView

    return PasswordResetCompleteView.as_view(template_name="accounts/password_reset_complete.html")(request)
