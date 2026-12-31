from django.contrib.auth.models import User

from audit.models import AuditEvent
from audit.services import AuditService
from backoffice.models import Event, Registration
from backoffice.services.management_access_service import ManagementAccessService

CONTACT_FIELDS = ('email', 'phone', 'emergency_contact_name', 'emergency_contact_phone')
EMAIL_FIELDS = ('email',)
LISTED_FIELDS = ('email', 'phone')
EMERGENCY_CONTACT_FIELDS = ('emergency_contact_name', 'emergency_contact_phone')

ROLE_RIDE_LEADER = 'ride_leader'
ROLE_STAFF = 'staff'


class ContactAccessService:
    def __init__(self):
        self.audit_service = AuditService()

    def is_ride_leader(self, event_id: int, user) -> bool:
        return user.is_authenticated and Registration.objects.filter(
            event_id=event_id,
            user=user,
            state=Registration.STATE_CONFIRMED,
            ride_leader_preference=Registration.RideLeaderPreference.YES,
        ).exists()

    def log_registrations_listed(self, viewer: User, event: Event, registration_ids: list[int]) -> AuditEvent:
        return self._log(viewer, event, 'registration_management_viewed', registration_ids, LISTED_FIELDS,
                         self.is_ride_leader(event.id, viewer))

    def log_emergency_contacts_shown(self, viewer: User, event: Event, registration_ids: list[int]) -> AuditEvent:
        return self._log(viewer, event, 'emergency_contacts_revealed', registration_ids, EMERGENCY_CONTACT_FIELDS,
                         self.is_ride_leader(event.id, viewer))

    def log_registration_opened(self, viewer: User, registration: Registration) -> AuditEvent:
        return self._log(viewer, registration.event, 'registration_opened', [registration.id], CONTACT_FIELDS,
                         self.is_ride_leader(registration.event_id, viewer))

    def log_contacts_viewed(self, viewer: User, event: Event, action: str,
                            registration_ids: list[int], is_ride_leader: bool) -> AuditEvent:
        return self._log(viewer, event, action, registration_ids, CONTACT_FIELDS, is_ride_leader)

    def log_emails_copied(self, viewer: User, event: Event, action: str,
                          registration_ids: list[int], is_ride_leader: bool) -> AuditEvent:
        return self._log(viewer, event, action, registration_ids, EMAIL_FIELDS, is_ride_leader)

    def _log(self, viewer: User, event: Event, action: str, registration_ids: list[int],
             fields: tuple[str, ...], is_ride_leader: bool) -> AuditEvent:
        return self.audit_service.log(viewer, action, target=event, details={
            'roles': self._roles(viewer, is_ride_leader),
            'fields': list(fields),
            'registration_ids': sorted(registration_ids),
        })

    def _roles(self, viewer: User, is_ride_leader: bool) -> list[str]:
        roles = []
        if is_ride_leader:
            roles.append(ROLE_RIDE_LEADER)
        if ManagementAccessService().can_manage_registrations(viewer):
            roles.append(ROLE_STAFF)
        return roles
