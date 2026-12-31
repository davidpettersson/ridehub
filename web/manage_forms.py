from django import forms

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
