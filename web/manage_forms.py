import re
from datetime import UTC

from django import forms
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.html import strip_tags
from django_prose_editor.widgets import ProseEditorWidget

from backoffice.forms import EventRescheduleForm, validate_duplicate_date
from backoffice.models import Announcement, Event, Program, Ride, Route, SpeedRange
from backoffice.services.event_management_service import PERIOD_PAST, PERIOD_UPCOMING
from backoffice.services.event_service import FIELDS_LOCKED_BY_REGISTRATIONS
from backoffice.services.ride_service import RideService
from backoffice.services.shared_record_service import SHOW_ALL, SHOW_ARCHIVED, SHOW_CURRENT
from web.edit_conflicts import EditConflictMixin

ROUTE_URL = re.compile(r'https://ridewithgps\.com/routes/\d+')
ANNOUNCEMENT_LENGTH = 5000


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
            if not isinstance(field.widget, (ProseEditorWidget, forms.CheckboxSelectMultiple)):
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


class LocalDateTimeField(forms.DateTimeField):
    def to_python(self, value):
        try:
            return super().to_python(value)
        except forms.ValidationError as error:
            if error.code != 'ambiguous_timezone':
                raise
        moment = parse_datetime(value.strip()).replace(tzinfo=timezone.get_current_timezone())
        if timezone.localtime(moment.astimezone(UTC)).replace(tzinfo=None) != moment.replace(tzinfo=None):
            raise forms.ValidationError('This time is skipped that night, because the clocks go forward.')
        return moment


def _local_datetime_field(label: str, **options) -> LocalDateTimeField:
    return LocalDateTimeField(
        label=label,
        widget=forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'),
        input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%dT%H:%M:%S'],
        **options,
    )


