import logging
from datetime import date, datetime, timedelta

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Max, Min, Q, QuerySet
from django.utils import timezone

from audit.services import AuditService
from backoffice.models import Event, EventNotification, Forecast, Registration, Ride
from backoffice.services.event_notification_service import EventNotificationService
from backoffice.services.forecast_service import FORECAST_WINDOW, ForecastService, YOW_LOCATION

logger = logging.getLogger(__name__)


class EventService:
    def __init__(self):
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
        return queryset.annotate(
            annotated_registration_count=Count(
                'registration',
                filter=Q(registration__state=Registration.STATE_CONFIRMED),
                distinct=True,
            ),
            annotated_ride_count=Count('ride', distinct=True),
            annotated_min_distance=Min('ride__route__distance', filter=Q(ride__route__distance__gt=0)),
            annotated_max_distance=Max('ride__route__distance', filter=Q(ride__route__distance__gt=0)),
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

    def duplicate_event(self, source_event: Event, new_name: str, new_date: date) -> Event:
        date_delta = new_date - source_event.starts_at.date()

        new_starts_at = source_event.starts_at + date_delta
        new_ends_at = source_event.ends_at + date_delta if source_event.ends_at else None
        new_registration_closes_at = (
            source_event.registration_closes_at + date_delta
            if source_event.registration_closes_at
            else None
        )

        if source_event.state in (Event.STATE_DRAFT, Event.STATE_ANNOUNCED, Event.STATE_LIVE):
            new_state = source_event.state
        else:
            new_state = Event.STATE_DRAFT

        new_event = Event.objects.create(
            program=source_event.program,
            name=new_name,
            state=new_state,
            location=source_event.location,
            location_url=source_event.location_url,
            starts_at=new_starts_at,
            ends_at=new_ends_at,
            registration_closes_at=new_registration_closes_at,
            external_registration_url=source_event.external_registration_url,
            registration_limit=source_event.registration_limit,
            description=source_event.description,
            virtual=source_event.virtual,
            ride_leaders_wanted=source_event.ride_leaders_wanted,
            requires_emergency_contact=source_event.requires_emergency_contact,
            requires_membership=source_event.requires_membership,
            ask_first_time_attendee=source_event.ask_first_time_attendee,
            ask_prospective_member=source_event.ask_prospective_member,
            organizer_email=source_event.organizer_email,
        )

        self._copy_rides(source_event, new_event)

        return new_event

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

    def fetch_forecasts(self, events) -> dict:
        windows_by_event_id = self._windows_by_event_id(events)
        forecasts_by_window = ForecastService().get_forecasts_for_windows(windows_by_event_id.values())

        return {
            event_id: forecasts_by_window[window]
            for event_id, window in windows_by_event_id.items()
            if forecasts_by_window[window]
        }

    def refresh_forecasts(self, events) -> int:
        windows_by_event_id = self._windows_by_event_id(events)
        skipped = len(events) - len(windows_by_event_id)
        logger.info(
            'Refreshing forecasts for %s events, skipping %s virtual', len(events), skipped
        )

        forecasts_by_window = ForecastService().refresh_forecasts_for_windows(windows_by_event_id.values())

        return len({forecast.pk for forecast in forecasts_by_window.values() if forecast})

    @staticmethod
    def _windows_by_event_id(events) -> dict:
        return {
            event.id: (event.starts_at, event.starts_at + event.duration)
            for event in events
            if not event.virtual
        }

    def fetch_forecast_history(self, event: Event) -> QuerySet:
        if event.virtual:
            return Forecast.objects.none()
        latitude, longitude = YOW_LOCATION
        return ForecastService().get_forecast_history(
            latitude, longitude, event.starts_at, event.starts_at + event.duration
        )

    def _copy_rides(self, source_event: Event, target_event: Event) -> None:
        for ride in source_event.ride_set.all():
            new_ride = Ride.objects.create(
                event=target_event,
                name=ride.name,
                description=ride.description,
                route=ride.route,
                ordering=ride.ordering,
            )
            new_ride.speed_ranges.set(ride.speed_ranges.all())
