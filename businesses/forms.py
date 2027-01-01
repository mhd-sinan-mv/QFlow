from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Q

from .models import Business, BusinessMembership, Service
from .permissions import ROLE_MANAGER, ROLE_OWNER, ROLE_STAFF
from .utils import PHONE_VALIDATOR, normalize_phone, validate_logo_image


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


class BusinessSettingsForm(BusinessRegistrationForm):
    """Owner-editable business settings; slug, ownership and memberships are excluded."""

    class Meta(BusinessRegistrationForm.Meta):
        fields = BusinessRegistrationForm.Meta.fields + ["time_zone"]
        widgets = {
            **BusinessRegistrationForm.Meta.widgets,
            "logo": forms.FileInput(),  # no "clear" checkbox; existing logo is preserved
        }
        labels = {
            **BusinessRegistrationForm.Meta.labels,
            "time_zone": "Time zone",
        }

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        if logo is not None:
            validate_logo_image(logo)
        return logo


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


class AddStaffMemberForm(forms.Form):
    """Add an existing QFlow user as an active STAFF member of one business."""

    identifier = forms.CharField(
        label="Username or email",
        max_length=254,
        widget=forms.TextInput(attrs={"placeholder": "username or email@example.com"}),
    )

    def __init__(self, *args, business=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.business = business
        self.selected_user = None

    def clean_identifier(self):
        identifier = self.cleaned_data["identifier"].strip()
        if not identifier:
            raise forms.ValidationError("Enter an existing user's username or email.")

        user_model = get_user_model()
        matches = list(
            user_model.objects.filter(Q(username=identifier) | Q(email__iexact=identifier))[:2]
        )
        if not matches:
            matches = list(user_model.objects.filter(username__iexact=identifier)[:2])

        if not matches:
            raise forms.ValidationError("No QFlow account matches that username or email.")
        if len(matches) > 1:
            raise forms.ValidationError("More than one account matches that identifier. Use an exact username or email.")

        user = matches[0]
        if self.business is not None and BusinessMembership.objects.filter(
            user=user, business=self.business
        ).exists():
            raise forms.ValidationError("This user is already a member of this business.")

        self.selected_user = user
        return identifier


class MemberRoleForm(forms.Form):
    """Change an existing STAFF/MANAGER membership role within one business."""

    ROLE_CHOICES = [
        (ROLE_STAFF, "Staff"),
        (ROLE_MANAGER, "Manager"),
    ]

    role = forms.ChoiceField(
        label="Role",
        choices=ROLE_CHOICES,
        widget=forms.Select(),
    )

    def __init__(self, *args, membership=None, acting_user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.membership = membership
        self.acting_user = acting_user

    def clean_role(self):
        role = self.cleaned_data["role"]
        if role == ROLE_OWNER or role not in {ROLE_STAFF, ROLE_MANAGER}:
            raise forms.ValidationError("Ownership cannot be assigned through staff management.")
        if self.membership is None:
            raise forms.ValidationError("Membership not found.")
        if self.membership.role == ROLE_OWNER:
            raise forms.ValidationError("An owner's role cannot be changed here.")
        if self.acting_user is not None and self.membership.user_id == self.acting_user.pk:
            raise forms.ValidationError("You cannot change your own role.")
        if role == self.membership.role:
            raise forms.ValidationError("The member already has that role.")
        return role