class EventForm(EditConflictMixin, BootstrapFormMixin, forms.ModelForm):
    LOCKED_MESSAGE = (
        'Riders registered while you were editing, so nothing was saved and this is locked now. '
        'The end and the closing time are also back to what they were. '
        'Save again to keep your other changes, or reschedule the event.'
    )
    RESET_WITH_LOCKED_FIELDS = ('ends_at', 'registration_closes_at')
    SECTIONS = (
        ('What', ('program', 'name', 'description')),
        ('When', ('starts_at', 'ends_at', 'all_day')),
        ('Where', ('location', 'location_url', 'virtual')),
        ('Registration', (
            'registration_enabled', 'registration_closes_at', 'registration_limit', 'external_registration_url')),
        ('What riders are asked', (
            'ride_leaders_wanted', 'requires_emergency_contact', 'requires_membership',
            'ask_first_time_attendee', 'ask_prospective_member')),
        ('Contact', ('organizer_email',)),
    )

    starts_at = _local_datetime_field('Starts')
    ends_at = _local_datetime_field(
        'Ends', required=False, help_text='Leave blank to assume a one hour event.')
    registration_closes_at = _local_datetime_field(
        'Registration closes', required=False,
        help_text='At or before the start. May be blank if riders register on another website.')

    class Meta:
        model = Event
        fields = (
            'program', 'name', 'description', 'starts_at', 'ends_at', 'all_day', 'location', 'location_url',
            'virtual', 'registration_enabled', 'registration_closes_at', 'registration_limit',
            'external_registration_url', 'ride_leaders_wanted', 'requires_emergency_contact',
            'requires_membership', 'ask_first_time_attendee', 'ask_prospective_member', 'organizer_email',
        )
        labels = {
            'all_day': 'All day or several days',
            'location_url': 'Link to the location',
            'virtual': 'Online event',
            'registration_enabled': 'Take registrations',
            'registration_limit': 'Maximum number of riders',
            'external_registration_url': 'Registration on another website',
            'ride_leaders_wanted': 'Ask who wants to lead',
            'requires_emergency_contact': 'Ask for an emergency contact',
            'requires_membership': 'Ask riders to confirm they are members',
            'ask_first_time_attendee': 'Ask whether this is their first time',
            'ask_prospective_member': 'Ask whether they are not a member yet',
            'organizer_email': 'Organizer email',
        }
        help_texts = {
            'all_day': 'Start and end times are ignored.',
            'location_url': 'For example, a Google Maps link.',
            'virtual': 'Happens on Teams, Zwift or similar.',
            'registration_enabled': '',
            'registration_limit': 'Leave blank for no limit.',
            'external_registration_url': 'Riders are sent there instead of registering here.',
            'ride_leaders_wanted': '',
            'requires_emergency_contact': '',
            'requires_membership': '',
            'ask_first_time_attendee': '',
            'ask_prospective_member': '',
            'organizer_email': 'Riders can write to this address.',
        }

    def __init__(self, *args, has_registrations: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self.has_registrations = has_registrations
        self.fields['program'].queryset = Program.objects.filter(
            Q(archived=False) | Q(pk=self.instance.program_id))
        if has_registrations:
            self.lock_fields(FIELDS_LOCKED_BY_REGISTRATIONS)

    def clean_external_registration_url(self):
        url = self.cleaned_data['external_registration_url']
        if url and self.has_registrations and not self.initial.get('external_registration_url'):
            raise forms.ValidationError(
                'Riders have already registered here, so registration can\'t move to another website. '
                'To stop new registrations, clear “Take registrations”.')
        return url

    @property
    def quick_choices(self) -> dict:
        return {
            'ends_at': [('+60', '1 hour after the start')] + [
                (f'+{int(hours * 60)}', f'{hours:g} hours after the start') for hours in (1.5, 2, 3, 4, 5, 8)],
            'registration_closes_at': [
                ('+0', 'At the start'), ('-60', '1 hour before'), ('-120', '2 hours before'),
                ('-180', '3 hours before'), ('0@12:00', 'Same day at noon'), ('-1@12:00', 'Day before at noon'),
                ('-1@16:00', 'Day before at 4 pm'), ('-1@17:00', 'Day before at 5 pm'),
                ('-1@20:00', 'Day before at 8 pm'), ('-1@21:00', 'Day before at 9 pm')],
        }

    @property
    def sections(self) -> list[tuple]:
        return [(title, [self[name] for name in names]) for title, names in self.SECTIONS]


class RideForm(EditConflictMixin, BootstrapFormMixin, forms.ModelForm):
    speed_ranges = forms.ModelMultipleChoiceField(
        label='Speed ranges',
        queryset=SpeedRange.objects.all(),
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'form-check-input'}),
        help_text='Riders choose one of these when they register.',
        error_messages={'required': 'Choose at least one speed range. Riders need one to register.'},
    )

    class Meta:
        model = Ride
        fields = ('name', 'route', 'speed_ranges', 'description')
        widgets = {'route': forms.Select(attrs={'data-searchable': 'Search routes'})}
        help_texts = {'name': 'For example, “A Ride Long”.'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['route'].queryset = Route.objects.filter(
            Q(archived=False, deleted=False) | Q(pk=self.instance.route_id)).order_by('name')

    def clean_speed_ranges(self):
        speed_ranges = self.cleaned_data['speed_ranges']
        if self.instance.pk:
            missing = RideService().fetch_speed_ranges_in_use(self.instance).exclude(pk__in=speed_ranges)
            if missing:
                names = ', '.join(str(speed_range) for speed_range in missing)
                raise forms.ValidationError(f'Riders have already chosen {names}. Keep it, or move those riders first.')
        return speed_ranges


class RouteFilterForm(forms.Form):
    q = forms.CharField(
        label='Search',
        required=False,
        max_length=100,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Route name', 'type': 'search'}),
    )
    show = forms.ChoiceField(
        label='Show',
        required=False,
        choices=[(SHOW_CURRENT, 'Current'), (SHOW_ARCHIVED, 'Archived'), (SHOW_ALL, 'All')],
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    def get_filters(self) -> dict:
        self.is_valid()
        return {
            'query': self.cleaned_data.get('q') or '',
            'show': self.cleaned_data.get('show') or SHOW_CURRENT,
        }

    @property
    def is_filtered(self) -> bool:
        filters = self.get_filters()
        return bool(filters['query']) or filters['show'] != SHOW_CURRENT


class RouteForm(EditConflictMixin, BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Route
        fields = ('name', 'url', 'distance', 'elevation_gain')
        labels = {'url': 'Ride with GPS link', 'distance': 'Distance in km', 'elevation_gain': 'Elevation gain in m'}
        help_texts = {
            'name': '',
            'url': 'For example, https://ridewithgps.com/routes/12345.',
            'distance': '',
            'elevation_gain': '',
        }

    def clean_url(self):
        url = self.cleaned_data['url']
        if url and self.is_touched('url') and not ROUTE_URL.fullmatch(url):
            raise forms.ValidationError('Enter a link such as https://ridewithgps.com/routes/12345.')
        return url


class AnnouncementForm(EditConflictMixin, BootstrapFormMixin, forms.ModelForm):
    begin_at = _local_datetime_field('Show from')
    end_at = _local_datetime_field('Show until')

    class Meta:
        model = Announcement
        fields = ('title', 'text', 'type', 'audience', 'begin_at', 'end_at')
        labels = {'type': 'Style', 'audience': 'Who sees it'}
        help_texts = {
            'title': 'Shown in bold above the text.',
            'text': 'Keep it short. It appears at the top of the event list.',
            'type': 'A warning gets more attention.',
            'audience': '',
        }

    def clean_text(self):
        text = Announcement._meta.get_field('text').clean(self.cleaned_data['text'], self.instance)
        if not strip_tags(text).replace('&nbsp;', ' ').strip():
            raise forms.ValidationError('Write what people should know.')
        if self.is_touched('text') and len(text) > ANNOUNCEMENT_LENGTH:
            raise forms.ValidationError('This is too long for an announcement. Please shorten it.')
        return text


class ProgramForm(EditConflictMixin, BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Program
        fields = ('name', 'article', 'emoji', 'color', 'description')
        labels = {'article': 'Word before the name'}
        help_texts = {
            'name': '',
            'article': 'As in “a Coffee Club event” or “an OBC Tour event”.',
            'emoji': '',
            'color': 'For example, #0077b6. Used in the calendar.',
            'description': '',
        }
        widgets = {'color': forms.TextInput()}

    def clean_color(self):
        color = self.cleaned_data['color']
        if color and self.is_touched('color') and not re.fullmatch('#[0-9a-fA-F]{6}', color):
            raise forms.ValidationError('Enter a color with six digits, such as #0077b6.')
        return color


class SpeedRangeForm(EditConflictMixin, BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = SpeedRange
        fields = ('lower_limit', 'upper_limit')
        labels = {'lower_limit': 'Lowest speed in km/h', 'upper_limit': 'Highest speed in km/h'}
        help_texts = {'upper_limit': 'Leave blank for “and faster”, such as 30+ km/h.'}
