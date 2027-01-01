from datetime import datetime, timedelta

from colorfield.fields import ColorField
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django_fsm import FSMField, transition
from django_prose_editor.fields import ProseEditorField

PROSE_EDITOR_CONFIG = {
    "extensions": {
        "Bold": True,
        "Italic": True,
        "Link": True,
        "Heading": {"levels": [1, 2, 3]},
        "BulletList": True,
        "OrderedList": True,
        "ListItem": True,
        "Blockquote": True,
        "HorizontalRule": True,
    }
}
from phonenumber_field.modelfields import PhoneNumberField

from backoffice.utils import lower_email


LATEST_DATE = timedelta(days=5 * 366)


def refuse_far_off_dates(instance: models.Model, *fields: str) -> None:
    latest = timezone.now() + LATEST_DATE
    for field in fields:
        moment = getattr(instance, field)
        if moment and moment > latest:
            raise ValidationError({field: 'Enter a date no more than five years from now.'})


class Program(models.Model):
    class Article(models.TextChoices):
        A = 'a', 'a'
        AN = 'an', 'an'

    name = models.CharField(
        max_length=128,
        help_text='Name of the program'
    )

    article = models.CharField(
        max_length=2,
        choices=Article,
        default=Article.A,
        help_text='Indefinite article to use before the program name in sentences (e.g. "a Coffee Club event", "an OBC Tour event").'
    )

    description = models.CharField(
        max_length=256,
        blank=True,
        help_text='Optional description of the program'
    )

    emoji = models.CharField(
        max_length=3,
        blank=True,
        help_text='Optional emoji to make the program name more playful in various settings'
    )

    color = ColorField(
        blank=True,
        help_text='Optional color to associate with the program'
    )

    archived = models.BooleanField(
        default=False,
        help_text='Indicates if this program is archived and not to be used anymore'
    )

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['name']


class EventQuerySet(models.QuerySet['Event']):
    def not_archived(self) -> 'EventQuerySet':
        return self.exclude(state=Event.STATE_ARCHIVED)


