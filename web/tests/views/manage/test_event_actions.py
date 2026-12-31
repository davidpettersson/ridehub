from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from django_fsm import TransitionNotAllowed

from audit.models import AuditEvent
from backoffice.models import Event, EventNotification, Registration
from backoffice.services.event_service import EventService
from web.tests.views.manage.base import BaseManageTestCase

QUEUE = 'backoffice.tasks.deliver_event_notifications.delay'


class BaseEventActionTestCase(BaseManageTestCase):
    def setUp(self):
        super().setUp()
        self.event = self._create_event(ends_at=self.now + timedelta(days=3, hours=2))

    def _url(self, action):
        return reverse(f'manage:event_{action}', args=[self.event.id])

    def _post(self, action, **data):
        return self.client.post(self._url(action), data, follow=True)

    def _stored(self):
        return Event.objects.get(pk=self.event.pk)

    def _detail(self):
        return self.client.get(self._url('detail'))

    def _assert_unchanged(self):
        self.assertEqual(self._stored().state, self.event.state)
        self.assertFalse(AuditEvent.objects.exists())
        self.assertEqual(mail.outbox, [])


class EventStateTests(BaseEventActionTestCase):
    def test_each_state_can_be_chosen(self):
        for state, action in (('draft', 'hidden'), ('announced', 'announced'), ('live', 'published')):
            with self.subTest(state=state):
                # Act
                response = self._post('state', state=state)

                # Assert
                self.assertRedirects(response, self._url('detail'))
                self.assertContains(response, 'alert-success')
                self.assertEqual(self._stored().state, state)
                audit_event = AuditEvent.objects.latest('id')
                self.assertEqual((audit_event.action, audit_event.actor), (action, self.volunteer))

    def test_event_with_registered_riders_stays_published(self):
        # Arrange
        self._create_registration(self.event)

        for state in ('draft', 'announced'):
            with self.subTest(state=state):
                # Act
                response = self._post('state', state=state)

                # Assert
                self.assertContains(response, 'Events with registered riders have to stay published')
                self._assert_unchanged()

    def test_other_states_are_refused(self):
        for state in ('', 'cancelled', 'archived', 'nonsense'):
            with self.subTest(state=state):
                # Act
                response = self._post('state', state=state)

                # Assert
                self.assertContains(response, 'alert-danger')
                self._assert_unchanged()

    def test_opening_the_address_of_a_button_changes_nothing(self):
        for action in ('state', 'notifications_retry'):
            with self.subTest(action=action):
                # Act
                response = self.client.get(self._url(action), {'state': 'draft'})

                # Assert
                self.assertRedirects(response, self._url('detail'))
                self._assert_unchanged()

    def test_repeating_a_change_is_not_an_error(self):
        # Arrange
        self._post('state', state='draft')

        # Act
        response = self._post('state', state='draft')

        # Assert
        self.assertContains(response, 'The event is a draft again.')
        self.assertEqual(AuditEvent.objects.count(), 1)

    def test_draft_page_says_who_can_see_it(self):
        # Arrange
        self._create_registration(self.event, state=Registration.STATE_UNVERIFIED)

        # Act
        response = self._post('state', state='draft')

        # Assert
        self.assertContains(response, 'anyone with the link can see it')
        self.assertContains(response, '1 rider still needs to verify')

    def test_page_offers_only_what_is_possible(self):
        cases = [
            ('draft', False, {'Publish', 'Announce', 'Reschedule', 'Archive'}),
            ('announced', False, {'Publish', 'Change to draft', 'Reschedule', 'Archive'}),
            ('live', False, {'Announce', 'Change to draft', 'Reschedule', 'Cancel event', 'Archive'}),
            ('live', True, {'Reschedule', 'Cancel event'}),
            ('cancelled', True, {'Archive'}),
        ]
        labels = {
            'Publish': 'value="live"', 'Announce': 'value="announced"', 'Change to draft': 'value="draft"',
            'Reschedule': '/reschedule"', 'Cancel event': '/cancel"', 'Archive': '/archive"',
        }
        for state, has_rider, expected in cases:
            with self.subTest(state=state, has_rider=has_rider):
                # Arrange
                self.event = self._create_event(state=state)
                if has_rider:
                    self._create_registration(self.event)

                # Act
                page = self._detail().content.decode()

                # Assert
                self.assertEqual({label for label, marker in labels.items() if marker in page}, expected)
                self.assertIn('/duplicate"', page)


