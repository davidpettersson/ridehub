from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from backoffice.models import Event, Program
from backoffice.services.contact_access_service import ContactAccessService
from backoffice.tests.access import allow_managing_registrations


class ContactAccessServiceTestCase(TestCase):
    def setUp(self):
        self.event = Event.objects.create(
            program=Program.objects.create(name='Test Program'),
            name='Test Event',
            starts_at=timezone.now() + timedelta(days=1),
        )
        self.service = ContactAccessService()

    def _create_user(self, **kwargs) -> User:
        return User.objects.create_user(username='viewer', email='viewer@example.com', **kwargs)

    def test_records_event_and_sorted_registration_ids(self):
        # Arrange
        viewer = self._create_user()

        # Act
        audit_event = self.service.log_contacts_viewed(
            viewer, self.event, 'emergency_contacts_revealed', [3, 1, 2], is_ride_leader=True)

        # Assert
        self.assertEqual(audit_event.actor, viewer)
        self.assertEqual(audit_event.target, self.event)
        self.assertEqual(audit_event.details['registration_ids'], [1, 2, 3])

    def test_records_both_roles_for_staff_ride_leader(self):
        # Arrange
        viewer = allow_managing_registrations(self._create_user(is_staff=True))

        # Act
        audit_event = self.service.log_emails_copied(
            viewer, self.event, 'all_emails_copied', [1], is_ride_leader=True)

        # Assert
        self.assertEqual(audit_event.details['roles'], ['ride_leader', 'staff'])
        self.assertEqual(audit_event.details['fields'], ['email'])

    def test_records_staff_role_only_for_staff_who_do_not_lead(self):
        # Arrange
        viewer = allow_managing_registrations(self._create_user(is_staff=True))

        # Act
        audit_event = self.service.log_contacts_viewed(
            viewer, self.event, 'printable_emergency_contacts_viewed', [1], is_ride_leader=False)

        # Assert
        self.assertEqual(audit_event.details['roles'], ['staff'])
