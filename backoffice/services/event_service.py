import logging
from collections.abc import Collection, Iterable, Mapping
from datetime import date, datetime, timedelta
from typing import Any

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Max, Min, Q, QuerySet
from django.utils import timezone

from audit.services import AuditService
from backoffice.models import Event, EventNotification, Forecast, Registration, Ride
from backoffice.services.event_notification_service import EventNotificationService
from backoffice.services.forecast_service import FORECAST_WINDOW, ForecastService, YOW_LOCATION

logger = logging.getLogger(__name__)

FIELDS_NOT_DUPLICATED = (
    'id',
    'name',
    'state',
    'starts_at',
    'ends_at',
    'registration_closes_at',
    'cancelled_at',
    'cancellation_reason',
    'rescheduled_at',
    'reschedule_reason',
    'previous_starts_at',
    'previous_ends_at',
    'archived_at',
    'archival_reason',
    'legacy',
    'legacy_event_id',
)


FIELDS_LOCKED_BY_REGISTRATIONS = ('program', 'starts_at', 'all_day')

STATE_TRANSITIONS = {
    Event.STATE_LIVE: ('live', 'published'),
    Event.STATE_ANNOUNCED: ('announce', 'announced'),
    Event.STATE_DRAFT: ('draft', 'hidden'),
}


