from django import forms

from businesses.models import Service
from businesses.utils import PHONE_VALIDATOR, normalize_phone

from .models import QueueSession


class QueueSessionCreateForm(forms.ModelForm):
    """Create today's queue session for one active service of one business.

    Business, session_date, status and last_token_number are set server-side;
    only ``service`` and optional ``max_tokens`` are accepted from the user.
    """

    max_tokens = forms.IntegerField(
        required=False,
        min_value=1,
        label="Maximum tokens (optional)",
        widget=forms.NumberInput(attrs={"min": 1, "placeholder": "Leave blank for no limit"}),
    )

    class Meta:
        model = QueueSession
        fields = ["service", "max_tokens"]
        widgets = {
            "service": forms.Select(),
        }

    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.business = business
        if business is not None:
            self.fields["service"].queryset = Service.objects.filter(
                business=business, is_active=True
            ).order_by("name", "pk")
        else:
            self.fields["service"].queryset = Service.objects.none()

    def clean_max_tokens(self):
        value = self.cleaned_data.get("max_tokens")
        if value is None or value == "":
            return None
        if value < 1:
            raise forms.ValidationError("Maximum tokens must be greater than zero.")
        return value


class WalkInRegistrationForm(forms.Form):
    """Collect only customer name and phone for a walk-in ticket."""

    name = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={"maxlength": 150, "placeholder": "Customer name"}),
    )
    phone = forms.CharField(
        max_length=32,
        widget=forms.TextInput(
            attrs={"maxlength": 32, "placeholder": "+1234567890", "inputmode": "tel"}
        ),
    )

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if not name:
            raise forms.ValidationError("Customer name is required.")
        return name

    def clean_phone(self):
        phone = normalize_phone(self.cleaned_data["phone"])
        PHONE_VALIDATOR(phone)
        return phone


class SessionDateFilterForm(forms.Form):
    """Optional GET filter for the session list."""

    date = forms.DateField(
        required=False,
        label="Session date",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