class Event(models.Model):
    objects = EventQuerySet.as_manager()

    program = models.ForeignKey(
        Program,
        on_delete=models.PROTECT,
    )

    name = models.CharField(
        max_length=128,
    )

    STATE_DRAFT = 'draft'
    STATE_ANNOUNCED = 'announced'
    STATE_LIVE = 'live'
    STATE_CANCELLED = 'cancelled'
    STATE_ARCHIVED = 'archived'

    STATE_CHOICES = [
        (STATE_DRAFT, 'Draft'),
        (STATE_ANNOUNCED, 'Announced'),
        (STATE_LIVE, 'Live'),
        (STATE_CANCELLED, 'Cancelled'),
        (STATE_ARCHIVED, 'Archived'),
    ]

    state = FSMField(
        default=STATE_LIVE,
        choices=STATE_CHOICES,
        protected=False,
        help_text='Draft: not visible to public. Announced: visible but registration closed. Live: visible with registration open.'
    )

    location = models.CharField(
        max_length=128,
        blank=True,
        help_text='Physical (e.g. "Andrew Haydon Park") or virtual location ("Teams").'
    )

    location_url = models.URLField(
        blank=True,
        verbose_name='Location URL',
        help_text='If provided, users will get a link to the location. Typically, you can place a Google Maps location here.',
    )

    starts_at = models.DateTimeField(
        help_text='Start time of the event',
    )

    ends_at = models.DateTimeField(
        help_text='End time of the event. If left blank, event duration is assumed to be one hour.',
        blank=True,
        null=True,
    )

    registration_closes_at = models.DateTimeField(
        help_text='Closing time of the registration. May be blank if an external registration URL is provided.',
        blank=True,
        null=True,
    )

    external_registration_url = models.URLField(
        blank=True,
        help_text='When an external registration URL is provided, registration will be delegated to the external system',
    )

    registration_limit = models.PositiveIntegerField(
        blank=True,
        null=True,
        help_text='Maximum number of registrations allowed. Blank means no limit. Zero means no registration.'
    )

    description = ProseEditorField(
        config=PROSE_EDITOR_CONFIG,
        sanitize=True,
        help_text='Description of the event to share with members.'
    )

    virtual = models.BooleanField(
        default=False,
        help_text='Mark virtual if it happens online, via Teams, Zwift or other electronic means.'
    )

    ride_leaders_wanted = models.BooleanField(
        default=True,
        help_text='Check if you want to allow members to sign up as ride leaders.'
    )

    requires_emergency_contact = models.BooleanField(
        default=True,
        help_text='Check if you require registrations to provide emergency contact details.'
    )

    requires_membership = models.BooleanField(
        default=True,
        help_text='Check if you want to require users to confirm that they are members.'
    )

    ask_first_time_attendee = models.BooleanField(
        default=False,
        help_text='Check if you want to ask registrants whether this is their first time attending an event from this program.'
    )

    ask_prospective_member = models.BooleanField(
        default=False,
        help_text='Check if you want to ask registrants whether they are not yet an OBC member.'
    )

    registration_enabled = models.BooleanField(default=True)
    all_day = models.BooleanField(
        default=False,
        help_text='Mark as all day if event spans multiple days. Start/end times will be ignored.'
    )

    cancelled_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When the event was cancelled.'
    )

    cancellation_reason = models.TextField(
        blank=True,
        help_text='Reason for cancellation.'
    )

    rescheduled_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When the event was last rescheduled.'
    )

    reschedule_reason = models.TextField(
        blank=True,
        help_text='Reason for the latest reschedule.'
    )

    previous_starts_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Start time of the event before the latest reschedule.'
    )

    previous_ends_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='End time of the event before the latest reschedule.'
    )

    archived_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When the event was archived.'
    )

    archival_reason = models.TextField(
        blank=True,
        help_text='Reason for archival.'
    )

    organizer_email = models.EmailField(
        blank=True,
        help_text='When set, members will be able to reach out to the organizer at this email.'
    )

    legacy = models.BooleanField(
        default=False,
        help_text='Indicates that this is a legacy event imported from WebScorer'
    )

    legacy_event_id = models.CharField(
        max_length=32,
        blank=True,
        help_text='Original WebScorer event ID for legacy imports'
    )

    @property
    def visible(self) -> bool:
        return self.state in (self.STATE_ANNOUNCED, self.STATE_LIVE, self.STATE_CANCELLED)

    @property
    def cancelled(self) -> bool:
        return self.state == self.STATE_CANCELLED

    @property
    def archived(self) -> bool:
        return self.state == self.STATE_ARCHIVED

    @property
    def rescheduled(self) -> bool:
        return self.rescheduled_at is not None

    @property
    def reschedulable(self) -> bool:
        return self.state in (self.STATE_DRAFT, self.STATE_ANNOUNCED, self.STATE_LIVE)

    @property
    def cancellable(self) -> bool:
        return self.state == self.STATE_LIVE

    @property
    def duration(self) -> timedelta:
        if self.ends_at:
            return self.ends_at - self.starts_at
        else:
            return timedelta(hours=1)

    @property
    def active_rides(self) -> 'RideQuerySet':
        return self.ride_set.active()

    @property
    def has_rides(self) -> bool:
        if hasattr(self, 'annotated_ride_count'):
            return self.annotated_ride_count > 0
        return self.active_rides.exists()

    @property
    def ride_count(self) -> int:
        if hasattr(self, 'annotated_ride_count'):
            return self.annotated_ride_count
        return self.active_rides.count()

    @property
    def distance_range(self) -> tuple[int, int] | None:
        if hasattr(self, 'annotated_min_distance'):
            if self.annotated_min_distance is None:
                return None
            return (self.annotated_min_distance, self.annotated_max_distance)
        distances = [
            ride.route.distance
            for ride in self.active_rides.select_related('route')
            if ride.route and ride.route.distance
        ]
        if not distances:
            return None
        return (min(distances), max(distances))

    @property
    def registration_count(self) -> int:
        if hasattr(self, 'annotated_registration_count'):
            return self.annotated_registration_count
        return self.registration_set.filter(state=Registration.STATE_CONFIRMED).count()

    @property
    def capacity_remaining(self) -> int | None:
        if self.registration_limit is None:
            return None
        return max(0, self.registration_limit - self.registration_count)

    @property
    def has_capacity_available(self) -> bool:
        return self.registration_limit is None or self.registration_count < self.registration_limit

    @property
    def registration_open(self) -> bool:
        if not self.registration_enabled:
            return False
        if self.state != self.STATE_LIVE:
            return False
        closes_at = self.registration_closes_at or self.starts_at
        return timezone.now() < closes_at

    @property
    def has_started(self) -> bool:
        return timezone.now() >= self.starts_at

    @property
    def registrations_available(self) -> bool:
        if not self.registration_enabled:
            return False
        reference_time = self.ends_at or self.starts_at
        if reference_time is None:
            return True
        cutoff = reference_time + timedelta(hours=settings.REGISTRATION_VISIBILITY_HOURS)
        return timezone.now() <= cutoff

    @property
    def day_span(self):
        if not self.all_day or not self.ends_at:
            return 1
        start = timezone.localtime(self.starts_at).date()
        end = timezone.localtime(self.ends_at).date()
        return (end - start).days + 1

    def __str__(self):
        return self.name

    def clean(self) -> None:
        super().clean()

        refuse_far_off_dates(self, 'starts_at', 'ends_at')

        if self.all_day and not self.ends_at:
            raise ValidationError({
                'ends_at': 'End date is required for all-day events.'
            })

        if self.starts_at and self.ends_at and not self.all_day:
            if self.ends_at < self.starts_at:
                raise ValidationError({
                    'ends_at': 'End time cannot be before the start time.'
                })

        if self.starts_at and self.ends_at and self.all_day:
            start_date = timezone.localtime(self.starts_at).date()
            end_date = timezone.localtime(self.ends_at).date()
            if end_date < start_date:
                raise ValidationError({
                    'ends_at': 'End date cannot be before the start date.'
                })

        if not self.registration_closes_at and not self.external_registration_url and self.registration_enabled:
            raise ValidationError({
                'registration_closes_at': 'Registration close time is required unless an external registration URL is provided.'
            })

        if self.starts_at and self.registration_closes_at:
            if self.registration_closes_at > self.starts_at:
                raise ValidationError({
                    'registration_closes_at': 'Registration cannot close after the event starts.'
                })

        if self.rescheduled_at and not self.previous_starts_at:
            raise ValidationError({
                'previous_starts_at': 'A rescheduled event must record its previous start time.'
            })

        if self.rescheduled_at and not self.reschedule_reason.strip():
            raise ValidationError({
                'reschedule_reason': 'A rescheduled event must record a reschedule reason.'
            })

    def has_no_confirmed_registrations(self):
        return self.registration_count == 0

    @transition(field=state, source=[STATE_DRAFT, STATE_ANNOUNCED], target=STATE_LIVE)
    def live(self):
        pass

    @transition(field=state, source=[STATE_DRAFT, STATE_LIVE], target=STATE_ANNOUNCED,
                conditions=[has_no_confirmed_registrations])
    def announce(self):
        pass

    @transition(field=state, source=[STATE_ANNOUNCED, STATE_LIVE], target=STATE_DRAFT,
                conditions=[has_no_confirmed_registrations])
    def draft(self):
        pass

    @transition(field=state, source=STATE_LIVE, target=STATE_CANCELLED)
    def cancel(self):
        self.cancelled_at = timezone.now()

    @transition(field=state, source=STATE_CANCELLED, target=STATE_ARCHIVED)
    @transition(field=state, source=[STATE_DRAFT, STATE_ANNOUNCED, STATE_LIVE], target=STATE_ARCHIVED,
                conditions=[has_no_confirmed_registrations])
    def archive(self):
        self.archived_at = timezone.now()


