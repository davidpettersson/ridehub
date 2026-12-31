from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from backoffice.models import Event, EventNotification, Program, Registration


class EventNotificationTests(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name='Test Program')
        self.event = self._create_event('Sunday Ride')
        self.registration = Registration.objects.create(
            event=self.event, name='Rider', email='rider@example.com', state=Registration.STATE_CONFIRMED)

    def _create_event(self, name):
        return Event.objects.create(
            program=self.program, name=name, starts_at=timezone.now() + timedelta(days=2))

    def _create_notification(self, **fields):
        return EventNotification.objects.create(**{
            'event': self.event, 'registration': self.registration,
            'kind': EventNotification.Kind.CANCELLED, **fields})

    def test_new_notification_is_due_and_untried(self):
        # Act
        notification = self._create_notification()

        # Assert
        notification.full_clean()
        self.assertLessEqual(notification.next_attempt_at, timezone.now())
        self.assertEqual(notification.attempts, 0)
        self.assertIsNone(notification.sent_at)

    def test_registration_must_belong_to_the_event(self):
        # Arrange
        notification = EventNotification(
            event=self._create_event('Other Ride'), registration=self.registration,
            kind=EventNotification.Kind.CANCELLED)

        # Act & Assert
        with self.assertRaises(ValidationError) as context:
            notification.full_clean()
        self.assertIn('registration', context.exception.message_dict)

    def test_kind_must_be_known(self):
        # Act & Assert
        with self.assertRaises(ValidationError):
            self._create_notification(kind='postponed').full_clean()

    def test_rider_has_at_most_one_unsent_notification(self):
        # Arrange
        self._create_notification()

        # Act & Assert
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._create_notification(kind=EventNotification.Kind.RESCHEDULED)

    def test_rider_can_have_many_sent_notifications(self):
        # Act
        for _ in range(3):
            self._create_notification(sent_at=timezone.now())

        # Assert
        self.assertEqual(self.registration.event_notifications.count(), 3)
