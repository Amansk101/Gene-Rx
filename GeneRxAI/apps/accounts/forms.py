"""Authentication and profile forms."""
from __future__ import annotations

from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .models import User, UserRole

TEXT = {"class": "form-control"}
SELECT = {"class": "form-select"}

#: Roles a visitor may self-register with.  The administrator role is granted
#: only by an existing administrator through the admin console.
SELF_REGISTER_ROLES = [
    (UserRole.RESEARCHER, UserRole.RESEARCHER.label),
    (UserRole.BIOMEDICAL_RESEARCHER, UserRole.BIOMEDICAL_RESEARCHER.label),
    (UserRole.CLINICAL_REVIEWER, UserRole.CLINICAL_REVIEWER.label),
]


class LoginForm(forms.Form):
    """Accepts either a username or an email address."""

    identifier = forms.CharField(
        label="Username or email",
        widget=forms.TextInput(
            attrs={**TEXT, "placeholder": "username or you@institution.org", "autofocus": True, "autocomplete": "username"}
        ),
    )
    password = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(attrs={**TEXT, "placeholder": "••••••••", "autocomplete": "current-password"}),
    )
    remember_me = forms.BooleanField(required=False, initial=True, label="Keep me signed in")

    def __init__(self, request=None, *args, **kwargs):
        self.request = request
        self.user = None
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        identifier = (cleaned.get("identifier") or "").strip()
        password = cleaned.get("password")
        if not identifier or not password:
            return cleaned

        user = authenticate(self.request, username=identifier, password=password)
        if user is None and "@" in identifier:
            # Email-first fallback: resolve the address to a username.
            match = User.objects.filter(email__iexact=identifier).only("username").first()
            if match is not None:
                user = authenticate(self.request, username=match.username, password=password)
        if user is None:
            raise ValidationError("Incorrect username/email or password.", code="invalid_login")
        if not user.is_active:
            raise ValidationError("This account has been deactivated. Please contact an administrator.")
        self.user = user
        return cleaned


class RegistrationForm(forms.ModelForm):
    """Self-service registration with an explicit research role."""

    password1 = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(attrs={**TEXT, "autocomplete": "new-password", "placeholder": "At least 8 characters"}),
    )
    password2 = forms.CharField(
        label="Confirm password",
        widget=forms.PasswordInput(attrs={**TEXT, "autocomplete": "new-password", "placeholder": "Repeat password"}),
    )
    role = forms.ChoiceField(choices=SELF_REGISTER_ROLES, widget=forms.Select(attrs=SELECT))
    acknowledge = forms.BooleanField(
        label="I understand this platform is a research prototype and not a medical device.",
        widget=forms.CheckboxInput(),
    )

    class Meta:
        model = User
        fields = ["first_name", "last_name", "username", "email", "organization", "position"]
        widgets = {
            "first_name": forms.TextInput(attrs={**TEXT, "placeholder": "Ada", "autofocus": True}),
            "last_name": forms.TextInput(attrs={**TEXT, "placeholder": "Lovelace"}),
            "username": forms.TextInput(attrs={**TEXT, "placeholder": "ada.lovelace"}),
            "email": forms.EmailInput(attrs={**TEXT, "placeholder": "you@institution.org"}),
            "organization": forms.TextInput(attrs={**TEXT, "placeholder": "Institution / laboratory"}),
            "position": forms.TextInput(attrs={**TEXT, "placeholder": "Role or title (optional)"}),
        }

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("An account already exists for this email address.")
        return email

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if User.objects.filter(username__iexact=username).exists():
            raise ValidationError("That username is already taken.")
        return username

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get("password1"), cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "The two password fields did not match.")
        elif p1:
            try:
                validate_password(p1, self.instance)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned

    def save(self, commit: bool = True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.role = self.cleaned_data["role"]
        user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
        return user


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["first_name", "last_name", "organization", "position", "orcid", "phone", "bio"]
        widgets = {
            "first_name": forms.TextInput(attrs=TEXT),
            "last_name": forms.TextInput(attrs=TEXT),
            "organization": forms.TextInput(attrs=TEXT),
            "position": forms.TextInput(attrs=TEXT),
            "orcid": forms.TextInput(attrs={**TEXT, "placeholder": "0000-0002-1825-0097"}),
            "phone": forms.TextInput(attrs=TEXT),
            "bio": forms.Textarea(attrs={**TEXT, "rows": 4, "placeholder": "Research interests, affiliations, current work."}),
        }


class SettingsForm(forms.ModelForm):
    """Account settings that do not affect authentication credentials."""

    class Meta:
        model = User
        fields = ["email"]
        widgets = {"email": forms.EmailInput(attrs=TEXT)}

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise ValidationError("Another account already uses this email address.")
        return email


class PreferencesForm(forms.ModelForm):
    """Interface, notification and privacy preferences persisted to the account."""

    class Meta:
        model = User
        fields = ["theme", "email_notifications", "analysis_notifications", "profile_visibility"]
        widgets = {
            "theme": forms.Select(attrs=SELECT),
            "profile_visibility": forms.Select(attrs=SELECT),
        }
        help_texts = {
            "theme": "Applies to this account on every device you sign in from.",
            "email_notifications": "Product and account notices sent to your email address.",
            "analysis_notifications": "In-app notice when one of your analyses or training jobs finishes.",
            "profile_visibility": "Controls who can see your research profile and activity.",
        }