class Route(models.Model):
    name = models.CharField(
        max_length=128,
        help_text='Ride name.'
    )

    url = models.URLField(
        verbose_name="Ride With GPS URL",
        blank=True,
        null=True,
        unique=True,
        help_text='Ride with GPS URL. If this is set, then whenever an import from Ride with GPS happens other fields will be overwritten for this route.'
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        help_text='When this route was last updated.'
    )

    distance = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text='Distance in kilometers.'
    )

    elevation_gain = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text='Elevation gain in meters.'
    )

    last_imported_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When this route was last imported into the backoffice.'
    )

    archived = models.BooleanField(
        default=False,
        help_text='Marked archived in Ride with GPS.'
    )

    deleted = models.BooleanField(
        default=False,
        help_text='No longer present in Ride with GPS feed.'
    )

    def save(self, *args, **kwargs):
        if self.url == '':
            self.url = None
        super().save(*args, **kwargs)

    def ride_with_gps_id(self):
        if not self.url:
            return None
        parts = self.url.split('/')
        return parts[-1] if len(parts) > 0 else None

    def __str__(self):
        return self.name


class ForecastQuerySet(models.QuerySet):
    def with_readings(self):
        return self.filter(hourly__0__isnull=False)


class Forecast(models.Model):
    class Condition(models.TextChoices):
        SUN = 'sun', 'Sun'
        CLOUD = 'cloud', 'Cloud'
        RAIN = 'rain', 'Rain'
        SNOW = 'snow', 'Snow'
        THUNDER = 'thunder', 'Thunder'

    CONDITION_ARIA_LABELS = {
        Condition.SUN: 'sunny',
        Condition.CLOUD: 'cloudy',
        Condition.RAIN: 'rainy',
        Condition.SNOW: 'snowy',
        Condition.THUNDER: 'stormy',
    }

    AQHI_CATEGORY_THRESHOLDS = (
        (3, 'low'),
        (6, 'moderate'),
        (10, 'high'),
    )
    AQHI_VERY_HIGH_LABEL = 'very high'

    HOURLY_READING_KEYS = {'time', 'condition', 'temperature', 'aqhi'}

    latitude = models.DecimalField(
        max_digits=8,
        decimal_places=5,
        help_text='Latitude of the forecast location.'
    )

    longitude = models.DecimalField(
        max_digits=8,
        decimal_places=5,
        help_text='Longitude of the forecast location.'
    )

    start_time = models.DateTimeField(
        help_text='Hour the forecast window starts at, always at the top of the hour.'
    )

    end_time = models.DateTimeField(
        help_text='Last hour included in the forecast window, always at the top of the hour.'
    )

    prepared_at = models.DateTimeField(
        auto_now_add=True,
        help_text='When this forecast was fetched from the weather provider. Forecasts are immutable; newer fetches create new records.'
    )

    hourly = models.JSONField(
        default=list,
        help_text=(
            'Per-hour readings across the forecast window: a list of '
            '{time (ISO 8601, UTC), condition, temperature (Celsius), aqhi} entries. '
            'aqhi is null when air quality data was not yet available for that hour.'
        )
    )

    objects = ForecastQuerySet.as_manager()

    class Meta:
        indexes = [
            models.Index(fields=['latitude', 'longitude', 'start_time', 'end_time'], name='forecast_location_window_idx'),
        ]

    @property
    def has_readings(self) -> bool:
        return isinstance(self.hourly, list) and bool(self.hourly)

    @staticmethod
    def format_aqhi(value: int) -> str:
        return '10+' if value > 10 else str(value)

    @classmethod
    def aqhi_category_for(cls, value: int) -> str:
        for threshold, label in cls.AQHI_CATEGORY_THRESHOLDS:
            if value <= threshold:
                return label
        return cls.AQHI_VERY_HIGH_LABEL

    def clean(self):
        super().clean()

        if self.latitude is not None and not (-90 <= self.latitude <= 90):
            raise ValidationError({
                'latitude': 'Latitude must be between -90 and 90.'
            })

        if self.longitude is not None and not (-180 <= self.longitude <= 180):
            raise ValidationError({
                'longitude': 'Longitude must be between -180 and 180.'
            })

        for field, label in (('start_time', 'Start time'), ('end_time', 'End time')):
            value = getattr(self, field)
            if value and (value.minute or value.second or value.microsecond):
                raise ValidationError({
                    field: f'{label} must be at the top of the hour.'
                })

        if self.start_time and self.end_time and self.end_time < self.start_time:
            raise ValidationError({
                'end_time': 'End time cannot be before the start time.'
            })

        if not self.hourly:
            raise ValidationError({
                'hourly': 'At least one hourly reading is required.'
            })
        else:
            for entry in self.hourly:
                if not isinstance(entry, dict) or not self.HOURLY_READING_KEYS.issubset(entry.keys()):
                    raise ValidationError({
                        'hourly': 'Each hourly reading needs time, condition, temperature, and aqhi.'
                    })
                if entry['condition'] not in self.Condition.values:
                    raise ValidationError({
                        'hourly': f"Unknown condition '{entry['condition']}' in hourly readings."
                    })
                if entry['aqhi'] is not None and not (1 <= entry['aqhi'] <= 11):
                    raise ValidationError({
                        'hourly': 'AQHI in hourly readings must be between 1 and 11, or null when unavailable.'
                    })
                try:
                    entry_time = datetime.fromisoformat(entry['time'])
                except (TypeError, ValueError):
                    raise ValidationError({
                        'hourly': f"Invalid time '{entry.get('time')}' in hourly readings."
                    })
                if entry_time.tzinfo is None:
                    raise ValidationError({
                        'hourly': f"Time '{entry['time']}' in hourly readings must be an absolute time with a UTC offset."
                    })

    def __str__(self):
        return f'({self.latitude}, {self.longitude}) from {self.start_time} to {self.end_time}'


