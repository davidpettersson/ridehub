from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase

from audit.models import AuditEvent


class AuditEventTestCase(TestCase):
    def test_target_repr_survives_target_deletion(self):
        # Arrange
        actor = User.objects.create(username='staff')
        target = User.objects.create(username='deleteme')
        event = AuditEvent.objects.create(actor=actor, action='updated', target=target,
                                           target_repr=str(target))

        # Act
        target.delete()
        event.refresh_from_db()

        # Assert
        self.assertEqual(event.target_repr, 'deleteme')
        self.assertIsNone(event.target)

    def test_str_includes_actor_action_and_target(self):
        # Arrange
        actor = User.objects.create(username='staff')

        # Act
        event = AuditEvent.objects.create(actor=actor, action='created', target_repr='thing')

        # Assert
        self.assertEqual(str(event), 'staff created thing')

    def test_details_must_be_an_object(self):
        # Arrange
        actor = User.objects.create(username='staff')
        event = AuditEvent(actor=actor, action='viewed', details=['email'])

        # Act / Assert
        with self.assertRaises(ValidationError):
            event.full_clean()
