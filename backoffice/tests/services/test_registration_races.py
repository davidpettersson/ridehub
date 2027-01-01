import time
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.signing import TimestampSigner
from django.db import connection
from django.db.models import QuerySet
from django.test import TransactionTestCase
from django.utils import timezone

from backoffice.models import Event, Program, Registration, UserProfile
from backoffice.services.registration_service import (
    VERIFICATION_TOKEN_SALT,
    EventChangedError,
    EventClosedError,
    RegistrationDetail,
    RegistrationResult,
    RegistrationService,
)
from backoffice.services.user_service import UserDetail


class RegistrationRaceTests(TransactionTestCase):
    def setUp(self):
        self.starts_at = timezone.now() + timedelta(days=3)
        self.event = Event.objects.create(
            program=Program.objects.create(name='Sunday Rides'), name='Sunday Ride', starts_at=self.starts_at,
            registration_closes_at=self.starts_at, requires_emergency_contact=False, ride_leaders_wanted=False)
        self.rider = User.objects.create_user(
            username='rider', email='rider@example.com', first_name='Rider', last_name='Example')
        self.staff = User.objects.create_user(username='staff', email='staff@example.com', is_staff=True)
        self.user_detail = UserDetail(
            first_name='Rider', last_name='Example', email='rider@example.com', phone='+16135550100')
        self.registration_detail = RegistrationDetail(
            ride=None, speed_range_preference=None, emergency_contact_name='', emergency_contact_phone='',
            ride_leader_preference=None)
        self.service = RegistrationService()

    def _change_when_locked(self, **changes):
        lock = QuerySet.select_for_update

        def change_then_lock(queryset, *args, **kwargs):
            self.assertTrue(connection.in_atomic_block)
            if queryset.model is Event:
                Event.objects.filter(pk=self.event.pk).update(**changes)
            return lock(queryset, *args, **kwargs)

        return patch.object(QuerySet, 'select_for_update', change_then_lock)

    def _register(self, acting_user=None):
        return self.service.register(
            self.user_detail, self.registration_detail, self.event, acting_user=acting_user)

    def _confirmed(self):
        return Registration.objects.filter(state=Registration.STATE_CONFIRMED).count()

    def _token(self):
        return TimestampSigner(salt=VERIFICATION_TOKEN_SALT).sign(str(Registration.objects.get().id))

    def test_event_that_closes_while_a_rider_signs_up(self):
        for state in ('draft', 'announced', 'cancelled', 'archived'):
            for acting_user in (self.rider, None):
                with self.subTest(state=state, signed_in=acting_user is not None):
                    # Arrange
                    Event.objects.update(state=Event.STATE_LIVE)

                    # Act
                    with self._change_when_locked(state=state):
                        result = self._register(acting_user)

                    # Assert
                    self.assertEqual(result, RegistrationResult.UNAVAILABLE)
                    self.assertFalse(Registration.objects.exists())
                    self.assertEqual(mail.outbox, [])

    def test_event_that_starts_to_require_membership_while_a_rider_signs_up(self):
        # Arrange
        Event.objects.filter(pk=self.event.pk).update(requires_membership=False)
        self.event.refresh_from_db()

        # Act & Assert
        with self._change_when_locked(requires_membership=True), self.assertRaises(EventChangedError):
            self._register()
        self.assertFalse(Registration.objects.exists())

    def test_event_that_closes_while_a_pending_rider_signs_in(self):
        # Arrange
        self._register()
        mail.outbox.clear()

        # Act
        with self._change_when_locked(state=Event.STATE_CANCELLED):
            result = self._register(self.rider)

        # Assert
        self.assertEqual(result, RegistrationResult.UNAVAILABLE)
        self.assertEqual(self._confirmed(), 0)
        self.assertEqual(mail.outbox, [])

    def test_event_that_closes_while_a_link_is_followed(self):
        # Arrange
        self._register()
        mail.outbox.clear()
        cases = [('cancelled', 'cancelled'), ('draft', 'unavailable'), ('announced', 'unavailable'),
                 ('archived', 'not_found')]

        for state, expected in cases:
            with self.subTest(state=state):
                Event.objects.update(state=Event.STATE_LIVE)

                # Act
                with self._change_when_locked(state=state):
                    _, error = self.service.verify_registration(self._token())

                # Assert
                self.assertEqual(error, expected)
                self.assertEqual(self._confirmed(), 0)
                self.assertEqual(mail.outbox, [])

    def test_link_works_after_the_event_opens_again(self):
        # Arrange
        self._register()
        Event.objects.update(state=Event.STATE_DRAFT)
        self.service.verify_registration(self._token())
        Event.objects.update(state=Event.STATE_LIVE)

        # Act
        registration, error = self.service.verify_registration(self._token())

        # Assert
        self.assertIsNone(error)
        self.assertEqual(registration.state, Registration.STATE_CONFIRMED)

    def _fill_event(self):
        Event.objects.update(registration_limit=1)
        return Registration.objects.create(
            event=self.event, name='Early Rider', first_name='Early', last_name='Rider',
            email='early@example.com', state=Registration.STATE_CONFIRMED)

    def test_link_followed_after_the_event_filled_up_is_declined(self):
        # Arrange
        self._register()
        early = self._fill_event()
        late = Registration.objects.get(state=Registration.STATE_UNVERIFIED)
        token = TimestampSigner(salt=VERIFICATION_TOKEN_SALT).sign(str(late.id))
        mail.outbox.clear()

        for age in (0, 86401):
            with self.subTest(age=age):
                # Act
                with patch('django.core.signing.time.time', return_value=time.time() + age):
                    registration, error = self.service.verify_registration(token)

                # Assert
                self.assertEqual((registration, error), (late, 'full'))
                self.assertEqual(
                    list(Registration.objects.filter(state=Registration.STATE_CONFIRMED)), [early])
                self.assertFalse(UserProfile.objects.get(user=late.user).email_verified)
                self.assertEqual(mail.outbox, [])

    def test_event_that_fills_up_while_a_link_is_followed(self):
        # Arrange
        self._register()
        mail.outbox.clear()

        # Act
        with self._change_when_locked(registration_limit=0):
            _, error = self.service.verify_registration(self._token())

        # Assert
        self.assertEqual(error, 'full')
        self.assertEqual(self._confirmed(), 0)
        self.assertEqual(mail.outbox, [])

    def test_a_declined_rider_can_still_confirm_when_a_spot_opens_up(self):
        # Arrange
        self._register()
        token = self._token()
        early = self._fill_event()
        self.service.verify_registration(token)
        self.service.staff_withdraw(early, self.staff)

        # Act
        registration, error = self.service.verify_registration(token)

        # Assert
        self.assertIsNone(error)
        self.assertEqual(registration.state, Registration.STATE_CONFIRMED)

    def test_the_last_spot_can_be_confirmed(self):
        # Arrange
        self._register()
        Event.objects.update(registration_limit=1)

        # Act
        registration, error = self.service.verify_registration(self._token())

        # Assert
        self.assertIsNone(error)
        self.assertEqual(self._confirmed(), 1)

    def _create_registration(self, state, user=None):
        return Registration.objects.create(
            event=self.event, user=user, name='Rider Example', first_name='Rider', last_name='Example',
            email='rider@example.com', phone='+16135550100', state=state)

    def test_sign_up_time_comes_before_the_confirmation_time(self):
        # Arrange
        add_rider = {
            'rider': lambda: self._register(acting_user=self.rider),
            'staff': lambda: self.service.staff_register(
                self.user_detail, self.registration_detail, self.event, self.staff),
        }
        for actor, add in add_rider.items():
            with self.subTest(actor=actor):
                Registration.objects.all().delete()

                # Act
                add()

                # Assert
                registration = Registration.objects.get()
                self.assertLessEqual(registration.submitted_at, registration.confirmed_at)

    def test_a_confirmed_rider_with_a_newer_pending_registration_is_not_confirmed_twice(self):
        # Arrange
        self._create_registration(Registration.STATE_CONFIRMED, self.rider)
        pending = self._create_registration(Registration.STATE_UNVERIFIED, self.rider)

        # Act
        result = self._register(acting_user=self.rider)
        added = self.service.staff_register(self.user_detail, self.registration_detail, self.event, self.staff)

        # Assert
        self.assertEqual(result, RegistrationResult.DUPLICATE)
        self.assertIsNone(added)
        self.assertEqual(Registration.objects.get(pk=pending.pk).state, Registration.STATE_UNVERIFIED)

    def test_the_newest_of_two_pending_registrations_is_confirmed(self):
        # Arrange
        older, newer = (self._create_registration(Registration.STATE_UNVERIFIED, self.rider) for _ in range(2))

        # Act
        self._register(acting_user=self.rider)

        # Assert
        self.assertEqual(
            [Registration.objects.get(pk=registration.pk).state for registration in (older, newer)],
            [Registration.STATE_UNVERIFIED, Registration.STATE_CONFIRMED])

    def test_link_for_a_registration_without_an_account_is_refused(self):
        # Arrange
        registration = self._create_registration(Registration.STATE_UNVERIFIED)
        token = TimestampSigner(salt=VERIFICATION_TOKEN_SALT).sign(str(registration.id))

        # Act
        result = self.service.verify_registration(token)

        # Assert
        self.assertEqual(result, (None, 'not_found'))
        self.assertEqual(Registration.objects.get(pk=registration.pk).state, Registration.STATE_UNVERIFIED)

    def test_event_cancelled_while_staff_add_a_rider(self):
        # Act & Assert
        with self._change_when_locked(state=Event.STATE_CANCELLED), self.assertRaises(EventClosedError):
            self.service.staff_register(self.user_detail, self.registration_detail, self.event, self.staff)
        self.assertFalse(Registration.objects.exists())
        self.assertEqual(mail.outbox, [])

    def test_confirmation_mentions_the_name_the_event_has_now(self):
        # Act
        with self._change_when_locked(name='Monday Ride'):
            self._register(self.rider)

        # Assert
        self.assertEqual([message.subject for message in mail.outbox], ['[OBC] Confirmed for Monday Ride'])

    def test_emails_are_sent_after_the_registration_is_saved_and_the_lock_released(self):
        states = []

        def record(**kwargs):
            self.assertFalse(connection.in_atomic_block)
            states.append(Registration.objects.get().state)

        with patch.object(self.service.email_service, 'send_email', side_effect=record):
            # Act
            self._register()
            self._register(self.rider)
            Registration.objects.all().delete()
            self._register(self.rider)
            Registration.objects.all().delete()
            self._register()
            self.service.verify_registration(self._token())
            Registration.objects.all().delete()
            self.service.staff_register(self.user_detail, self.registration_detail, self.event, self.staff)

        # Assert
        self.assertEqual(
            states, ['unverified', 'confirmed', 'confirmed', 'unverified', 'confirmed', 'confirmed'])

    def test_rider_stays_confirmed_when_the_email_fails(self):
        actions = {
            'signed in': lambda: self._register(self.rider),
            'pending': lambda: self._register(self.rider),
            'link': lambda: self.service.verify_registration(self._token()),
            'staff': lambda: self.service.staff_register(
                self.user_detail, self.registration_detail, self.event, self.staff),
        }
        for name, action in actions.items():
            with self.subTest(name=name):
                # Arrange
                Registration.objects.all().delete()
                if name in ('pending', 'link'):
                    self._register()

                # Act
                with patch.object(self.service.email_service, 'send_email', side_effect=OSError('down')), \
                        self.assertLogs('backoffice.services.registration_service', level='ERROR'):
                    action()

                # Assert
                self.assertEqual(self._confirmed(), 1)
