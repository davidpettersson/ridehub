from collections.abc import Collection, Mapping
from typing import Any

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Max, QuerySet

from audit.services import AuditService
from backoffice.models import Event, Registration, RegistrationSnapshot, Ride, SpeedRange


class RideService:
    def __init__(self) -> None:
        self.audit_service = AuditService()

    def create_ride(self, ride: Ride, speed_ranges: Collection[SpeedRange], actor: User) -> Ride:
        with transaction.atomic():
            self._lock_event(ride)
            ride.ordering = self._next_position(ride.event)
            ride.full_clean()
            ride.save()
            self._set_speed_ranges(ride, speed_ranges)
            self._log(actor, 'created', ride)

        return ride

    def update_ride(self, ride: Ride, changes: Mapping[str, Any], actor: User) -> None:
        if not changes:
            return

        with transaction.atomic():
            current = self._lock(ride, deleted=False)
            for name, value in changes.items():
                if name == 'speed_ranges':
                    self._set_speed_ranges(current, value)
                else:
                    setattr(current, name, value)
            current.full_clean()
            current.save()
            self._log(actor, 'updated', current)

    def remove_ride(self, ride: Ride, actor: User) -> None:
        with transaction.atomic():
            self._lock(ride, deleted=False)
            self._log(actor, 'deleted', ride)
            if self._was_ever_chosen(ride):
                ride.deleted = True
                ride.save(update_fields=['deleted'])
            else:
                ride.delete()

    def restore_ride(self, ride: Ride, actor: User) -> None:
        with transaction.atomic():
            self._lock(ride, deleted=True)
            ride.deleted = False
            ride.ordering = self._next_position(ride.event)
            ride.save(update_fields=['deleted', 'ordering'])
            self._log(actor, 'restored', ride)

    def move_ride(self, ride: Ride, offset: int) -> None:
        with transaction.atomic():
            self._lock(ride, deleted=False)
            rides = list(ride.event.active_rides.order_by('ordering', 'id'))
            position = rides.index(ride)
            target = min(max(position + offset, 0), len(rides) - 1)
            rides.insert(target, rides.pop(position))
            for index, item in enumerate(rides):
                item.ordering = index
            Ride.objects.bulk_update(rides, ['ordering'])

    def is_last_ride(self, ride: Ride) -> bool:
        return not ride.event.active_rides.exclude(pk=ride.pk).exists()

    def _set_speed_ranges(self, ride: Ride, speed_ranges: Collection[SpeedRange]) -> None:
        kept = {speed_range.pk for speed_range in speed_ranges}
        if not kept:
            raise ValueError('A ride needs at least one speed range.')
        if self.fetch_speed_ranges_in_use(ride).exclude(pk__in=kept).exists():
            raise ValueError('A speed range that riders chose cannot be taken away.')
        ride.speed_ranges.set(speed_ranges)

    @staticmethod
    def _was_ever_chosen(ride: Ride) -> bool:
        return ride.registration_set.exists() or RegistrationSnapshot.objects.filter(ride=ride).exists()

    def count_registrations(self, ride: Ride) -> int:
        return ride.registration_set.exclude(state=Registration.STATE_WITHDRAWN).count()

    def fetch_speed_ranges_in_use(self, ride: Ride) -> QuerySet[SpeedRange]:
        chosen = ride.registration_set.exclude(
            state=Registration.STATE_WITHDRAWN
        ).filter(speed_range_preference__isnull=False)
        return ride.speed_ranges.filter(pk__in=chosen.values('speed_range_preference'))

    @staticmethod
    def _next_position(event: Event) -> int:
        last = event.active_rides.aggregate(last=Max('ordering'))['last']
        return 0 if last is None else last + 1

    @staticmethod
    def _lock_event(ride: Ride) -> None:
        if Event.objects.select_for_update().get(pk=ride.event_id).archived:
            raise ValueError('The rides of an archived event cannot be changed.')

    def _lock(self, ride: Ride, deleted: bool) -> Ride:
        self._lock_event(ride)
        current = Ride.objects.select_for_update().filter(pk=ride.pk, deleted=deleted).first()
        if current is None:
            raise ValueError('The ride was removed or brought back in the meantime.')
        return current

    def _log(self, actor: User, action: str, ride: Ride) -> None:
        self.audit_service.log(
            actor, action, target=ride, details={'event_id': ride.event_id, 'name': ride.name})
