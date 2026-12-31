from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from audit.models import AuditEvent


class AuditEventAdminTestCase(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser('admin', 'admin@example.com', 'password123')
        self.client.force_login(self.admin_user)

    def test_changelist_shows_role_and_data_viewed(self):
        # Arrange
        AuditEvent.objects.create(actor=self.admin_user, action='all_emails_copied', details={
            'roles': ['ride_leader'], 'fields': ['email', 'phone'], 'registration_ids': [1, 2],
        })

        # Act
        response = self.client.get(reverse('admin:audit_auditevent_changelist'))

        # Assert
        self.assertContains(response, 'ride leader')
        self.assertContains(response, 'email, phone (2 registrations)')

    def test_changelist_handles_events_without_details(self):
        # Arrange
        AuditEvent.objects.create(actor=self.admin_user, action='cancelled')

        # Act
        response = self.client.get(reverse('admin:audit_auditevent_changelist'))

        # Assert
        self.assertEqual(response.status_code, 200)