class SpeedRange(models.Model):
    lower_limit = models.IntegerField()
    upper_limit = models.IntegerField(blank=True, null=True)

    @property
    def range(self) -> str:
        if self.upper_limit is None:
            return f"{self.lower_limit}+ km/h"
        else:
            return f"{self.lower_limit}-{self.upper_limit} km/h"

    def __str__(self) -> str:
        return self.range

    def clean(self):
        super().clean()

        if self.lower_limit is None:
            return

        if self.lower_limit < 1:
            raise ValidationError({'lower_limit': 'Enter a speed above zero.'})

        if self.upper_limit is not None and self.upper_limit <= self.lower_limit:
            raise ValidationError({'upper_limit': 'The highest speed must be above the lowest speed.'})

        same = SpeedRange.objects.filter(lower_limit=self.lower_limit, upper_limit=self.upper_limit)
        if same.exclude(pk=self.pk).exists():
            raise ValidationError(f'There already is a speed range {self}.')

    class Meta:
        ordering = ['lower_limit']


class RideQuerySet(models.QuerySet['Ride']):
    def active(self) -> 'RideQuerySet':
        return self.filter(deleted=False)


class Ride(models.Model):
    objects = RideQuerySet.as_manager()

    name = models.CharField(
        max_length=128,
        help_text='Ride name, for example "A Ride Long"'
    )

    description = ProseEditorField(
        config=PROSE_EDITOR_CONFIG,
        sanitize=True,
        blank=True,
    )

    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
    )

    route = models.ForeignKey(
        Route,
        on_delete=models.PROTECT,
    )

    speed_ranges = models.ManyToManyField(
        SpeedRange,
        blank=True,
    )

    ordering = models.PositiveIntegerField(
        default=0,
        blank=False,
        null=False,
    )

    deleted = models.BooleanField(
        default=False,
        db_default=False,
        verbose_name='removed',
        help_text='Riders can no longer see or choose this ride. Existing registrations keep it. '
                  'If every ride is removed, riders register without choosing one.',
    )

    def __str__(self):
        return f'{self.name} (removed)' if self.deleted else self.name

    class Meta:
        ordering = ['ordering']


