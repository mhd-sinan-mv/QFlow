from django import forms

from businesses.models import Service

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


class SessionDateFilterForm(forms.Form):
    """Optional GET filter for the session list."""

    date = forms.DateField(
        required=False,
        label="Session date",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
