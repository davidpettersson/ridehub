from dataclasses import dataclass
from datetime import datetime

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Model, Q, QuerySet
from django.utils import timezone

from audit.services import AuditService
from backoffice.models import Announcement, Event, Program, Registration, RegistrationSnapshot, Route, SpeedRange

EVENT_LOOKUPS = {
    Program: '',
    Route: 'ride__',
    SpeedRange: 'ride__',
}

SHOW_CURRENT = 'current'
SHOW_ARCHIVED = 'archived'
SHOW_ALL = 'all'


@dataclass(frozen=True)
class RecordUsage:
    upcoming_events: int = 0
    events: int = 0
    riders: int = 0


class SharedRecordService:
    def __init__(self):
        self.audit_service = AuditService()

    def create(self, record: Model, actor: User) -> Model:
        with transaction.atomic():
            self._hold_speed_ranges(record)
            record.full_clean()
            record.save()
            self._log(actor, 'created', record)
        return record

    def update(self, record: Model, changes: dict, actor: User) -> None:
        if not changes:
            return

        with transaction.atomic():
            self._hold_speed_ranges(record)
            current = self._lock(record)
            for name, value in changes.items():
                setattr(current, name, value)
            current.full_clean()
            current.save()
            self._log(actor, 'updated', current, {'fields': sorted(changes)})

    def set_archived(self, record: Program | Route, archived: bool, actor: User) -> None:
        with transaction.atomic():
            current = self._lock(record)
            if current.archived == archived:
                return
            current.archived = archived
            current.save()
            self._log(actor, 'archived' if archived else 'restored', current)

    def delete(self, record: Announcement | SpeedRange, actor: User) -> None:
        with transaction.atomic():
            current = self._lock(record)
            if not self.is_deletable(current):
                raise ValueError(f'{current} is in use and cannot be deleted.')
            self._log(actor, 'deleted', current)
            current.delete()

    def is_deletable(self, record: Model) -> bool:
        if isinstance(record, Announcement):
            return True
        if isinstance(record, SpeedRange):
            return not (
                record.ride_set.exists()
                or record.registration_set.exists()
                or RegistrationSnapshot.objects.filter(speed_range_preference=record).exists()
            )
        return False

    def fetch_usage(self, record: Model) -> RecordUsage:
        if type(record) not in EVENT_LOOKUPS:
            return RecordUsage()

        riders = 0
        if isinstance(record, SpeedRange):
            riders = record.registration_set.filter(
                state=Registration.STATE_CONFIRMED,
                event__starts_at__gte=self._start_of_today(),
            ).exclude(event__state__in=[Event.STATE_CANCELLED, Event.STATE_ARCHIVED]).count()

        counted = self._with_upcoming_events(type(record).objects.filter(pk=record.pk)).get()
        return RecordUsage(
            upcoming_events=counted.upcoming_events,
            events=counted.all_events,
            riders=riders,
        )

    def fetch_routes(self, query: str = '', show: str = SHOW_CURRENT) -> QuerySet[Route]:
        routes = Route.objects.all()
        if show == SHOW_CURRENT:
            routes = routes.filter(archived=False, deleted=False)
        elif show == SHOW_ARCHIVED:
            routes = routes.filter(Q(archived=True) | Q(deleted=True))
        if query:
            routes = routes.filter(name__icontains=query)
        return self._with_upcoming_events(routes).order_by('name', 'id')

    def fetch_programs(self) -> QuerySet[Program]:
        return self._with_upcoming_events(Program.objects.all()).order_by('archived', 'name', 'id')

    def fetch_speed_ranges(self) -> QuerySet[SpeedRange]:
        return self._with_upcoming_events(SpeedRange.objects.all()).order_by('lower_limit', 'upper_limit', 'id')

    def fetch_announcements(self) -> QuerySet[Announcement]:
        return Announcement.objects.order_by('-end_at', '-id')

    def _with_upcoming_events(self, records: QuerySet) -> QuerySet:
        lookup = EVENT_LOOKUPS[records.model]
        today = self._start_of_today()
        upcoming = (
            Q(**{f'{lookup}event__starts_at__gte': today}) | Q(**{f'{lookup}event__ends_at__gte': today})
        ) & ~Q(**{f'{lookup}event__state__in': [Event.STATE_CANCELLED, Event.STATE_ARCHIVED]})
        if lookup:
            upcoming &= Q(ride__deleted=False)
        return records.annotate(
            upcoming_events=Count(f'{lookup}event', filter=upcoming, distinct=True),
            all_events=Count(f'{lookup}event', distinct=True),
        )

    @staticmethod
    def _start_of_today() -> datetime:
        return timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)

    @staticmethod
    def _hold_speed_ranges(record: Model) -> None:
        if isinstance(record, SpeedRange):
            list(SpeedRange.objects.select_for_update().order_by('pk'))

    @staticmethod
    def _lock(record: Model) -> Model:
        return type(record).objects.select_for_update().get(pk=record.pk)

    def _log(self, actor: User, action: str, record: Model, details: dict | None = None) -> None:
        self.audit_service.log(actor, action, target=record, details={'name': str(record), **(details or {})})