class UserProfile(models.Model):
    class NameVisibility(models.TextChoices):
        PUBLIC = 'pb', 'Everyone'
        ONLY_USERS = 'ou', 'Only signed-in users'
        ONLY_REQUIRED_USERS = 'rq', 'Only ride leaders and ride administrators'

    class GenderIdentity(models.TextChoices):
        WOMAN = 'wm', 'woman'
        MAN = 'mn', 'man'
        PREFER_NOT_TO_SAY = 'pn', 'prefer not to say'
        SELF_DESCRIBED = 'sd', 'self-described'
        NOT_PROVIDED = 'np', 'not provided'

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='profile',
    )

    phone = PhoneNumberField(
        blank=True
    )

    emergency_contact_name = models.CharField(
        max_length=128,
        blank=True,
    )

    emergency_contact_phone = models.CharField(
        max_length=128,
        blank=True,
    )

    gender_identity = models.CharField(
        max_length=2,
        choices=GenderIdentity,
        default=GenderIdentity.NOT_PROVIDED,
    )

    self_described_gender_identity = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text='Self-described gender identity',
    )

    legacy = models.BooleanField(
        default=False,
        help_text='Indicates that this is a legacy profile imported from WebScorer'
    )

    email_verified = models.BooleanField(
        default=False,
    )

    name_visibility = models.CharField(
        max_length=2,
        choices=NameVisibility,
        default=NameVisibility.PUBLIC,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    def __str__(self):
        return str(self.user)


def current_year():
    return timezone.now().year


class UserMembershipNumber(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    year = models.PositiveIntegerField(default=current_year)
    number = models.CharField(max_length=32)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='membership_numbers')

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.number} ({self.year})"


