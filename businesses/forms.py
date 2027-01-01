from django import forms
from django.core.exceptions import ValidationError

from .models import Business, Service
from .utils import PHONE_VALIDATOR, normalize_phone


class BusinessRegistrationForm(forms.ModelForm):
    class Meta:
        model = Business
        fields = [
            "name",
            "business_type",
            "phone",
            "email",
            "address",
            "description",
            "logo",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"maxlength": 150}),
            "business_type": forms.TextInput(attrs={"maxlength": 100, "placeholder": "e.g. Dental clinic, Salon"}),
            "phone": forms.TextInput(attrs={"maxlength": 32, "placeholder": "+1234567890"}),
            "email": forms.EmailInput(attrs={"autocomplete": "email"}),
            "address": forms.Textarea(attrs={"rows": 3}),
            "description": forms.Textarea(attrs={"rows": 3}),
        }
        labels = {
            "name": "Business name",
            "business_type": "Business type",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Allow formatted input; normalize and validate in clean_phone().
        self.fields["phone"].max_length = 32
        self.fields["phone"].validators = []
        self.fields["phone"].widget.attrs["maxlength"] = "32"

    def clean_name(self):
        name = self.cleaned_data.get("name", "").strip()
        if not name:
            raise forms.ValidationError("Business name is required.")
        return name

    def clean_business_type(self):
        business_type = self.cleaned_data.get("business_type", "").strip()
        if not business_type:
            raise forms.ValidationError("Business type is required.")
        return business_type

    def clean_phone(self):
        phone = normalize_phone(self.cleaned_data.get("phone", ""))
        PHONE_VALIDATOR(phone)
        return phone


class ServiceForm(forms.ModelForm):
    class Meta:
        model = Service
        fields = [
            "name",
            "description",
            "estimated_duration",
            "token_prefix",
            "is_active",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"maxlength": 150}),
            "description": forms.Textarea(attrs={"rows": 3}),
            "estimated_duration": forms.NumberInput(attrs={"min": 1}),
            "token_prefix": forms.TextInput(attrs={"maxlength": 10, "placeholder": "e.g. DENT"}),
        }
        labels = {
            "estimated_duration": "Estimated duration (minutes)",
            "token_prefix": "Token prefix (optional)",
        }

    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.business = business
        if self.business is not None:
            self.instance.business = self.business
        self.fields["token_prefix"].required = False

    def clean_name(self):
        name = self.cleaned_data.get("name", "").strip()
        if not name:
            raise forms.ValidationError("Service name is required.")
        business = self.business or getattr(self.instance, "business_id", None) and self.instance.business
        if business is not None:
            qs = Service.objects.filter(business=business, name__iexact=name)
            if self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise forms.ValidationError("A service with this name already exists for this business.")
        return name

    def clean_token_prefix(self):
        prefix = (self.cleaned_data.get("token_prefix") or "").strip().upper()
        business = self.business or (self.instance.business if getattr(self.instance, "business_id", None) else None)
        if prefix and business is not None:
            qs = Service.objects.filter(business=business, token_prefix=prefix)
            if self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise forms.ValidationError("This token prefix is already used by another service in this business.")
        return prefix

    def clean_estimated_duration(self):
        value = self.cleaned_data.get("estimated_duration")
        if value is None or value < 1:
            raise forms.ValidationError("Estimated duration must be at least 1 minute.")
        return value
