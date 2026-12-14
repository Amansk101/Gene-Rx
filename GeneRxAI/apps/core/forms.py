from django import forms

from .models import ContactMessage


class ContactForm(forms.ModelForm):
    class Meta:
        model = ContactMessage
        fields = ["name", "email", "organization", "subject", "message"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control", "placeholder": "Your name", "required": True}),
            "email": forms.EmailInput(attrs={"class": "form-control", "placeholder": "you@institution.org", "required": True}),
            "organization": forms.TextInput(attrs={"class": "form-control", "placeholder": "Institution / lab (optional)"}),
            "subject": forms.TextInput(attrs={"class": "form-control", "placeholder": "Subject", "required": True}),
            "message": forms.Textarea(attrs={"class": "form-control", "rows": 5, "placeholder": "How can we help with your research?", "required": True}),
        }

    def clean_message(self):
        message = self.cleaned_data["message"].strip()
        if len(message) < 15:
            raise forms.ValidationError("Please provide a more detailed message (at least 15 characters).")
        return message