class Registration(models.Model):
    editable: bool
    withdrawable: bool

    class RideLeaderPreference(models.TextChoices):
        YES = 'y', 'Yes'
        NO = 'n', 'No'
        NOT_APPLICABLE = 'na', 'N/A'

    class FirstTimeAttendee(models.TextChoices):
        YES = 'y', 'Yes'
        NO = 'n', 'No'
        NOT_APPLICABLE = 'na', 'N/A'

    class ProspectiveMember(models.TextChoices):
        YES = 'y', 'Yes'
        NO = 'n', 'No'
        NOT_APPLICABLE = 'na', 'N/A'

    name = models.CharField(
        max_length=128
    )

    first_name = models.CharField(
        max_length=128
    )

    last_name = models.CharField(
        max_length=128
    )

    email = models.EmailField()

    phone = PhoneNumberField(
        blank=True
    )

    event = models.ForeignKey(
        Event,
        on_delete=models.PROTECT
    )

    ride = models.ForeignKey(
        Ride,
        on_delete=models.PROTECT,
        null=True,
        blank=True
    )

    speed_range_preference = models.ForeignKey(
        SpeedRange,
        on_delete=models.PROTECT,
        null=True,
        blank=True
    )

    ride_leader_preference = models.CharField(
        max_length=2,
        choices=RideLeaderPreference,
        default=RideLeaderPreference.NOT_APPLICABLE
    )

    first_time_attendee = models.CharField(
        max_length=2,
        choices=FirstTimeAttendee,
        default=FirstTimeAttendee.NOT_APPLICABLE
    )

    prospective_member = models.CharField(
        max_length=2,
        choices=ProspectiveMember,
        default=ProspectiveMember.NOT_APPLICABLE
    )

    emergency_contact_name = models.CharField(
        max_length=128,
        blank=True
    )

    emergency_contact_phone = models.CharField(
        max_length=128,
        blank=True
    )

    STATE_SUBMITTED = 'submitted'
    STATE_UNVERIFIED = 'unverified'
    STATE_CONFIRMED = 'confirmed'
    STATE_WITHDRAWN = 'withdrawn'

    STATE_CHOICES = [
        (STATE_SUBMITTED, 'Submitted'),
        (STATE_UNVERIFIED, 'Unverified'),
        (STATE_CONFIRMED, 'Confirmed'),
        (STATE_WITHDRAWN, 'Withdrawn'),
    ]

    state = FSMField(
        default=STATE_SUBMITTED,
        choices=STATE_CHOICES,
        protected=True,
        help_text='Current state of the registration in the lifecycle.'
    )

    submitted_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    user = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True
    )

    ip_address = models.GenericIPAddressField(
        null=True,
        blank=True
    )

    user_agent = models.TextField(
        null=True,
        blank=True
    )

    authenticated = models.BooleanField(
        null=True,
        blank=True
    )

    legacy = models.BooleanField(
        default=False,
        help_text='Indicates that this is a legacy registration imported from WebScorer'
    )

    legacy_registration_id = models.CharField(
        max_length=255,
        blank=True,
        help_text='Generated legacy identifier based on event ID, email and registration timestamp'
    )

    @transition(field=state, source=STATE_SUBMITTED, target=STATE_UNVERIFIED)
    def hold_for_verification(self):
        pass

    @transition(field=state, source=[STATE_SUBMITTED, STATE_UNVERIFIED], target=STATE_CONFIRMED)
    def confirm(self):
        self.confirmed_at = timezone.now()

    @property
    def is_ride_leader(self):
        return self.ride_leader_preference == Registration.RideLeaderPreference.YES

    @transition(field=state, source=[STATE_CONFIRMED, STATE_UNVERIFIED], target=STATE_WITHDRAWN)
    def withdraw(self):
        self.withdrawn_at = timezone.now()

    def __str__(self):
        return f"{self.name} for {self.event}"

    class Meta:
        permissions = [('manage_registrations', 'Can manage registrations')]

    def _has_saved_ride(self, ride: 'Ride') -> bool:
        return self.pk is not None and Registration.objects.filter(pk=self.pk, ride=ride).exists()

    def _has_saved_email(self) -> bool:
        return self.pk is not None and Registration.objects.filter(
            pk=self.pk, user=self.user_id, authenticated=True, email__iexact=self.email).exists()

    def _is_email_mismatched(self) -> bool:
        return (
            bool(self.authenticated and self.user_id)
            and lower_email(self.email) != lower_email(self.user.email)
            and not self._has_saved_email()
        )

    def clean(self):
        if self._is_email_mismatched():
            raise ValidationError({
                'email': "Email must match the account email for registrations made while signed in."
            })

        if self.ride and self.ride.event_id != self.event_id:
            raise ValidationError({
                'ride': f"The ride '{self.ride}' does not belong to this event."
            })

        if self.ride and self.ride.deleted and not self._has_saved_ride(self.ride):
            raise ValidationError({
                'ride': f"The ride '{self.ride.name}' was removed. Choose another one."
            })

        if self.event.ask_first_time_attendee:
            if self.first_time_attendee == Registration.FirstTimeAttendee.NOT_APPLICABLE:
                raise ValidationError({
                    'first_time_attendee': "This field is required as the event asks about first-time attendance."
                })

        if self.event.ask_prospective_member:
            if self.prospective_member == Registration.ProspectiveMember.NOT_APPLICABLE:
                raise ValidationError({
                    'prospective_member': "This field is required as the event asks about membership status."
                })

        if not self.event.has_rides:
            return

        if self.ride and self.speed_range_preference:
            if not self.ride.speed_ranges.filter(id=self.speed_range_preference.id).exists():
                raise ValidationError({
                    'speed_range_preference': f"The speed range '{self.speed_range_preference}' is not available for {self.ride}."
                })

        if self.event.requires_emergency_contact:
            if not self.emergency_contact_name or not self.emergency_contact_phone:
                raise ValidationError({
                    'emergency_contact_name': "This field is required as the event requires an emergency contact.",
                    'emergency_contact_phone': "This field is required as the event requires an emergency contact."
                })

        if self.event.ride_leaders_wanted:
            if self.ride_leader_preference == Registration.RideLeaderPreference.NOT_APPLICABLE:
                raise ValidationError({
                    'ride_leader_preference': "This field is required as the event requires a ride leader preference."
                })