class EventService:
    def __init__(self) -> None:
        self.audit_service = AuditService()
        self.notification_service = EventNotificationService()

    def fetch_events(self, include_archived: bool = False, only_visible: bool = True) -> QuerySet[Event]:
        queryset = Event.objects.select_related('program')

        if not include_archived:
            queryset = queryset.exclude(state=Event.STATE_ARCHIVED)

        if only_visible:
            queryset = queryset.filter(
                state__in=[Event.STATE_ANNOUNCED, Event.STATE_LIVE, Event.STATE_CANCELLED]
            )

        return queryset.order_by('starts_at')

    def _with_listing_stats(self, queryset: QuerySet[Event]) -> QuerySet[Event]:
        active_ride = Q(ride__deleted=False)
        return queryset.annotate(
            annotated_registration_count=Count(
                'registration',
                filter=Q(registration__state=Registration.STATE_CONFIRMED),
                distinct=True,
            ),
            annotated_ride_count=Count('ride', filter=active_ride, distinct=True),
            annotated_min_distance=Min('ride__route__distance', filter=active_ride & Q(ride__route__distance__gt=0)),
            annotated_max_distance=Max('ride__route__distance', filter=active_ride & Q(ride__route__distance__gt=0)),
        )

    def fetch_upcoming_events(self, include_archived: bool = False, only_visible: bool = True,
                              current_date: date | None = None, program_id: int | None = None,
                              query: str | None = None) -> QuerySet[Event]:
        current_date = current_date or timezone.localdate()
        qs = self._with_listing_stats(
            self.fetch_events(include_archived, only_visible)
        ).filter(starts_at__date__gte=current_date)
        if program_id is not None:
            qs = qs.filter(program_id=program_id)
        if query:
            qs = qs.filter(Q(name__icontains=query) | Q(program__name__icontains=query)).distinct()
        return qs

    def fetch_events_between(self, start_date: date, end_date: date,
                             query: str | None = None) -> QuerySet[Event]:
        qs = self._with_listing_stats(self.fetch_events()).filter(
            starts_at__date__gte=start_date,
            starts_at__date__lte=end_date,
        )
        if query:
            qs = qs.filter(Q(name__icontains=query) | Q(program__name__icontains=query)).distinct()
        return qs

    def fetch_events_for_month(self, year: int, month: int, include_archived: bool = False,
                               only_visible: bool = True, program_id: int | None = None,
                               query: str | None = None) -> QuerySet[Event]:
        from datetime import date
        import calendar

        first_day = date(year, month, 1)
        _, last_day_of_month = calendar.monthrange(year, month)
        last_day = date(year, month, last_day_of_month)

        qs = self.fetch_events(include_archived, only_visible).filter(
            starts_at__date__lte=last_day
        ).filter(
            Q(starts_at__date__gte=first_day)
            | Q(all_day=True, ends_at__date__gte=first_day)
        )
        if program_id is not None:
            qs = qs.filter(program_id=program_id)
        if query:
            qs = qs.filter(Q(name__icontains=query) | Q(program__name__icontains=query)).distinct()
        return qs

    def duplicate_event(self, source_event: Event, new_name: str, new_date: date,
                        actor: User | None = None) -> Event:
        day_shift = new_date - timezone.localtime(source_event.starts_at).date()

        new_event = Event(**{
            field.name: getattr(source_event, field.name)
            for field in Event._meta.concrete_fields
            if field.name not in FIELDS_NOT_DUPLICATED
        })
        new_event.name = new_name
        new_event.starts_at = self._shift_days(source_event.starts_at, day_shift)
        new_event.ends_at = self._shift_days(source_event.ends_at, day_shift) if source_event.ends_at else None
        new_event.registration_closes_at = (
            self._shift_days(source_event.registration_closes_at, day_shift)
            if source_event.registration_closes_at else None
        )

        if source_event.state in (Event.STATE_DRAFT, Event.STATE_ANNOUNCED, Event.STATE_LIVE):
            new_event.state = source_event.state
        else:
            new_event.state = Event.STATE_DRAFT

        with transaction.atomic():
            new_event.save()
            self._copy_rides(source_event, new_event)
            if actor:
                self.audit_service.log(actor, 'duplicated', target=new_event)

        return new_event

    @staticmethod
    def _shift_days(moment: datetime, days: timedelta) -> datetime:
        return timezone.make_aware(timezone.localtime(moment).replace(tzinfo=None) + days)

    def has_registrations(self, event: Event) -> bool:
        return event.registration_set.exclude(state=Registration.STATE_WITHDRAWN).exists()

    def create_event(self, values: Mapping[str, Any], actor: User) -> Event:
        event = Event(**values)
        event.state = Event.STATE_DRAFT

        with transaction.atomic():
            event.full_clean()
            event.save()
            self.audit_service.log(actor, 'created', target=event)

        return event

    def update_event(self, event: Event, changes: Mapping[str, object], actor: User) -> None:
        if not changes:
            return

        with transaction.atomic():
            self._lock(event)
            if event.archived:
                raise ValueError('An archived event cannot be changed.')
            if self.has_registrations(event) and set(changes) & set(FIELDS_LOCKED_BY_REGISTRATIONS):
                raise ValueError('Riders have registered, so the program, start and all-day setting are locked.')

            for name, value in changes.items():
                setattr(event, name, value)
            event.full_clean()
            event.save()
            self.audit_service.log(actor, 'updated', target=event, details={'fields': sorted(changes)})

    def change_state(self, event: Event, state: str, actor: User) -> None:
        if state not in STATE_TRANSITIONS:
            raise ValueError(f'An event cannot be changed to {state}.')
        transition_name, action = STATE_TRANSITIONS[state]

        with transaction.atomic():
            self._lock(event)
            getattr(event, transition_name)()
            event.save()
            self.audit_service.log(actor, action, target=event)

    def archive_event(self, event: Event, reason: str, actor: User) -> None:
        reason = reason.strip()
        if not reason:
            raise ValueError('An archival reason is required.')

        with transaction.atomic():
            self._lock(event)
            event.archival_reason = reason
            event.archive()
            event.save()
            self.audit_service.log(actor, 'archived', target=event)

    def cancel_event(self, event: Event, reason: str, actor: User) -> int:
        reason = reason.strip()
        if not reason:
            raise ValueError('A cancellation reason is required.')

        with transaction.atomic():
            self._lock(event)
            event.cancellation_reason = reason
            event.cancel()
            event.save()
            self.audit_service.log(actor, 'cancelled', target=event)
            notification_count = self.notification_service.create_notifications(
                event, EventNotification.Kind.CANCELLED
            )

        self.notification_service.start_delivery(event)
        return notification_count

    def reschedule_event(self, event: Event, starts_at: datetime, ends_at: datetime | None,
                         registration_closes_at: datetime | None, reason: str, actor: User,
                         notify_registrants: bool = True) -> int:
        with transaction.atomic():
            self._lock(event)
            if not event.reschedulable:
                raise ValueError(f'An event in state {event.state} cannot be rescheduled.')

            if self._starts_at_same_minute(event, starts_at):
                raise ValueError('The event already starts at this time.')

            event.previous_starts_at = event.starts_at
            event.previous_ends_at = event.ends_at
            event.starts_at = starts_at
            event.ends_at = ends_at
            event.registration_closes_at = registration_closes_at
            event.reschedule_reason = reason
            event.rescheduled_at = timezone.now()
            event.clean()
            event.save()
            self.audit_service.log(actor, 'rescheduled', target=event)

            if notify_registrants:
                self.notification_service.create_notifications(event, EventNotification.Kind.RESCHEDULED)

            notification_count = self.notification_service.count_unsent(event)

        self.notification_service.start_delivery(event)
        return notification_count

    @staticmethod
    def _starts_at_same_minute(event: Event, starts_at: datetime) -> bool:
        return event.starts_at.replace(second=0, microsecond=0) == starts_at.replace(second=0, microsecond=0)

    @staticmethod
    def _lock(event: Event) -> None:
        Event.objects.select_for_update().get(pk=event.pk)
        event.refresh_from_db()

    def fetch_events_within_forecast_horizon(self) -> QuerySet[Event]:
        now = timezone.now()
        return self.fetch_events().filter(
            virtual=False,
            starts_at__gt=now,
            starts_at__lte=now + FORECAST_WINDOW,
        )

    def fetch_forecast(self, event: Event) -> Forecast | None:
        return self.fetch_forecasts([event]).get(event.id)

    def fetch_forecasts(self, events: Iterable[Event]) -> dict[int, Forecast]:
        windows_by_event_id = self._windows_by_event_id(events)
        forecasts_by_window = ForecastService().get_forecasts_for_windows(windows_by_event_id.values())

        return {
            event_id: forecast
            for event_id, window in windows_by_event_id.items()
            if (forecast := forecasts_by_window[window])
        }

    def refresh_forecasts(self, events: Collection[Event]) -> int:
        windows_by_event_id = self._windows_by_event_id(events)
        skipped = len(events) - len(windows_by_event_id)
        logger.info(
            'Refreshing forecasts for %s events, skipping %s virtual', len(events), skipped
        )

        forecasts_by_window = ForecastService().refresh_forecasts_for_windows(windows_by_event_id.values())

        return len({forecast.pk for forecast in forecasts_by_window.values() if forecast})

    @staticmethod
    def _windows_by_event_id(events: Iterable[Event]) -> dict[int, tuple[datetime, datetime]]:
        return {
            event.id: (event.starts_at, event.starts_at + event.duration)
            for event in events
            if not event.virtual
        }

    def fetch_forecast_history(self, event: Event) -> QuerySet[Forecast]:
        if event.virtual:
            return Forecast.objects.none()
        latitude, longitude = YOW_LOCATION
        return ForecastService().get_forecast_history(
            latitude, longitude, event.starts_at, event.starts_at + event.duration
        )

    def _copy_rides(self, source_event: Event, target_event: Event) -> None:
        for ride in source_event.active_rides:
            new_ride = Ride.objects.create(
                event=target_event,
                name=ride.name,
                description=ride.description,
                route=ride.route,
                ordering=ride.ordering,
            )
            new_ride.speed_ranges.set(ride.speed_ranges.all())
