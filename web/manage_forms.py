from django import forms

from backoffice.forms import EventRescheduleForm, validate_duplicate_date
from backoffice.models import Event, Program
from backoffice.services.event_management_service import PERIOD_PAST, PERIOD_UPCOMING


class EventListFilterForm(forms.Form):
    PERIOD_CHOICES = [
        (PERIOD_UPCOMING, 'Upcoming'),
        (PERIOD_PAST, 'Past'),
    ]
    STATE_CHOICES = [('', 'Any status')] + [
        (value, label) for value, label in Event.STATE_CHOICES if value != Event.STATE_ARCHIVED
    ]

    q = forms.CharField(
        label='Search',
        required=False,
        max_length=100,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Event or program', 'type': 'search'}),
    )
    period = forms.ChoiceField(
        label='When',
        required=False,
        choices=PERIOD_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    state = forms.ChoiceField(
        label='Status',
        required=False,
        choices=STATE_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    program = forms.ModelChoiceField(
        label='Program',
        required=False,
        queryset=Program.objects.all(),
        empty_label='Any program',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    def get_filters(self) -> dict:
        self.is_valid()
        return {
            'query': self.cleaned_data.get('q') or '',
            'period': self.cleaned_data.get('period') or PERIOD_UPCOMING,
            'state': self.cleaned_data.get('state') or '',
            'program': self.cleaned_data.get('program'),
        }

    @property
    def is_filtered(self) -> bool:
        filters = self.get_filters()
        return bool(filters['query'] or filters['state'] or filters['program'])


class BootstrapFormMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault('class', self._css_class(field.widget))

    @staticmethod
    def _css_class(widget: forms.Widget) -> str:
        if isinstance(widget, forms.CheckboxInput):
            return 'form-check-input'
        if isinstance(widget, forms.Select):
            return 'form-select'
        return 'form-control'


class CancelEventForm(BootstrapFormMixin, forms.Form):
    reason = forms.CharField(
        label='Reason for cancelling',
        max_length=2000,
        widget=forms.Textarea(attrs={'rows': 4}),
        help_text='Shown on the event page and included in the email to riders.',
    )


class ArchiveEventForm(BootstrapFormMixin, forms.Form):
    reason = forms.CharField(
        label='Reason for archiving',
        max_length=2000,
        widget=forms.Textarea(attrs={'rows': 4}),
        help_text='Only visible to administrators.',
    )


class DuplicateEventForm(BootstrapFormMixin, forms.Form):
    name = forms.CharField(
        label='Name of the new event',
        max_length=Event._meta.get_field('name').max_length,
    )
    date = forms.DateField(
        label='Date of the new event',
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        validators=[validate_duplicate_date],
        help_text='The time of day stays the same.',
    )


class RescheduleEventForm(BootstrapFormMixin, EventRescheduleForm):
    pass
