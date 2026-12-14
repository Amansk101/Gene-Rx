from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from .models import EmailVerificationToken, User, UserActivity


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = ("username", "email", "role", "organization", "is_email_verified", "is_active", "date_joined")
    list_filter = ("role", "is_email_verified", "is_active", "is_staff")
    search_fields = ("username", "email", "first_name", "last_name", "organization")
    fieldsets = DjangoUserAdmin.fieldsets + (
        (
            "GeneRx AI profile",
            {
                "fields": (
                    "role",
                    "organization",
                    "position",
                    "orcid",
                    "phone",
                    "bio",
                    "avatar",
                    "is_email_verified",
                    "last_login_ip",
                )
            },
        ),
    )
    add_fieldsets = DjangoUserAdmin.add_fieldsets + (
        ("GeneRx AI profile", {"fields": ("email", "role", "organization")}),
    )


@admin.register(EmailVerificationToken)
class EmailVerificationTokenAdmin(admin.ModelAdmin):
    list_display = ("user", "token", "created_at", "expires_at", "used_at")
    search_fields = ("user__email", "token")
    readonly_fields = ("token", "created_at")


@admin.register(UserActivity)
class UserActivityAdmin(admin.ModelAdmin):
    list_display = ("user", "action", "description", "created_at")
    list_filter = ("action", "created_at")
    search_fields = ("user__email", "description")
