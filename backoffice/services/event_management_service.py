from dataclasses import dataclass
from datetime import datetime

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.db.models import Count, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone
from django_fsm import can_proceed

from audit.models import AuditEvent
from backoffice.models import Event, Program, Registration, Ride

PERIOD_UPCOMING = 'upcoming'
PERIOD_PAST = 'past'

HISTORY_LABELS = {
    'created': 'Created',
    'updated': 'Edited',
    'deleted': 'Deleted',
    'published': 'Published',
    'announced': 'Announced',
    'hidden': 'Changed to draft',
    'cancelled': 'Cancelled',
    'rescheduled': 'Rescheduled',
    'duplicated': 'Created as a duplicate',
    'archived': 'Archived',
    'restored': 'Brought back',
}


@dataclass(frozen=True)
class EventActions:
    publish: bool
    announce: bool
    hide: bool
    cancel: bool
    reschedule: bool
    archive: bool


@dataclass(frozen=True)
class HistoryEntry:
    happened_at: datetime
    actor: User
    description: str


@dataclass(frozen=True)
class RegistrationCounts:
    confirmed: int
    unverified: int
    withdrawn: int

    @property
    def total(self) -> int:
        return self.confirmed + self.unverified + self.withdrawn


class EventManagementService:
    def fetch_events(self, period: str = PERIOD_UPCOMING, state: str = '', program: Program | None = None,
                     query: str = '') -> QuerySet[Event]:
        today = timezone.localdate()
        current_or_later = Q(starts_at__date__gte=today) | Q(ends_at__date__gte=today)

        events = Event.objects.not_archived().select_related('program').annotate(
            annotated_registration_count=self._count_per_event(
                Registration.objects.filter(state=Registration.STATE_CONFIRMED)
            ),
            annotated_ride_count=self._count_per_event(Ride.objects.active()),
        )

        if period == PERIOD_PAST:
            events = events.exclude(current_or_later).order_by('-starts_at', '-id')
        else:
            events = events.filter(current_or_later).order_by('starts_at', 'id')

        if state:
            events = events.filter(state=state)
        if program:
            events = events.filter(program=program)
        if query:
            events = events.filter(Q(name__icontains=query) | Q(program__name__icontains=query))

        return events

    def fetch_actions(self, event: Event) -> EventActions:
        return EventActions(
            publish=can_proceed(event.live),
            announce=can_proceed(event.announce),
            hide=can_proceed(event.draft),
            cancel=can_proceed(event.cancel),
            reschedule=event.reschedulable,
            archive=can_proceed(event.archive),
        )

    @staticmethod
    def _count_per_event(queryset: QuerySet[Registration] | QuerySet[Ride]) -> Coalesce:
        counts = queryset.filter(event=OuterRef('pk')).order_by().values('event').annotate(total=Count('pk'))
        return Coalesce(Subquery(counts.values('total')), 0)

    def count_registrations(self, event: Event) -> RegistrationCounts:
        return RegistrationCounts(**event.registration_set.aggregate(**{
            state: Count('id', filter=Q(state=state))
            for state in (
                Registration.STATE_CONFIRMED,
                Registration.STATE_UNVERIFIED,
                Registration.STATE_WITHDRAWN,
            )
        }))

    def fetch_history(self, event: Event, limit: int = 20) -> list[HistoryEntry]:
        ride_names = dict(event.ride_set.values_list('id', 'name'))
        event_type = ContentType.objects.get_for_model(Event)
        ride_type = ContentType.objects.get_for_model(Ride)

        audit_events = AuditEvent.objects.filter(
            Q(target_content_type=event_type, target_object_id=event.id)
            | Q(target_content_type=ride_type, target_object_id__in=ride_names)
            | Q(target_content_type=ride_type, details__event_id=event.id),
            action__in=HISTORY_LABELS,
        ).select_related('actor').order_by('-created_at', '-id')[:limit]

        return [
            HistoryEntry(
                happened_at=audit_event.created_at,
                actor=audit_event.actor,
                description=self._describe(audit_event, ride_type, ride_names),
            )
            for audit_event in audit_events
        ]

    @staticmethod
    def _describe(audit_event: AuditEvent, ride_type: ContentType, ride_names: dict[int, str]) -> str:
        label = HISTORY_LABELS[audit_event.action]
        fields = audit_event.details.get('fields')
        if fields:
            labels = {field.name: str(field.verbose_name) for field in Event._meta.fields}
            return f'{label}: {", ".join(labels.get(name, name) for name in fields)}'
        if audit_event.target_content_type_id == ride_type.id:
            ride_id = audit_event.target_object_id
            name = (ride_names.get(ride_id) if ride_id else None) or audit_event.details.get('name')
            return f'{label} ride “{name}”'
        return label
