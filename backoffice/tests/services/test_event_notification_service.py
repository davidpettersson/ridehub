from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from django_fsm import TransitionNotAllowed

from audit.models import AuditEvent
from backoffice.models import Event, EventNotification, Program, Registration
from backoffice.services.event_notification_service import EventNotificationService
from backoffice.services.event_service import EventService
from backoffice.tasks import deliver_event_notifications

LOGGER = 'backoffice.services.event_notification_service'


class BaseEventNotificationTestCase(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.program = Program.objects.create(name='Test Program')
        self.staff_user = User.objects.create_user(username='staff', email='staff@example.com', is_staff=True)
        self.event = self._create_event()
        self.service = EventNotificationService()

    def _create_event(self, name='Sunday Ride'):
        return Event.objects.create(
            program=self.program,
            name=name,
            starts_at=self.now + timedelta(days=2),
            registration_closes_at=self.now + timedelta(days=1),
        )

    def _create_registration(self, number, state=Registration.STATE_CONFIRMED, event=None):
        return Registration.objects.create(
            event=event or self.event,
            name=f'Rider {number}',
            email=f'rider{number}@example.com',
            state=state,
        )

    def _cancel(self):
        return EventService().cancel_event(self.event, 'Bad weather', self.staff_user)

    def _reschedule(self, days=7, notify_registrants=True):
        starts_at = self.now + timedelta(days=days)
        return EventService().reschedule_event(
            self.event,
            starts_at=starts_at,
            ends_at=None,
            registration_closes_at=starts_at,
            reason='Flooded path',
            actor=self.staff_user,
            notify_registrants=notify_registrants,
        )

    def _fail_for(self, *addresses):
        send = EmailMultiAlternatives.send

        def send_or_fail(message, *args, **kwargs):
            if set(message.to) & set(addresses):
                raise OSError('mail server unavailable')
            return send(message, *args, **kwargs)

        return patch.object(EmailMultiAlternatives, 'send', send_or_fail)

    def _make_due(self):
        EventNotification.objects.filter(sent_at__isnull=True).update(next_attempt_at=timezone.now())

    def _recipients(self):
        return sorted(address for message in mail.outbox for address in message.to)


class CancelEventTests(BaseEventNotificationTestCase):
    @override_settings(WEB_HOST='rides.example.com')
    def test_cancelling_emails_every_confirmed_rider(self):
        # Arrange
        self._create_registration(1)
        self._create_registration(2)
        self._create_registration(3, state=Registration.STATE_WITHDRAWN)
        self._create_registration(4, state=Registration.STATE_UNVERIFIED)

        # Act
        count = self._cancel()

        # Assert
        self.assertEqual(count, 2)
        self.assertEqual(self._recipients(), ['rider1@example.com', 'rider2@example.com'])
        self.assertIn('RIDE CANCELLED Sunday Ride', mail.outbox[0].subject)
        self.assertIn('Bad weather', mail.outbox[0].body)
        self.assertIn('https://rides.example.com/', mail.outbox[0].body)

    def test_cancelling_records_the_change(self):
        # Act
        self._cancel()

        # Assert
        event = Event.objects.get(pk=self.event.pk)
        self.assertEqual(event.state, Event.STATE_CANCELLED)
        self.assertEqual(event.cancellation_reason, 'Bad weather')
        self.assertIsNotNone(event.cancelled_at)
        self.assertEqual(AuditEvent.objects.get(action='cancelled').actor, self.staff_user)

    def test_cancelling_requires_a_reason(self):
        # Act & Assert
        with self.assertRaises(ValueError):
            EventService().cancel_event(self.event, '  ', self.staff_user)
        self.assertEqual(Event.objects.get(pk=self.event.pk).state, Event.STATE_LIVE)

    def test_cancelling_with_an_outdated_copy_does_not_email_riders_again(self):
        # Arrange
        self._create_registration(1)
        outdated = Event.objects.get(pk=self.event.pk)
        self._cancel()

        # Act & Assert
        with self.assertRaises(TransitionNotAllowed):
            EventService().cancel_event(outdated, 'Second try', self.staff_user)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(Event.objects.get(pk=self.event.pk).cancellation_reason, 'Bad weather')

    def test_nothing_changes_when_notifications_cannot_be_recorded(self):
        # Arrange
        self._create_registration(1)

        # Act
        with patch.object(EventNotificationService, 'create_notifications', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self._cancel()

        # Assert
        self.assertEqual(Event.objects.get(pk=self.event.pk).state, Event.STATE_LIVE)
        self.assertFalse(AuditEvent.objects.filter(action='cancelled').exists())


class DeliveryFailureTests(BaseEventNotificationTestCase):
    def test_one_failure_does_not_stop_the_other_emails(self):
        # Arrange
        for number in range(1, 6):
            self._create_registration(number)

        # Act
        with self._fail_for('rider3@example.com'), self.assertLogs(LOGGER, level='WARNING') as logs:
            self._cancel()

        # Assert
        self.assertEqual(self._recipients(), [f'rider{n}@example.com' for n in (1, 2, 4, 5)])
        self.assertNotIn('rider3@example.com', ''.join(logs.output))

    def test_failed_email_is_retried_once_due(self):
        # Arrange
        self._create_registration(1)
        self._create_registration(2)
        with self._fail_for('rider2@example.com'), self.assertLogs(LOGGER, level='WARNING'):
            self._cancel()

        # Act
        sent_too_early = deliver_event_notifications()
        self._make_due()
        sent_when_due = deliver_event_notifications()

        # Assert
        self.assertEqual(sent_too_early, 0)
        self.assertEqual(sent_when_due, 1)
        self.assertEqual(self._recipients(), ['rider1@example.com', 'rider2@example.com'])

    def test_retry_delays_grow_up_to_six_hours(self):
        # Arrange
        self._create_registration(1)
        delays = []

        # Act
        with self._fail_for('rider1@example.com'), self.assertLogs(LOGGER, level='WARNING'):
            self._cancel()
            for _ in range(8):
                notification = EventNotification.objects.get()
                delays.append(round((notification.next_attempt_at - timezone.now()).total_seconds() / 60))
                self._make_due()
                deliver_event_notifications()

        # Assert
        self.assertEqual(delays, [5, 10, 20, 40, 80, 160, 320, 360])

    def test_giving_up_is_logged_as_an_error(self):
        # Arrange
        self._create_registration(1)

        # Act
        with self._fail_for('rider1@example.com'), self.assertLogs(LOGGER, level='WARNING') as logs:
            self._cancel()
            for _ in range(EventNotification.MAX_ATTEMPTS + 3):
                self._make_due()
                deliver_event_notifications()

        # Assert
        self.assertEqual(EventNotification.objects.get().attempts, EventNotification.MAX_ATTEMPTS)
        self.assertEqual(len(logs.records), EventNotification.MAX_ATTEMPTS)
        self.assertEqual([record.levelname for record in logs.records].count('ERROR'), 1)
        self.assertEqual(logs.records[-1].levelname, 'ERROR')

    def test_emails_are_sent_directly_when_the_queue_is_unavailable(self):
        # Arrange
        self._create_registration(1)

        # Act
        with patch('backoffice.tasks.deliver_event_notifications.delay', side_effect=OSError('no broker')):
            with self.assertLogs(LOGGER, level='ERROR'):
                self._cancel()

        # Assert
        self.assertEqual(self._recipients(), ['rider1@example.com'])

    def test_periodic_run_picks_up_emails_the_queue_lost(self):
        # Arrange
        self._create_registration(1)
        with patch('backoffice.tasks.deliver_event_notifications.delay'):
            self._cancel()
        self.assertEqual(mail.outbox, [])

        # Act
        deliver_event_notifications()

        # Assert
        self.assertEqual(self._recipients(), ['rider1@example.com'])

    def test_delivering_again_does_not_repeat_emails(self):
        # Arrange
        self._create_registration(1)
        self._cancel()

        # Act
        deliver_event_notifications()
        deliver_event_notifications(self.event.id)

        # Assert
        self.assertEqual(len(mail.outbox), 1)

    def test_delivery_for_one_event_leaves_other_events_alone(self):
        # Arrange
        other_event = self._create_event('Other Ride')
        self._create_registration(1, event=other_event)
        self.service.create_notifications(other_event, EventNotification.Kind.RESCHEDULED)

        # Act
        sent = deliver_event_notifications(self.event.id)

        # Assert
        self.assertEqual(sent, 0)
        self.assertEqual(mail.outbox, [])


class SupersededNotificationTests(BaseEventNotificationTestCase):
    def test_cancelling_replaces_unsent_reschedule_emails(self):
        # Arrange
        self._create_registration(1)
        with self._fail_for('rider1@example.com'), self.assertLogs(LOGGER, level='WARNING'):
            self._reschedule()

        # Act
        self._cancel()
        self._make_due()
        deliver_event_notifications()

        # Assert
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('RIDE CANCELLED', mail.outbox[0].subject)

    def test_sent_notifications_are_kept(self):
        # Arrange
        self._create_registration(1)

        # Act
        self._reschedule(days=7)
        self._reschedule(days=8)

        # Assert
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(EventNotification.objects.filter(sent_at__isnull=False).count(), 2)

    def test_rider_who_withdrew_is_not_emailed(self):
        # Arrange
        registration = self._create_registration(1)
        with patch('backoffice.tasks.deliver_event_notifications.delay'):
            self._reschedule()
        registration.withdraw()
        registration.save()

        # Act
        deliver_event_notifications()

        # Assert
        self.assertEqual(mail.outbox, [])

    def test_rescheduling_without_notifying_sends_nothing(self):
        # Arrange
        self._create_registration(1)

        # Act
        count = self._reschedule(notify_registrants=False)

        # Assert
        self.assertEqual(count, 0)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(EventNotification.objects.exists())


class EventNotificationModelTests(BaseEventNotificationTestCase):
    def test_registration_must_belong_to_the_event(self):
        # Arrange
        registration = self._create_registration(1, event=self._create_event('Other Ride'))
        notification = EventNotification(
            event=self.event, registration=registration, kind=EventNotification.Kind.CANCELLED)

        # Act & Assert
        with self.assertRaises(ValidationError) as context:
            notification.full_clean()
        self.assertIn('registration', context.exception.message_dict)

    def test_rider_has_at_most_one_unsent_notification(self):
        # Arrange
        registration = self._create_registration(1)
        self.service.create_notifications(self.event, EventNotification.Kind.RESCHEDULED)

        # Act & Assert
        with self.assertRaises(IntegrityError), transaction.atomic():
            EventNotification.objects.create(
                event=self.event, registration=registration, kind=EventNotification.Kind.CANCELLED)
