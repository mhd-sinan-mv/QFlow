from django import forms

from .models import Business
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
