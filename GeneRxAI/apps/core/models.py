from django.db import models


class ContactMessage(models.Model):
    """Enquiry submitted through the public contact form."""

    name = models.CharField(max_length=140)
    email = models.EmailField()
    organization = models.CharField(max_length=180, blank=True)
    subject = models.CharField(max_length=200)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    is_handled = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.subject} — {self.email}"
