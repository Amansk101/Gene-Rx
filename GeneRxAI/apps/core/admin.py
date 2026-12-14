from django.contrib import admin

from .models import ContactMessage


@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    list_display = ("subject", "name", "email", "organization", "created_at", "is_handled")
    list_filter = ("is_handled", "created_at")
    search_fields = ("subject", "name", "email", "message")
    readonly_fields = ("created_at",)