class CancelEventTests(BaseEventActionTestCase):
    def test_page_says_how_many_riders_will_be_told(self):
        # Arrange
        for number in range(3):
            self._create_registration(self.event, number)
        self._create_registration(self.event, 9, state=Registration.STATE_WITHDRAWN)

        # Act
        response = self.client.get(self._url('cancel'))

        # Assert
        self.assertContains(response, '3 registered riders')
        self._assert_unchanged()

    def test_cancels_and_tells_riders(self):
        # Arrange
        self._create_registration(self.event)

        # Act
        response = self._post('cancel', reason='Freezing rain')

        # Assert
        self.assertRedirects(response, self._url('detail'))
        self.assertContains(response, 'The event is cancelled. 1 rider is being notified by email.')
        self.assertContains(response, '1 of 1 rider emailed.')
        self.assertEqual(self._stored().state, Event.STATE_CANCELLED)
        self.assertEqual(self._stored().cancellation_reason, 'Freezing rain')
        self.assertEqual([message.to for message in mail.outbox], [['rider1@example.com']])
        self.assertEqual(AuditEvent.objects.get().actor, self.volunteer)

    def test_reason_is_required(self):
        for reason in ('', '   '):
            with self.subTest(reason=reason):
                # Act
                response = self._post('cancel', reason=reason)

                # Assert
                self.assertContains(response, 'This field is required.')
                self._assert_unchanged()

    def test_only_published_events_can_be_cancelled(self):
        # Arrange
        self.event = self._create_event(state=Event.STATE_DRAFT)

        # Act
        response = self._post('cancel', reason='Snow')

        # Assert
        self.assertContains(response, 'Only published events can be cancelled.')
        self._assert_unchanged()

    def test_cancelling_twice_notifies_once(self):
        # Arrange
        self._create_registration(self.event)
        self._post('cancel', reason='Snow')

        # Act
        response = self._post('cancel', reason='Snow')

        # Assert
        self.assertContains(response, 'The event is cancelled.')
        self.assertEqual(len(mail.outbox), 1)

    def test_page_warns_about_events_that_already_took_place(self):
        # Arrange
        self.event = self._create_event(days=-3)
        self._create_registration(self.event)

        # Act & Assert
        self.assertContains(self.client.get(self._url('cancel')), 'This event already took place.')

    def test_page_says_when_nobody_will_be_emailed(self):
        # Act
        response = self.client.get(self._url('cancel'))

        # Assert
        self.assertContains(response, 'nobody will be emailed')
        self.assertContains(response, '<form method="post"')
        self.assertNotContains(response, 'already took place')

    def test_losing_a_race_shows_a_message(self):
        # Act
        with patch.object(EventService, 'cancel_event', side_effect=TransitionNotAllowed):
            response = self._post('cancel', reason='Snow')

        # Assert
        self.assertContains(response, 'This event was already changed.')


