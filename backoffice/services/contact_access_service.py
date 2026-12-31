from django.contrib.auth.models import User

from audit.models import AuditEvent
from audit.services import AuditService
from backoffice.models import Event
from backoffice.services.management_access_service import ManagementAccessService

CONTACT_FIELDS = ('email', 'phone', 'emergency_contact_name', 'emergency_contact_phone')
EMAIL_FIELDS = ('email',)

ROLE_RIDE_LEADER = 'ride_leader'
ROLE_STAFF = 'staff'


class ContactAccessService:
    def __init__(self):
        self.audit_service = AuditService()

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
