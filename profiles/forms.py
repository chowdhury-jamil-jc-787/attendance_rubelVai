from django import forms

from .models import Factory


class FactoryForm(forms.ModelForm):
    class Meta:
        model = Factory

        fields = [
            "factory_name",
            "factory_no",
            "factory_status",
        ]

        widgets = {
            "factory_name": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "Enter factory name",
                    "autocomplete": "off",
                }
            ),
            "factory_no": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "Enter factory number",
                    "autocomplete": "off",
                }
            ),
            "factory_status": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),
        }

        labels = {
            "factory_name": "Factory Name",
            "factory_no": "Factory Number",
            "factory_status": "Factory Status",
        }

    def clean_factory_name(self):
        factory_name = str(
            self.cleaned_data.get(
                "factory_name",
                "",
            )
            or ""
        ).strip()

        if not factory_name:
            raise forms.ValidationError(
                "Factory name is required."
            )

        return factory_name

    def clean_factory_no(self):
        factory_no = str(
            self.cleaned_data.get(
                "factory_no",
                "",
            )
            or ""
        ).strip()

        if not factory_no:
            raise forms.ValidationError(
                "Factory number is required."
            )

        return factory_no

    def clean_factory_status(self):
        factory_status = self.cleaned_data.get(
            "factory_status"
        )

        valid_statuses = {
            Factory.STATUS_ACTIVE,
            Factory.STATUS_INACTIVE,
        }

        if factory_status not in valid_statuses:
            raise forms.ValidationError(
                "Please select a valid factory status."
            )

        return factory_status

    def clean(self):
        cleaned_data = super().clean()

        factory_name = cleaned_data.get(
            "factory_name"
        )

        factory_no = cleaned_data.get(
            "factory_no"
        )

        if not factory_name or not factory_no:
            return cleaned_data

        duplicate_factory = (
            Factory.objects
            .filter(
                factory_name__iexact=(
                    factory_name
                ),
                factory_no__iexact=(
                    factory_no
                ),
            )
        )

        if self.instance and self.instance.pk:
            duplicate_factory = (
                duplicate_factory.exclude(
                    pk=self.instance.pk
                )
            )

        if duplicate_factory.exists():
            raise forms.ValidationError(
                "A factory with this name and "
                "factory number already exists."
            )

        return cleaned_data