class RescheduleEventTests(BaseEventActionTestCase):
    def _data(self, days=8, **fields):
        starts_at = timezone.localtime(self.now + timedelta(days=days)).strftime('%Y-%m-%dT%H:%M')
        return {
            'starts_at': starts_at, 'registration_closes_at': starts_at, 'reschedule_reason': 'Flooded path',
            'notify_registrants': 'on', **fields}

    def test_page_starts_with_the_current_times_in_local_time(self):
        # Act
        response = self.client.get(self._url('reschedule'))

        # Assert
        for field in ('starts_at', 'ends_at', 'registration_closes_at'):
            with self.subTest(field=field):
                moment = timezone.localtime(getattr(self.event, field)).strftime('%Y-%m-%dT%H:%M')
                self.assertContains(response, f'name="{field}" value="{moment}"')

    def test_every_field_is_saved(self):
        # Arrange
        starts_at = self.now + timedelta(days=8)
        moments = {
            'starts_at': starts_at, 'ends_at': starts_at + timedelta(hours=3),
            'registration_closes_at': starts_at - timedelta(hours=5)}

        # Act
        self._post('reschedule', **self._data(
            **{field: moment.strftime('%Y-%m-%dT%H:%M') for field, moment in moments.items()}))

        # Assert
        stored = self._stored()
        self.assertEqual({field: getattr(stored, field) for field in moments}, moments)
        self.assertEqual(stored.reschedule_reason, 'Flooded path')

    def test_moves_the_event_and_tells_riders(self):
        # Arrange
        self._create_registration(self.event)

        # Act
        response = self._post('reschedule', **self._data())

        # Assert
        self.assertContains(response, 'The event is rescheduled. 1 rider is being notified by email.')
        stored = self._stored()
        self.assertEqual(stored.previous_starts_at, self.event.starts_at)
        self.assertEqual(
            timezone.localtime(stored.starts_at).strftime('%Y-%m-%dT%H:%M'), self._data()['starts_at'])
        self.assertEqual(len(mail.outbox), 1)

    def test_riders_are_not_told_when_the_box_is_cleared(self):
        # Arrange
        self._create_registration(self.event)
        data = self._data()
        del data['notify_registrants']

        # Act
        response = self._post('reschedule', **data)

        # Assert
        self.assertContains(response, 'No emails were sent.')
        self.assertEqual(mail.outbox, [])

    def test_message_mentions_riders_still_waiting_to_hear_about_an_earlier_move(self):
        # Arrange
        self._create_registration(self.event)
        with patch(QUEUE):
            self._post('reschedule', **self._data(days=8))
        data = self._data(days=9)
        del data['notify_registrants']

        # Act
        response = self._post('reschedule', **data)

        # Assert
        self.assertContains(response, 'They were still waiting to hear about an earlier change.')

    def test_invalid_times_are_explained(self):
        cases = [
            (self._data(days=-1), 'cannot start in the past'),
            (self._data(days=3), 'must differ from the current start time'),
            (self._data(starts_at='soon'), 'Enter a valid date/time.'),
            (self._data(reschedule_reason=''), 'This field is required.'),
            (self._data(reschedule_reason='x' * 2001), 'at most 2000 characters'),
            (self._data(starts_at='9999-12-31T23:59'), 'no more than five years from now'),
            (self._data(ends_at='9999-12-31T23:59'), 'no more than five years from now'),
        ]
        for data, message in cases:
            with self.subTest(message=message):
                # Act
                response = self._post('reschedule', **data)

                # Assert
                self.assertContains(response, message)
                self._assert_unchanged()

    def test_cancelled_events_are_refused(self):
        # Arrange
        self.event = self._create_event(state=Event.STATE_CANCELLED)

        # Act
        response = self._post('reschedule', **self._data())

        # Assert
        self.assertContains(response, 'Cancelled events cannot be rescheduled.')
        self._assert_unchanged()

    def test_losing_a_race_shows_a_message(self):
        for error in (ValueError, ValidationError('Changed')):
            with self.subTest(error=error), patch.object(EventService, 'reschedule_event', side_effect=error):
                # Act & Assert
                self.assertContains(self._post('reschedule', **self._data()), 'This event was already changed.')


class DuplicateEventTests(BaseEventActionTestCase):
    def setUp(self):
        super().setUp()
        self.new_date = (timezone.localdate() + timedelta(days=30)).isoformat()

    def test_page_suggests_the_name_and_local_date(self):
        # Act
        response = self.client.get(self._url('duplicate'))

        # Assert
        self.assertContains(response, 'value="Sunday Ride"')
        self.assertContains(response, f'value="{timezone.localtime(self.event.starts_at).date().isoformat()}"')

    def test_creates_a_copy_without_riders_and_opens_it(self):
        # Arrange
        self._create_ride(self.event)
        self._create_registration(self.event)

        # Act
        response = self._post('duplicate', name='Next Ride', date=self.new_date)

        # Assert
        copy = Event.objects.get(name='Next Ride')
        self.assertRedirects(response, reverse('manage:event_detail', args=[copy.id]))
        self.assertContains(response, 'This is the new event. Its status is live.')
        self.assertEqual(timezone.localtime(copy.starts_at).date().isoformat(), self.new_date)
        self.assertEqual(copy.ride_set.count(), 1)
        self.assertEqual(copy.registration_set.count(), 0)
        audit_event = AuditEvent.objects.get(action='duplicated')
        self.assertEqual((audit_event.actor, audit_event.target), (self.volunteer, copy))

    def test_copy_of_a_cancelled_event_is_a_draft(self):
        # Arrange
        self.event = self._create_event(state=Event.STATE_CANCELLED)

        # Act
        response = self._post('duplicate', name='Second try', date=self.new_date)

        # Assert
        self.assertContains(response, 'Its status is draft.')

    def test_name_and_date_are_required(self):
        for data in ({'name': '', 'date': self.new_date}, {'name': 'x' * 200, 'date': self.new_date},
                     {'name': 'Ride', 'date': 'soon'}, {'name': 'Ride', 'date': '0027-01-05'}):
            with self.subTest(data=data):
                # Act
                response = self._post('duplicate', **data)

                # Assert
                self.assertContains(response, 'text-danger small')
                self.assertEqual(Event.objects.count(), 1)