class RegistrationSnapshot(models.Model):
    SNAPSHOT_FIELDS = (
        'first_name',
        'last_name',
        'email',
        'phone',
        'ride',
        'speed_range_preference',
        'ride_leader_preference',
        'first_time_attendee',
        'prospective_member',
        'emergency_contact_name',
        'emergency_contact_phone',
    )

    registration = models.ForeignKey(
        Registration,
        on_delete=models.CASCADE,
        related_name='snapshots'
    )

    actor = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='registration_snapshots',
        help_text='Who made the change that superseded this state.'
    )

    changed_fields = models.JSONField(
        help_text='Names of the registration fields that the superseding change altered.'
    )

    superseded_at = models.DateTimeField(
        auto_now_add=True,
        help_text='When this state stopped being current.'
    )

    first_name = models.CharField(
        max_length=128
    )

    last_name = models.CharField(
        max_length=128
    )

    email = models.EmailField()

    phone = PhoneNumberField(
        blank=True
    )

    ride = models.ForeignKey(
        Ride,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='+'
    )

    speed_range_preference = models.ForeignKey(
        SpeedRange,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='+'
    )

    ride_leader_preference = models.CharField(
        max_length=2,
        choices=Registration.RideLeaderPreference,
        default=Registration.RideLeaderPreference.NOT_APPLICABLE
    )

    first_time_attendee = models.CharField(
        max_length=2,
        choices=Registration.FirstTimeAttendee,
        default=Registration.FirstTimeAttendee.NOT_APPLICABLE
    )

    prospective_member = models.CharField(
        max_length=2,
        choices=Registration.ProspectiveMember,
        default=Registration.ProspectiveMember.NOT_APPLICABLE
    )

    emergency_contact_name = models.CharField(
        max_length=128,
        blank=True
    )

    emergency_contact_phone = models.CharField(
        max_length=128,
        blank=True
    )

    class Meta:
        ordering = ['-superseded_at']
        indexes = [
            models.Index(fields=['registration', '-superseded_at']),
        ]

    def __str__(self):
        return f"Registration #{self.registration_id} as it was until {self.superseded_at}"

    def clean(self):
        if not isinstance(self.changed_fields, list) or not self.changed_fields:
            raise ValidationError({
                'changed_fields': "At least one changed field must be recorded."
            })

        unknown = [name for name in self.changed_fields if name not in self.SNAPSHOT_FIELDS]
        if unknown:
            raise ValidationError({
                'changed_fields': f"Unknown registration fields: {', '.join(sorted(unknown))}."
            })


