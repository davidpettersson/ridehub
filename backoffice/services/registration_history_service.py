from dataclasses import dataclass
from datetime import datetime

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType

from audit.models import AuditEvent
from backoffice.models import Registration, RegistrationSnapshot

STAFF_REGISTERED = 'staff_registered'
STAFF_CONFIRMED = 'staff_confirmed'
WITHDRAWAL_LABELS = {
    'registration_withdrawn': 'Withdrew',
    'staff_withdrew': 'Withdrawn by staff',
}
FIELDS_WITH_VALUES = ('ride', 'speed_range_preference')
FIELDS_WITH_CHOICES = ('ride_leader_preference', 'first_time_attendee', 'prospective_member')
FIELD_LABELS = {'speed_range_preference': 'speed range', 'ride_leader_preference': 'ride leader'}


@dataclass(frozen=True)
class RegistrationHistoryEntry:
    happened_at: datetime
    description: str
    actor: User | None = None


class RegistrationHistoryService:
    def fetch_history(self, registration: Registration) -> list[RegistrationHistoryEntry]:
        entries = [
            *self._describe_sign_up(registration),
            *self._describe_changes(registration),
            *self._describe_withdrawal(registration),
        ]
        return sorted(entries, key=lambda entry: entry.happened_at, reverse=True)

    def _describe_sign_up(self, registration: Registration) -> list[RegistrationHistoryEntry]:
        added = self._fetch_audit_events(registration, [STAFF_REGISTERED]).first()
        if added:
            return [RegistrationHistoryEntry(added.created_at, 'Added by staff', added.actor)]

        if registration.legacy:
            signed_up_at = registration.confirmed_at or registration.submitted_at
            return [RegistrationHistoryEntry(signed_up_at, 'Signed up')]

        entries = [RegistrationHistoryEntry(registration.submitted_at, 'Signed up')]
        confirmed = self._fetch_audit_events(registration, [STAFF_CONFIRMED]).first()
        if confirmed:
            entries.append(RegistrationHistoryEntry(confirmed.created_at, 'Confirmed by staff', confirmed.actor))
        elif registration.confirmed_at:
            entries.append(RegistrationHistoryEntry(registration.confirmed_at, 'Confirmed'))
        return entries

    def _describe_changes(self, registration: Registration) -> list[RegistrationHistoryEntry]:
        snapshots = list(registration.snapshots.select_related(
            'actor', 'ride', 'speed_range_preference').order_by('superseded_at', 'id'))
        return [
            RegistrationHistoryEntry(
                snapshot.superseded_at,
                f'Changed {self.describe_change(snapshot, successor)}',
                snapshot.actor,
            )
            for snapshot, successor in zip(snapshots, [*snapshots[1:], registration])
        ]

    def describe_change(self, before: RegistrationSnapshot, after: RegistrationSnapshot | Registration) -> str:
        return ', '.join(self._describe_field(name, before, after) for name in before.changed_fields)

    def _describe_withdrawal(self, registration: Registration) -> list[RegistrationHistoryEntry]:
        withdrawals = self._fetch_audit_events(registration, WITHDRAWAL_LABELS)
        if withdrawals:
            return [
                RegistrationHistoryEntry(event.created_at, WITHDRAWAL_LABELS[event.action], event.actor)
                for event in withdrawals
            ]
        if registration.withdrawn_at:
            return [RegistrationHistoryEntry(registration.withdrawn_at, 'Withdrawn')]
        return []

    @staticmethod
    def _fetch_audit_events(registration: Registration, actions):
        return AuditEvent.objects.filter(
            target_content_type=ContentType.objects.get_for_model(Registration),
            target_object_id=registration.id,
            action__in=actions,
        ).select_related('actor')

    def _describe_field(self, name: str, before, after) -> str:
        label = FIELD_LABELS.get(name) or name.replace('_', ' ')
        if name not in FIELDS_WITH_VALUES + FIELDS_WITH_CHOICES:
            return label
        return f'{label} from {self._describe_value(before, name)} to {self._describe_value(after, name)}'

    @staticmethod
    def _describe_value(record, name: str) -> str:
        if name in FIELDS_WITH_CHOICES:
            return getattr(record, f'get_{name}_display')().lower()
        value = getattr(record, name)
        return 'none' if value is None else f'“{value}”'