class ArchiveEventTests(BaseEventActionTestCase):
    def test_archives_and_returns_to_the_list(self):
        # Act
        response = self._post('archive', reason='Entered twice')

        # Assert
        self.assertRedirects(response, reverse('manage:event_list'))
        self.assertContains(response, 'Sunday Ride is archived.')
        self.assertEqual(self._stored().state, Event.STATE_ARCHIVED)
        self.assertEqual(self._stored().archival_reason, 'Entered twice')
        self.assertEqual(self._detail().status_code, 404)
        self.assertEqual(AuditEvent.objects.get().actor, self.volunteer)

    def test_reason_is_required(self):
        # Act
        response = self._post('archive', reason=' ')

        # Assert
        self.assertContains(response, 'This field is required.')
        self._assert_unchanged()

    def test_event_with_registered_riders_is_refused(self):
        # Arrange
        self._create_registration(self.event)

        # Act
        response = self._post('archive', reason='Oops')

        # Assert
        self.assertContains(response, 'must be cancelled before they are archived')
        self._assert_unchanged()

    def test_losing_a_race_shows_a_message(self):
        # Act
        with patch.object(EventService, 'archive_event', side_effect=TransitionNotAllowed):
            response = self._post('archive', reason='Oops')

        # Assert
        self.assertContains(response, 'This event was already changed.')

    def test_archived_event_has_no_actions(self):
        # Arrange
        self.event = self._create_event(state=Event.STATE_ARCHIVED)

        # Act & Assert
        for action in ('state', 'cancel', 'reschedule', 'duplicate', 'archive', 'notifications_retry'):
            with self.subTest(action=action):
                self.assertEqual(self._post(action, reason='x').status_code, 404)


class RetryNotificationsTests(BaseEventActionTestCase):
    def setUp(self):
        super().setUp()
        for number in range(3):
            self._create_registration(self.event, number)
        with patch(QUEUE):
            self._post('cancel', reason='Snow')
        notifications = list(EventNotification.objects.order_by('id'))
        EventNotification.objects.filter(pk=notifications[0].pk).update(sent_at=timezone.now())
        EventNotification.objects.filter(pk=notifications[1].pk).update(attempts=EventNotification.MAX_ATTEMPTS)

    def test_page_shows_how_many_were_reached(self):
        # Act
        response = self._detail()

        # Assert
        self.assertContains(response, '1 of 3 riders emailed.')
        self.assertContains(response, '1 still being sent.')
        self.assertContains(response, '1 could not be reached.')
        self.assertNotContains(response, 'Number1')

    def test_riders_who_could_not_be_reached_can_be_retried(self):
        # Arrange
        EventNotification.objects.filter(sent_at__isnull=True).update(attempts=EventNotification.MAX_ATTEMPTS)

        # Act & Assert
        self.assertContains(self._detail(), 'Try again now')

    def test_archive_page_warns_about_riders_who_were_not_told(self):
        # Act & Assert
        self.assertContains(self.client.get(self._url('archive')), "2 riders have not been told")

    def test_retry_reaches_the_rest(self):
        # Act
        response = self._post('notifications_retry')

        # Assert
        self.assertContains(response, '2 riders are being notified by email.')
        self.assertContains(response, '3 of 3 riders emailed.')
        self.assertNotContains(response, 'Try again now')
        self.assertEqual(sorted(message.to[0] for message in mail.outbox), ['rider1@example.com', 'rider2@example.com'])

    def test_retry_with_nothing_left_sends_nothing(self):
        # Arrange
        self._post('notifications_retry')
        mail.outbox.clear()

        # Act
        response = self._post('notifications_retry')

        # Assert
        self.assertContains(response, 'Nobody is left to email')
        self.assertEqual(mail.outbox, [])


class CrossSiteRequestTests(BaseEventActionTestCase):
    def test_every_action_needs_a_csrf_token(self):
        # Arrange
        self.client = self.client_class(enforce_csrf_checks=True)
        self.client.force_login(self.volunteer)

        # Act & Assert
        for action in ('state', 'cancel', 'reschedule', 'duplicate', 'archive', 'notifications_retry'):
            with self.subTest(action=action):
                self.assertEqual(self._post(action, reason='x', state='draft').status_code, 403)
        self._assert_unchanged()