class EventNotification(models.Model):
    class Kind(models.TextChoices):
        CANCELLED = 'cancelled', 'Cancelled'
        RESCHEDULED = 'rescheduled', 'Rescheduled'

    MAX_ATTEMPTS = 30

    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name='notifications',
    )

    registration = models.ForeignKey(
        Registration,
        on_delete=models.CASCADE,
        related_name='event_notifications',
    )

    kind = models.CharField(
        max_length=16,
        choices=Kind,
    )

    previous_starts_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='The start time before the first move the rider has not been told about.'
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    attempts = models.PositiveSmallIntegerField(
        default=0,
        help_text='How many times sending has been tried.'
    )

    next_attempt_at = models.DateTimeField(
        default=timezone.now,
        help_text='When sending is tried next, unless it has already succeeded.'
    )

    sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When the email was handed over to the mail server.'
    )

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['registration'],
                condition=models.Q(sent_at__isnull=True),
                name='one_unsent_notification_per_registration',
            ),
        ]
        indexes = [
            models.Index(
                fields=['next_attempt_at'],
                condition=models.Q(sent_at__isnull=True),
                name='unsent_notification_idx',
            ),
        ]

    def __str__(self):
        return f'{self.get_kind_display()} notification for registration #{self.registration_id}'

    def clean(self):
        super().clean()
        if self.registration_id and self.event_id and self.registration.event_id != self.event_id:
            raise ValidationError({
                'registration': 'The registration must belong to the event.'
            })


class Announcement(models.Model):
    TYPE_INFORMATION = 'i'
    TYPE_WARNING = 'w'

    TYPE_CHOICES = [
        (TYPE_INFORMATION, 'Information'),
        (TYPE_WARNING, 'Warning'),
    ]

    AUDIENCE_EVERYONE = 'e'
    AUDIENCE_SIGNED_IN = 's'
    AUDIENCE_ANONYMOUS = 'a'

    AUDIENCE_CHOICES = [
        (AUDIENCE_EVERYONE, 'Everyone'),
        (AUDIENCE_SIGNED_IN, 'Only signed in'),
        (AUDIENCE_ANONYMOUS, 'Only anonymous'),
    ]

    begin_at = models.DateTimeField(
        help_text='Time when the announcement should begin.',
    )

    end_at = models.DateTimeField(
        help_text='Time when the announcement should end.',
    )

    type = models.CharField(
        max_length=1,
        choices=TYPE_CHOICES,
        default=TYPE_INFORMATION,
        help_text='Type of the announcement. Use warning to get more attention.',
    )

    audience = models.CharField(
        max_length=1,
        choices=AUDIENCE_CHOICES,
        default=AUDIENCE_EVERYONE,
        help_text='Which users should see this announcement.',
    )

    title = models.CharField(
        max_length=128,
        help_text='Name of the announcement. Will precede the body of the announcement.', )

    text = ProseEditorField(
        config=PROSE_EDITOR_CONFIG,
        sanitize=True,
        help_text='Body of the announcement. Keep formatting to a minimum as there is limited space on the page.'
    )

    @property
    def is_active(self) -> bool:
        return self.begin_at <= timezone.now() <= self.end_at

    @property
    def is_over(self) -> bool:
        return self.end_at < timezone.now()

    def __str__(self):
        return self.title

    def clean(self):
        super().clean()
        refuse_far_off_dates(self, 'begin_at', 'end_at')

        if self.begin_at and self.end_at and self.end_at <= self.begin_at:
            raise ValidationError({'end_at': 'The announcement must end after it begins.'})
