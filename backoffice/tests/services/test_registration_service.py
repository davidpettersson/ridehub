import datetime
import time
from unittest.mock import patch

from django.core.signing import TimestampSigner
from django.test import TestCase, RequestFactory
from django.contrib.auth.models import User
from django.utils import timezone

from audit.models import AuditEvent
from backoffice.models import Event, Registration, Program, UserProfile, Ride, Route, SpeedRange
from backoffice.services.registration_service import (
    RegistrationService, UserDetail, RegistrationDetail, RegistrationResult,
    VERIFICATION_TOKEN_SALT, mask_name_with_initials, mask_name_with_random_letters,
    mask_name_with_dots,
)
from backoffice.services.request_service import RequestDetail

from django.core import mail
from django.urls import reverse
from django.conf import settings


class FetchCurrentRegistrationsTestCase(TestCase):
    def setUp(self):
        # Arrange: Common setup for most tests
        self.service = RegistrationService()
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='password'
        )
        self.program = Program.objects.create(
            name="Test Program"
        )
        self.test_today_date = timezone.localdate()
        self.noon_time = datetime.time(12, 0, 0) # Store noon_time for re-use
        self.test_today_datetime_noon = timezone.make_aware( # Renamed for clarity
            datetime.datetime.combine(self.test_today_date, self.noon_time)
        )

    def test_fetch_current_registrations(self):
        # Arrange: Specific events and registrations for this test
        past_event = Event.objects.create(
            name="Past Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=2)
        )
        Registration.objects.create( # Past registration, should not be fetched
            user=self.user,
            event=past_event,
            name=self.user.username,
            email=self.user.email
        )
        
        today_event_noon = Event.objects.create(
            name="Today Event (noon)",
            program=self.program,
            starts_at=self.test_today_datetime_noon,
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(hours=1)
        )
        reg_today_noon = Registration.objects.create(
            user=self.user,
            event=today_event_noon,
            name=self.user.username,
            email=self.user.email
        )

        future_event_tomorrow = Event.objects.create(
            name="Future Event 1 (Tomorrow)",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon
        )
        reg_future_tomorrow = Registration.objects.create(
            user=self.user,
            event=future_event_tomorrow,
            name=self.user.username,
            email=self.user.email
        )

        future_event_day_after = Event.objects.create(
            name="Future Event 2 (Day after tomorrow)",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=2),
            registration_closes_at=self.test_today_datetime_noon + datetime.timedelta(days=1)
        )
        reg_future_day_after = Registration.objects.create(
            user=self.user,
            event=future_event_day_after,
            name=self.user.username,
            email=self.user.email
        )

        # Act
        current_registrations = self.service.fetch_current_registrations(self.user)

        # Assert
        self.assertEqual(len(current_registrations), 3)
        self.assertIn(reg_today_noon, current_registrations)
        self.assertIn(reg_future_tomorrow, current_registrations)
        self.assertIn(reg_future_day_after, current_registrations)

        # Assuming the service method returns registrations ordered by event start time
        self.assertEqual(current_registrations[0], reg_today_noon)
        self.assertEqual(current_registrations[1], reg_future_tomorrow)
        self.assertEqual(current_registrations[2], reg_future_day_after)

    def test_fetch_current_registrations_no_registrations(self):
        # Arrange
        new_user_no_regs = User.objects.create_user(
            username='newuser_no_regs',
            email='newuser_no_regs@example.com',
            password='password'
        )
        # No registrations created for this user

        # Act
        current_registrations = self.service.fetch_current_registrations(new_user_no_regs)

        # Assert
        self.assertEqual(len(current_registrations), 0)

    def test_fetch_current_registrations_only_past_registration(self):
        # Arrange
        user_past_reg_only = User.objects.create_user(
            username='user_past_reg_only',
            email='user_past_reg_only@example.com',
            password='password'
        )
        past_event = Event.objects.create(
            name="Only Past Event",
            program=self.program, # Can use self.program from setUp
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=6)
        )
        Registration.objects.create(
            user=user_past_reg_only,
            event=past_event,
            name=user_past_reg_only.username,
            email=user_past_reg_only.email
        )

        # Act
        current_registrations = self.service.fetch_current_registrations(user_past_reg_only)

        # Assert
        self.assertEqual(len(current_registrations), 0)

    def test_fetch_current_registrations_event_earlier_today(self):
        # Arrange
        eight_am_time = datetime.time(8, 0, 0)
        event_starts_earlier_today_datetime = timezone.make_aware(
            datetime.datetime.combine(self.test_today_date, eight_am_time)
        )
        event_today_8am = Event.objects.create(
            name="Today Event (8 AM)",
            program=self.program,
            starts_at=event_starts_earlier_today_datetime,
            registration_closes_at=event_starts_earlier_today_datetime - datetime.timedelta(hours=1)
        )
        reg_today_8am = Registration.objects.create(
            user=self.user, # Using self.user from setUp
            event=event_today_8am,
            name=self.user.username,
            email=self.user.email
        )

        # Also create a noon event for self.user for comprehensive testing
        today_event_noon = Event.objects.create(
            name="Today Event (noon) for 8am test",
            program=self.program,
            starts_at=self.test_today_datetime_noon,
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(hours=1)
        )
        reg_today_noon = Registration.objects.create(
            user=self.user,
            event=today_event_noon,
            name=self.user.username,
            email=self.user.email
        )
        
        # And a future event
        future_event_tomorrow = Event.objects.create(
            name="Future Event for 8am test",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon
        )
        reg_future_tomorrow = Registration.objects.create(
            user=self.user,
            event=future_event_tomorrow,
            name=self.user.username,
            email=self.user.email
        )


        # Act
        current_registrations = self.service.fetch_current_registrations(self.user)
        
        # Assert
        self.assertEqual(len(current_registrations), 3) 
        self.assertIn(reg_today_8am, current_registrations)
        self.assertIn(reg_today_noon, current_registrations)
        self.assertIn(reg_future_tomorrow, current_registrations)
        
        registrations_sorted = sorted(current_registrations, key=lambda r: r.event.starts_at)
        self.assertEqual(registrations_sorted[0], reg_today_8am)
        self.assertEqual(registrations_sorted[1], reg_today_noon)
        self.assertEqual(registrations_sorted[2], reg_future_tomorrow)


    def test_fetch_current_registrations_future_registration_isolated(self):
        # Arrange: User with only one future registration
        user_future_only = User.objects.create_user(
            username='user_future_only',
            email='user_future_only@example.com',
            password='password'
        )
        future_event_specific = Event.objects.create(
            name="Specific Future Event (Isolated)",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=3),
            registration_closes_at=self.test_today_datetime_noon + datetime.timedelta(days=2)
        )
        reg_future_specific = Registration.objects.create(
            user=user_future_only,
            event=future_event_specific,
            name=user_future_only.username,
            email=user_future_only.email
        )

        # Act
        current_registrations = self.service.fetch_current_registrations(user_future_only)

        # Assert
        self.assertEqual(len(current_registrations), 1)
        self.assertIn(reg_future_specific, current_registrations)
        self.assertEqual(current_registrations[0], reg_future_specific)


    def test_fetch_current_registrations_other_user_event_not_shown(self):
        # Arrange: Setup self.user's registrations
        today_event_noon = Event.objects.create(
            name="Today Event (noon) for other user test",
            program=self.program,
            starts_at=self.test_today_datetime_noon,
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(hours=1)
        )
        reg_today_noon_self = Registration.objects.create(
            user=self.user,
            event=today_event_noon,
            name=self.user.username,
            email=self.user.email
        )
        future_event_tomorrow = Event.objects.create(
            name="Future Event (Tomorrow) for other user test",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon
        )
        reg_future_tomorrow_self = Registration.objects.create(
            user=self.user,
            event=future_event_tomorrow,
            name=self.user.username,
            email=self.user.email
        )

        # Arrange: Setup other_user and their registration
        other_user = User.objects.create_user(
            username='otheruser_test',
            email='otheruser_test@example.com',
            password='password'
        )
        event_for_other_user = Event.objects.create(
            name="Other User's Future Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1), 
            registration_closes_at=self.test_today_datetime_noon
        )
        reg_other_user = Registration.objects.create(
            user=other_user,
            event=event_for_other_user,
            name=other_user.username,
            email=other_user.email
        )

        # Act: Fetch registrations for self.user
        current_registrations_for_self_user = self.service.fetch_current_registrations(self.user)
        
        # Assert: Ensure only self.user's registrations are returned
        self.assertEqual(len(current_registrations_for_self_user), 2)
        self.assertIn(reg_today_noon_self, current_registrations_for_self_user)
        self.assertIn(reg_future_tomorrow_self, current_registrations_for_self_user)
        self.assertNotIn(reg_other_user, current_registrations_for_self_user)

        for reg in current_registrations_for_self_user:
            self.assertEqual(reg.user, self.user)

    def test_fetch_current_registrations_excludes_archived_events(self):
        # Arrange
        # Non-archived event and registration (should be included)
        event_not_archived = Event.objects.create(
            name="Current Event Not Archived",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon,
            state=Event.STATE_LIVE
        )
        reg_not_archived = Registration.objects.create(
            user=self.user,
            event=event_not_archived,
            name=self.user.username,
            email=self.user.email
        )

        # Archived event and registration (should be excluded)
        event_archived = Event.objects.create(
            name="Current Event Archived",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=2),
            registration_closes_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            state=Event.STATE_ARCHIVED
        )
        Registration.objects.create(
            user=self.user,
            event=event_archived,
            name=self.user.username,
            email=self.user.email
        )

        # Act
        current_registrations = self.service.fetch_current_registrations(self.user)

        # Assert
        self.assertEqual(len(current_registrations), 1)
        self.assertIn(reg_not_archived, current_registrations)
        self.assertEqual(current_registrations[0], reg_not_archived)

    def test_fetch_current_registrations_gets_latest_for_multiple_on_same_event(self):
        # Arrange
        # Event for which user will have multiple registrations
        multi_reg_event = Event.objects.create(
            name="Event with Multiple Registrations",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon,
            state=Event.STATE_LIVE
        )

        # Older registration for multi_reg_event (created first, lower pk)
        Registration.objects.create(
            user=self.user,
            event=multi_reg_event,
            name=self.user.username,
            email=self.user.email
        )

        # Newer registration for multi_reg_event (created second, higher pk)
        reg_newer_for_multi_event = Registration.objects.create(
            user=self.user,
            event=multi_reg_event,
            name=self.user.username,
            email=self.user.email # Using same email, but different registration pk
        )

        # Another distinct current event and registration, for control
        other_current_event = Event.objects.create(
            name="Another Single Current Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=2),
            registration_closes_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            state=Event.STATE_LIVE
        )
        reg_other_single = Registration.objects.create(
            user=self.user,
            event=other_current_event,
            name=self.user.username,
            email=self.user.email
        )

        # Act
        current_registrations = self.service.fetch_current_registrations(self.user)

        # Assert
        self.assertEqual(len(current_registrations), 2)
        self.assertIn(reg_newer_for_multi_event, current_registrations)
        self.assertIn(reg_other_single, current_registrations)
        
        # Ensure the older registration for multi_reg_event is not present
        registrations_on_multi_event = [reg for reg in current_registrations if reg.event == multi_reg_event]
        self.assertEqual(len(registrations_on_multi_event), 1)
        self.assertEqual(registrations_on_multi_event[0], reg_newer_for_multi_event)

        # Check overall order if desired (assuming event__starts_at ordering)
        # multi_reg_event (days=1) should come before other_current_event (days=2)
        sorted_regs = sorted(list(current_registrations), key=lambda r: r.event.starts_at)
        self.assertEqual(sorted_regs[0], reg_newer_for_multi_event)
        self.assertEqual(sorted_regs[1], reg_other_single)

    def test_fetch_current_registrations_only_confirmed_and_submitted(self):
        # Arrange
        # Create an event
        event = Event.objects.create(
            name="Event for Registration State Test",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon,
            state=Event.STATE_LIVE
        )
        
        # Create a submitted registration
        reg_submitted = Registration.objects.create(
            user=self.user,
            event=event,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        
        # Create a confirmed registration for another event
        event_confirmed = Event.objects.create(
            name="Event for Confirmed Registration",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=2),
            registration_closes_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            state=Event.STATE_LIVE
        )
        reg_confirmed = Registration.objects.create(
            user=self.user,
            event=event_confirmed,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg_confirmed.confirm()
        reg_confirmed.save()
        
        # Create a withdrawn registration that should not be included
        event_withdrawn = Event.objects.create(
            name="Event for Withdrawn Registration",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=3),
            registration_closes_at=self.test_today_datetime_noon + datetime.timedelta(days=2),
            state=Event.STATE_LIVE
        )
        reg_withdrawn = Registration.objects.create(
            user=self.user,
            event=event_withdrawn,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg_withdrawn.confirm()
        reg_withdrawn.withdraw()
        reg_withdrawn.save()

        # Act
        current_registrations = self.service.fetch_current_registrations(self.user)

        # Assert
        self.assertEqual(len(current_registrations), 2)
        self.assertIn(reg_submitted, current_registrations)
        self.assertIn(reg_confirmed, current_registrations)
        self.assertNotIn(reg_withdrawn, current_registrations)
        
        # Verify states - all should be either 'submitted' or 'confirmed'
        for registration in current_registrations:
            self.assertIn(registration.state, [Registration.STATE_SUBMITTED, Registration.STATE_CONFIRMED])

    def test_fetch_current_registrations_multiple_for_same_event_filters_by_state(self):
        # Arrange
        # Create a single event
        event = Event.objects.create(
            name="Event with Multiple Registration States",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon,
            state=Event.STATE_LIVE
        )
        
        # First registration - Submitted (oldest)
        Registration.objects.create(
            user=self.user,
            event=event,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        
        # Second registration - Confirmed (middle)
        reg_confirmed = Registration.objects.create(
            user=self.user,
            event=event,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg_confirmed.confirm()
        reg_confirmed.save()
        
        # Third registration - Withdrawn (newest, but should be excluded)
        reg_withdrawn = Registration.objects.create(
            user=self.user,
            event=event,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg_withdrawn.confirm()
        reg_withdrawn.withdraw()
        reg_withdrawn.save()
        
        # Fourth registration - Confirmed (newest valid state)
        reg_newest = Registration.objects.create(
            user=self.user,
            event=event,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg_newest.confirm()
        reg_newest.save()

        # Act
        current_registrations = self.service.fetch_current_registrations(self.user)

        # Assert
        self.assertEqual(len(current_registrations), 1)
        self.assertIn(reg_newest, current_registrations)
        self.assertNotIn(reg_withdrawn, current_registrations)
        
        # Verify we got the newest valid registration
        registrations_for_event = [reg for reg in current_registrations if reg.event == event]
        self.assertEqual(len(registrations_for_event), 1)
        self.assertEqual(registrations_for_event[0], reg_newest)
        
        # Verify state is valid
        self.assertIn(registrations_for_event[0].state, [Registration.STATE_SUBMITTED, Registration.STATE_CONFIRMED])


class FetchRideCountsTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.user = User.objects.create_user(
            username='counted', email='counted@example.com', password='password'
        )
        self.other_user = User.objects.create_user(
            username='other', email='other@example.com', password='password'
        )
        self.program = Program.objects.create(name="Test Program")
        self.now = timezone.now()

    def _create_event(self, name, offset_days):
        return Event.objects.create(
            name=name,
            program=self.program,
            starts_at=self.now + datetime.timedelta(days=offset_days),
            registration_closes_at=self.now + datetime.timedelta(days=offset_days - 1),
        )

    def _create_confirmed(self, user, event):
        reg = Registration.objects.create(
            user=user, event=event, name=user.username, email=user.email,
            state=Registration.STATE_SUBMITTED,
        )
        reg.confirm()
        reg.save()
        return reg

    def test_counts_confirmed_registrations_across_events(self):
        # Arrange
        for i in range(3):
            self._create_confirmed(self.user, self._create_event(f"Event {i}", i + 1))

        # Act
        result = self.service.fetch_ride_counts([self.user.id])

        # Assert
        self.assertEqual(result, {self.user.id: 3})

    def test_excludes_non_confirmed_registrations(self):
        # Arrange
        confirmed_event = self._create_event("Confirmed", 1)
        self._create_confirmed(self.user, confirmed_event)

        submitted_event = self._create_event("Submitted", 2)
        Registration.objects.create(
            user=self.user, event=submitted_event, name=self.user.username,
            email=self.user.email, state=Registration.STATE_SUBMITTED,
        )

        withdrawn_event = self._create_event("Withdrawn", 3)
        reg_w = Registration.objects.create(
            user=self.user, event=withdrawn_event, name=self.user.username,
            email=self.user.email, state=Registration.STATE_SUBMITTED,
        )
        reg_w.confirm()
        reg_w.withdraw()
        reg_w.save()

        # Act
        result = self.service.fetch_ride_counts([self.user.id])

        # Assert
        self.assertEqual(result, {self.user.id: 1})

    def test_excludes_registrations_for_cancelled_events(self):
        # Arrange
        live_event = self._create_event("Live", 1)
        self._create_confirmed(self.user, live_event)

        cancelled_event = self._create_event("Cancelled", 2)
        self._create_confirmed(self.user, cancelled_event)
        cancelled_event.cancel()
        cancelled_event.save()

        # Act
        result = self.service.fetch_ride_counts([self.user.id])

        # Assert
        self.assertEqual(result, {self.user.id: 1})

    def test_counts_are_per_user(self):
        # Arrange
        event_one = self._create_event("Event One", 1)
        event_two = self._create_event("Event Two", 2)
        self._create_confirmed(self.user, event_one)
        self._create_confirmed(self.user, event_two)
        self._create_confirmed(self.other_user, event_one)

        # Act
        result = self.service.fetch_ride_counts([self.user.id, self.other_user.id])

        # Assert
        self.assertEqual(result, {self.user.id: 2, self.other_user.id: 1})

    def test_user_with_no_confirmed_registrations_absent(self):
        # Act
        result = self.service.fetch_ride_counts([self.user.id])

        # Assert
        self.assertEqual(result, {})


class FetchConfirmedEventIdsTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='password'
        )
        self.other_user = User.objects.create_user(
            username='otheruser',
            email='other@example.com',
            password='password'
        )
        self.program = Program.objects.create(name="Test Program")
        self.test_today_date = timezone.localdate()
        self.noon_time = datetime.time(12, 0, 0)
        self.test_today_datetime_noon = timezone.make_aware(
            datetime.datetime.combine(self.test_today_date, self.noon_time)
        )

    def test_returns_only_confirmed_registrations(self):
        # Arrange
        event_confirmed = Event.objects.create(
            name="Confirmed Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon,
        )
        reg = Registration.objects.create(
            user=self.user, event=event_confirmed,
            name=self.user.username, email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg.confirm()
        reg.save()

        event_submitted = Event.objects.create(
            name="Submitted Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=2),
            registration_closes_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
        )
        Registration.objects.create(
            user=self.user, event=event_submitted,
            name=self.user.username, email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )

        event_withdrawn = Event.objects.create(
            name="Withdrawn Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=3),
            registration_closes_at=self.test_today_datetime_noon + datetime.timedelta(days=2),
        )
        reg_w = Registration.objects.create(
            user=self.user, event=event_withdrawn,
            name=self.user.username, email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg_w.confirm()
        reg_w.withdraw()
        reg_w.save()

        # Act
        result = self.service.fetch_confirmed_event_ids(
            self.user, [event_confirmed.id, event_submitted.id, event_withdrawn.id]
        )

        # Assert
        self.assertEqual(result, {event_confirmed.id})

    def test_returns_only_requested_event_ids(self):
        # Arrange
        event_included = Event.objects.create(
            name="Included Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon,
        )
        reg1 = Registration.objects.create(
            user=self.user, event=event_included,
            name=self.user.username, email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg1.confirm()
        reg1.save()

        event_excluded = Event.objects.create(
            name="Excluded Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=2),
            registration_closes_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
        )
        reg2 = Registration.objects.create(
            user=self.user, event=event_excluded,
            name=self.user.username, email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg2.confirm()
        reg2.save()

        # Act
        result = self.service.fetch_confirmed_event_ids(
            self.user, [event_included.id]
        )

        # Assert
        self.assertEqual(result, {event_included.id})
        self.assertNotIn(event_excluded.id, result)

    def test_returns_only_for_specified_user(self):
        # Arrange
        event = Event.objects.create(
            name="Shared Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon,
        )
        reg_self = Registration.objects.create(
            user=self.user, event=event,
            name=self.user.username, email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg_self.confirm()
        reg_self.save()

        reg_other = Registration.objects.create(
            user=self.other_user, event=event,
            name=self.other_user.username, email=self.other_user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg_other.confirm()
        reg_other.save()

        # Act
        result_self = self.service.fetch_confirmed_event_ids(self.user, [event.id])
        result_other = self.service.fetch_confirmed_event_ids(self.other_user, [event.id])

        # Assert
        self.assertEqual(result_self, {event.id})
        self.assertEqual(result_other, {event.id})

    def test_returns_empty_set_when_no_registrations(self):
        # Arrange
        event = Event.objects.create(
            name="No Registration Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon,
        )

        # Act
        result = self.service.fetch_confirmed_event_ids(self.user, [event.id])

        # Assert
        self.assertEqual(result, set())

    def test_returns_empty_set_for_empty_event_ids(self):
        # Act
        result = self.service.fetch_confirmed_event_ids(self.user, [])

        # Assert
        self.assertEqual(result, set())


class RegistrationServiceEmailTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='testuser_email', email='test_email@example.com', password='password')
        self.user.profile.phone = "+16135552222"
        self.user.profile.email_verified = True
        self.user.profile.save()
        self.program = Program.objects.create(name="Email Test Program")
        self.event = Event.objects.create(
            program=self.program,
            name="Email Test Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            ride_leaders_wanted=True,
            requires_emergency_contact=True # Assuming this is needed for RegistrationDetail
        )
        self.service = RegistrationService()
        mail.outbox = []

    def test_confirmation_email_links_for_regular_user(self):
        # Arrange
        user_detail = UserDetail(first_name="Test", last_name="User", email=self.user.email, phone="+16135552222")
        registration_detail = RegistrationDetail(
            ride=None, 
            ride_leader_preference=Registration.RideLeaderPreference.NO,
            speed_range_preference=None,
            emergency_contact_name="EC Name", # Added dummy emergency contact
            emergency_contact_phone="1234567890" # Added dummy emergency contact
        )

        # Act
        self.service.register(user_detail, registration_detail, self.event, acting_user=self.user)

        # Assert
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]

        expected_profile_url = f"https://{settings.WEB_HOST}{reverse('profile')}"

        # HTML part (if multipart)
        if email.alternatives:
            html_body = email.alternatives[0][0]
            self.assertIn(f'href="{expected_profile_url}"', html_body)
            unexpected_riders_url_path = reverse('riders_list', args=[self.event.id])
            self.assertNotIn(unexpected_riders_url_path, html_body)
        else:
            self.fail("Email does not have an HTML alternative part.")

        # Plain text part
        text_body = email.body
        self.assertIn(expected_profile_url, text_body)
        unexpected_riders_url_path_text = reverse('riders_list', args=[self.event.id])
        self.assertNotIn(unexpected_riders_url_path_text, text_body)

    def test_confirmation_email_links_for_ride_leader(self):
        # Arrange
        # Create a new user for this test to ensure isolation if needed, or reuse self.user
        ride_leader_user = User.objects.create_user(username='testleader_email', email='test_leader_email@example.com', password='password')
        ride_leader_user.profile.email_verified = True
        ride_leader_user.profile.save()
        user_detail = UserDetail(first_name="Test", last_name="Leader", email=ride_leader_user.email, phone="+16135552222")
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=Registration.RideLeaderPreference.YES,
            speed_range_preference=None,
            emergency_contact_name="EC Leader Name", # Added dummy emergency contact
            emergency_contact_phone="0987654321" # Added dummy emergency contact
        )

        # Act
        self.service.register(user_detail, registration_detail, self.event, acting_user=ride_leader_user)

        # Assert
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]

        expected_profile_url = f"https://{settings.WEB_HOST}{reverse('profile')}"
        expected_riders_list_url = f"https://{settings.WEB_HOST}{reverse('riders_list', args=[self.event.id])}"

        # HTML part
        if email.alternatives:
            html_body = email.alternatives[0][0]
            self.assertIn(f'href="{expected_profile_url}"', html_body)
            self.assertIn(f'href="{expected_riders_list_url}"', html_body)
            self.assertIn(f'<a href="{expected_riders_list_url}">Emergency Contact List</a>', html_body)
        else:
            self.fail("Email does not have an HTML alternative part.")

        # Plain text part
        text_body = email.body
        self.assertIn(expected_profile_url, text_body)
        self.assertIn(expected_riders_list_url, text_body)


class FetchPastRegistrationsTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='password'
        )
        self.program = Program.objects.create(
            name="Test Program"
        )
        self.test_today_date = timezone.localdate()
        self.noon_time = datetime.time(12, 0, 0)
        self.test_today_datetime_noon = timezone.make_aware(
            datetime.datetime.combine(self.test_today_date, self.noon_time)
        )

    def test_fetch_past_registrations(self):
        past_event_1 = Event.objects.create(
            name="Past Event 1",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=10),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=10),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=11)
        )
        reg_past_1 = Registration.objects.create(
            user=self.user,
            event=past_event_1,
            name=self.user.username,
            email=self.user.email
        )

        past_event_2 = Event.objects.create(
            name="Past Event 2",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=6)
        )
        reg_past_2 = Registration.objects.create(
            user=self.user,
            event=past_event_2,
            name=self.user.username,
            email=self.user.email
        )

        future_event = Event.objects.create(
            name="Future Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            ends_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon
        )
        Registration.objects.create(
            user=self.user,
            event=future_event,
            name=self.user.username,
            email=self.user.email
        )

        past_registrations = self.service.fetch_past_registrations(self.user)

        self.assertEqual(len(past_registrations), 2)
        self.assertIn(reg_past_1, past_registrations)
        self.assertIn(reg_past_2, past_registrations)

        self.assertEqual(past_registrations[0], reg_past_2)
        self.assertEqual(past_registrations[1], reg_past_1)

    def test_past_registrations_leave_out_riders_who_did_not_take_part(self):
        # Arrange
        attended = {}
        for state, _ in Registration.STATE_CHOICES:
            event = Event.objects.create(
                name=state, program=self.program,
                starts_at=self.test_today_datetime_noon - datetime.timedelta(days=3),
                ends_at=self.test_today_datetime_noon - datetime.timedelta(days=3),
                registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=4))
            attended[state] = Registration.objects.create(
                user=self.user, event=event, name='Rider', email=self.user.email, state=state)

        # Act
        past_registrations = self.service.fetch_past_registrations(self.user)

        # Assert
        self.assertCountEqual(
            past_registrations,
            [attended[Registration.STATE_SUBMITTED], attended[Registration.STATE_CONFIRMED]])

    def test_past_registrations_show_a_confirmed_rider_who_also_withdrew(self):
        orders = [
            (Registration.STATE_WITHDRAWN, Registration.STATE_CONFIRMED),
            (Registration.STATE_CONFIRMED, Registration.STATE_WITHDRAWN),
        ]
        for order in orders:
            with self.subTest(order=order):
                # Arrange
                Registration.objects.all().delete()
                event = Event.objects.create(
                    name='Past Event', program=self.program,
                    starts_at=self.test_today_datetime_noon - datetime.timedelta(days=3),
                    ends_at=self.test_today_datetime_noon - datetime.timedelta(days=3),
                    registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=4))
                for state in order:
                    Registration.objects.create(
                        user=self.user, event=event, name='Rider', email=self.user.email, state=state)

                # Act
                past_registrations = self.service.fetch_past_registrations(self.user)

                # Assert
                self.assertEqual(
                    [registration.state for registration in past_registrations], [Registration.STATE_CONFIRMED])

    def test_fetch_past_registrations_no_past_registrations(self):
        new_user = User.objects.create_user(
            username='newuser',
            email='newuser@example.com',
            password='password'
        )

        past_registrations = self.service.fetch_past_registrations(new_user)

        self.assertEqual(len(past_registrations), 0)

    def test_fetch_past_registrations_only_future_registrations(self):
        future_event = Event.objects.create(
            name="Future Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            ends_at=self.test_today_datetime_noon + datetime.timedelta(days=1),
            registration_closes_at=self.test_today_datetime_noon
        )
        Registration.objects.create(
            user=self.user,
            event=future_event,
            name=self.user.username,
            email=self.user.email
        )

        past_registrations = self.service.fetch_past_registrations(self.user)

        self.assertEqual(len(past_registrations), 0)

    def test_fetch_past_registrations_gets_latest_for_multiple_on_same_event(self):
        past_event = Event.objects.create(
            name="Past Event with Multiple Registrations",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=6)
        )

        Registration.objects.create(
            user=self.user,
            event=past_event,
            name=self.user.username,
            email=self.user.email
        )

        reg_newer = Registration.objects.create(
            user=self.user,
            event=past_event,
            name=self.user.username,
            email=self.user.email
        )

        past_registrations = self.service.fetch_past_registrations(self.user)

        self.assertEqual(len(past_registrations), 1)
        self.assertIn(reg_newer, past_registrations)

        registrations_for_event = [reg for reg in past_registrations if reg.event == past_event]
        self.assertEqual(len(registrations_for_event), 1)
        self.assertEqual(registrations_for_event[0], reg_newer)

    def test_fetch_past_registrations_other_user_not_shown(self):
        past_event = Event.objects.create(
            name="Past Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=6)
        )
        reg_self = Registration.objects.create(
            user=self.user,
            event=past_event,
            name=self.user.username,
            email=self.user.email
        )

        other_user = User.objects.create_user(
            username='otheruser',
            email='otheruser@example.com',
            password='password'
        )
        reg_other = Registration.objects.create(
            user=other_user,
            event=past_event,
            name=other_user.username,
            email=other_user.email
        )

        past_registrations = self.service.fetch_past_registrations(self.user)

        self.assertEqual(len(past_registrations), 1)
        self.assertIn(reg_self, past_registrations)
        self.assertNotIn(reg_other, past_registrations)

        for reg in past_registrations:
            self.assertEqual(reg.user, self.user)


class FetchUserStatisticsTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='password'
        )
        self.program = Program.objects.create(
            name="Test Program"
        )
        self.test_today_date = timezone.localdate()
        self.noon_time = datetime.time(12, 0, 0)
        self.test_today_datetime_noon = timezone.make_aware(
            datetime.datetime.combine(self.test_today_date, self.noon_time)
        )

    def test_fetch_user_statistics_no_registrations(self):
        statistics = self.service.fetch_user_statistics(self.user)

        self.assertEqual(statistics['total_events_attended'], 0)
        self.assertEqual(statistics['times_as_ride_leader'], 0)

    def test_fetch_user_statistics_with_confirmed_registrations(self):
        past_event_1 = Event.objects.create(
            name="Past Event 1",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=10),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=10),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=11)
        )
        reg_1 = Registration.objects.create(
            user=self.user,
            event=past_event_1,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg_1.confirm()
        reg_1.save()

        past_event_2 = Event.objects.create(
            name="Past Event 2",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=6)
        )
        reg_2 = Registration.objects.create(
            user=self.user,
            event=past_event_2,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED
        )
        reg_2.confirm()
        reg_2.save()

        statistics = self.service.fetch_user_statistics(self.user)

        self.assertEqual(statistics['total_events_attended'], 2)
        self.assertEqual(statistics['times_as_ride_leader'], 0)

    def test_fetch_user_statistics_with_ride_leader_registrations(self):
        past_event_1 = Event.objects.create(
            name="Past Event 1",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=10),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=10),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=11)
        )
        reg_1 = Registration.objects.create(
            user=self.user,
            event=past_event_1,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED,
            ride_leader_preference=Registration.RideLeaderPreference.YES
        )
        reg_1.confirm()
        reg_1.save()

        past_event_2 = Event.objects.create(
            name="Past Event 2",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=6)
        )
        reg_2 = Registration.objects.create(
            user=self.user,
            event=past_event_2,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED,
            ride_leader_preference=Registration.RideLeaderPreference.NO
        )
        reg_2.confirm()
        reg_2.save()

        past_event_3 = Event.objects.create(
            name="Past Event 3",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=3),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=3),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=4)
        )
        reg_3 = Registration.objects.create(
            user=self.user,
            event=past_event_3,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED,
            ride_leader_preference=Registration.RideLeaderPreference.YES
        )
        reg_3.confirm()
        reg_3.save()

        statistics = self.service.fetch_user_statistics(self.user)

        self.assertEqual(statistics['total_events_attended'], 3)
        self.assertEqual(statistics['times_as_ride_leader'], 2)

    def test_fetch_user_statistics_excludes_future_events(self):
        past_event = Event.objects.create(
            name="Past Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=6)
        )
        reg_past = Registration.objects.create(
            user=self.user,
            event=past_event,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED,
            ride_leader_preference=Registration.RideLeaderPreference.YES
        )
        reg_past.confirm()
        reg_past.save()

        future_event = Event.objects.create(
            name="Future Event",
            program=self.program,
            starts_at=self.test_today_datetime_noon + datetime.timedelta(days=5),
            ends_at=self.test_today_datetime_noon + datetime.timedelta(days=5),
            registration_closes_at=self.test_today_datetime_noon + datetime.timedelta(days=4)
        )
        reg_future = Registration.objects.create(
            user=self.user,
            event=future_event,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED,
            ride_leader_preference=Registration.RideLeaderPreference.YES
        )
        reg_future.confirm()
        reg_future.save()

        statistics = self.service.fetch_user_statistics(self.user)

        self.assertEqual(statistics['total_events_attended'], 1)
        self.assertEqual(statistics['times_as_ride_leader'], 1)

    def test_fetch_user_statistics_only_counts_confirmed(self):
        past_event_1 = Event.objects.create(
            name="Past Event 1",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=10),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=10),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=11)
        )
        reg_confirmed = Registration.objects.create(
            user=self.user,
            event=past_event_1,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED,
            ride_leader_preference=Registration.RideLeaderPreference.YES
        )
        reg_confirmed.confirm()
        reg_confirmed.save()

        past_event_2 = Event.objects.create(
            name="Past Event 2",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=5),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=6)
        )
        reg_submitted = Registration.objects.create(
            user=self.user,
            event=past_event_2,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED,
            ride_leader_preference=Registration.RideLeaderPreference.YES
        )

        past_event_3 = Event.objects.create(
            name="Past Event 3",
            program=self.program,
            starts_at=self.test_today_datetime_noon - datetime.timedelta(days=3),
            ends_at=self.test_today_datetime_noon - datetime.timedelta(days=3),
            registration_closes_at=self.test_today_datetime_noon - datetime.timedelta(days=4)
        )
        reg_withdrawn = Registration.objects.create(
            user=self.user,
            event=past_event_3,
            name=self.user.username,
            email=self.user.email,
            state=Registration.STATE_SUBMITTED,
            ride_leader_preference=Registration.RideLeaderPreference.YES
        )
        reg_withdrawn.confirm()
        reg_withdrawn.withdraw()
        reg_withdrawn.save()

        statistics = self.service.fetch_user_statistics(self.user)

        self.assertEqual(statistics['total_events_attended'], 1)
        self.assertEqual(statistics['times_as_ride_leader'], 1)


class RegistrationTrackingTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='password'
        )
        self.user.profile.phone = "+16135552222"
        self.user.profile.save()
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            program=self.program,
            name="Test Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False
        )
        mail.outbox = []

    def test_registration_captures_ip_address(self):
        user_detail = UserDetail(
            first_name="Test",
            last_name="User",
            email=self.user.email,
            phone="+16135552222"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )
        request_detail = RequestDetail(
            ip_address='192.168.1.100',
            user_agent='Mozilla/5.0',
            authenticated=True
        )

        self.service.register(user_detail, registration_detail, self.event, request_detail)

        registration = Registration.objects.get(user=self.user, event=self.event)
        self.assertEqual(registration.ip_address, '192.168.1.100')

    def test_registration_captures_user_agent(self):
        user_detail = UserDetail(
            first_name="Test",
            last_name="User",
            email=self.user.email,
            phone="+16135552222"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )
        request_detail = RequestDetail(
            ip_address='192.168.1.100',
            user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
            authenticated=True
        )

        self.service.register(user_detail, registration_detail, self.event, request_detail)

        registration = Registration.objects.get(user=self.user, event=self.event)
        self.assertEqual(registration.user_agent, 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)')

    def test_registration_captures_authenticated_status_true(self):
        user_detail = UserDetail(
            first_name="Test",
            last_name="User",
            email=self.user.email,
            phone="+16135552222"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )
        request_detail = RequestDetail(
            ip_address='192.168.1.100',
            user_agent='Mozilla/5.0',
            authenticated=True
        )

        self.service.register(user_detail, registration_detail, self.event, request_detail)

        registration = Registration.objects.get(user=self.user, event=self.event)
        self.assertTrue(registration.authenticated)

    def test_registration_captures_authenticated_status_false(self):
        new_user_email = 'newuser@example.com'
        user_detail = UserDetail(
            first_name="New",
            last_name="User",
            email=new_user_email,
            phone="+16135553333"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )
        request_detail = RequestDetail(
            ip_address='192.168.1.100',
            user_agent='Mozilla/5.0',
            authenticated=False
        )

        self.service.register(user_detail, registration_detail, self.event, request_detail)

        registration = Registration.objects.get(email=new_user_email, event=self.event)
        self.assertFalse(registration.authenticated)

    def test_registration_without_request_detail_has_null_tracking_fields(self):
        user_detail = UserDetail(
            first_name="Test",
            last_name="User",
            email=self.user.email,
            phone="+16135552222"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )

        self.service.register(user_detail, registration_detail, self.event)

        registration = Registration.objects.get(user=self.user, event=self.event)
        self.assertIsNone(registration.ip_address)
        self.assertIsNone(registration.user_agent)
        self.assertIsNone(registration.authenticated)


class GetRidesForEventTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.program = Program.objects.create(name="Test Program")
        self.route = Route.objects.create(name="Test Route")
        self.event = Event.objects.create(
            program=self.program,
            name="Test Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6)
        )

    def test_get_rides_for_event_returns_rides(self):
        ride1 = Ride.objects.create(name="Ride 1", event=self.event, route=self.route, ordering=1)
        ride2 = Ride.objects.create(name="Ride 2", event=self.event, route=self.route, ordering=2)

        rides = self.service.get_rides_for_event(self.event)

        self.assertEqual(rides.count(), 2)
        self.assertIn(ride1, rides)
        self.assertIn(ride2, rides)

    def test_get_rides_for_event_returns_empty_when_no_rides(self):
        rides = self.service.get_rides_for_event(self.event)

        self.assertEqual(rides.count(), 0)

    def test_get_rides_for_event_excludes_other_events(self):
        other_event = Event.objects.create(
            program=self.program,
            name="Other Event",
            starts_at=timezone.now() + timezone.timedelta(days=14),
            registration_closes_at=timezone.now() + timezone.timedelta(days=13)
        )
        ride_self = Ride.objects.create(name="Self Ride", event=self.event, route=self.route)
        Ride.objects.create(name="Other Ride", event=other_event, route=self.route)

        rides = self.service.get_rides_for_event(self.event)

        self.assertEqual(rides.count(), 1)
        self.assertIn(ride_self, rides)


class GetSpeedRangesForRideTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.program = Program.objects.create(name="Test Program")
        self.route = Route.objects.create(name="Test Route")
        self.event = Event.objects.create(
            program=self.program,
            name="Test Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6)
        )
        self.ride = Ride.objects.create(name="Test Ride", event=self.event, route=self.route)
        self.speed_range_1 = SpeedRange.objects.create(lower_limit=20, upper_limit=25)
        self.speed_range_2 = SpeedRange.objects.create(lower_limit=25, upper_limit=30)

    def test_get_speed_ranges_for_ride_returns_speed_ranges(self):
        self.ride.speed_ranges.add(self.speed_range_1, self.speed_range_2)

        speed_ranges = self.service.get_speed_ranges_for_ride(self.ride)

        self.assertEqual(speed_ranges.count(), 2)
        self.assertIn(self.speed_range_1, speed_ranges)
        self.assertIn(self.speed_range_2, speed_ranges)

    def test_get_speed_ranges_for_ride_returns_empty_when_none(self):
        speed_ranges = self.service.get_speed_ranges_for_ride(self.ride)

        self.assertEqual(speed_ranges.count(), 0)

    def test_get_speed_ranges_for_ride_returns_empty_when_ride_is_none(self):
        speed_ranges = self.service.get_speed_ranges_for_ride(None)

        self.assertEqual(speed_ranges.count(), 0)


class GetEventRequirementsTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.program = Program.objects.create(name="Test Program")

    def test_get_event_requirements_all_enabled(self):
        event = Event.objects.create(
            program=self.program,
            name="Full Requirements Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=True,
            requires_membership=True,
            ride_leaders_wanted=True
        )
        route = Route.objects.create(name="Test Route")
        Ride.objects.create(name="Test Ride", event=event, route=route)

        requirements = self.service.get_event_requirements(event)

        self.assertTrue(requirements.has_rides)
        self.assertTrue(requirements.requires_emergency_contact)
        self.assertTrue(requirements.requires_membership)
        self.assertTrue(requirements.ride_leaders_wanted)

    def test_get_event_requirements_all_disabled(self):
        event = Event.objects.create(
            program=self.program,
            name="Minimal Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            requires_membership=False,
            ride_leaders_wanted=False
        )

        requirements = self.service.get_event_requirements(event)

        self.assertFalse(requirements.has_rides)
        self.assertFalse(requirements.requires_emergency_contact)
        self.assertFalse(requirements.requires_membership)
        self.assertFalse(requirements.ride_leaders_wanted)


class ValidateRegistrationSelectionsTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.program = Program.objects.create(name="Test Program")
        self.route = Route.objects.create(name="Test Route")
        self.event = Event.objects.create(
            program=self.program,
            name="Test Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6)
        )
        self.ride = Ride.objects.create(name="Test Ride", event=self.event, route=self.route)
        self.speed_range = SpeedRange.objects.create(lower_limit=20, upper_limit=25)
        self.ride.speed_ranges.add(self.speed_range)

    def test_valid_selections_returns_empty_errors(self):
        errors = self.service.validate_registration_selections(
            self.event, self.ride, self.speed_range
        )

        self.assertEqual(errors, {})

    def test_ride_not_belonging_to_event_returns_error(self):
        other_event = Event.objects.create(
            program=self.program,
            name="Other Event",
            starts_at=timezone.now() + timezone.timedelta(days=14),
            registration_closes_at=timezone.now() + timezone.timedelta(days=13)
        )
        other_ride = Ride.objects.create(name="Other Ride", event=other_event, route=self.route)

        errors = self.service.validate_registration_selections(
            self.event, other_ride, None
        )

        self.assertIn('ride', errors)

    def test_speed_range_not_in_ride_returns_error(self):
        other_speed_range = SpeedRange.objects.create(lower_limit=30, upper_limit=35)

        errors = self.service.validate_registration_selections(
            self.event, self.ride, other_speed_range
        )

        self.assertIn('speed_range_preference', errors)

    def test_event_with_rides_but_no_ride_selected_returns_error(self):
        errors = self.service.validate_registration_selections(
            self.event, None, None
        )

        self.assertIn('ride', errors)

    def test_ride_with_speed_ranges_but_none_selected_returns_error(self):
        errors = self.service.validate_registration_selections(
            self.event, self.ride, None
        )

        self.assertIn('speed_range_preference', errors)


class IsRegistrationAllowedTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.program = Program.objects.create(name="Test Program")

    def test_registration_allowed_for_open_event(self):
        event = Event.objects.create(
            program=self.program,
            name="Open Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6)
        )

        allowed, reason = self.service.is_registration_allowed(event)

        self.assertTrue(allowed)
        self.assertIsNone(reason)

    def test_registration_not_allowed_for_cancelled_event(self):
        event = Event.objects.create(
            program=self.program,
            name="Cancelled Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            state=Event.STATE_CANCELLED,
        )

        allowed, reason = self.service.is_registration_allowed(event)

        self.assertFalse(allowed)
        self.assertEqual(reason, 'Event is cancelled.')

    def test_registration_not_allowed_for_archived_event(self):
        event = Event.objects.create(
            program=self.program,
            name="Archived Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            state=Event.STATE_ARCHIVED,
        )

        allowed, reason = self.service.is_registration_allowed(event)

        self.assertFalse(allowed)
        self.assertEqual(reason, 'Event is archived.')

    def test_registration_not_allowed_when_closed(self):
        event = Event.objects.create(
            program=self.program,
            name="Closed Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() - timezone.timedelta(days=1)
        )

        allowed, reason = self.service.is_registration_allowed(event)

        self.assertFalse(allowed)
        self.assertEqual(reason, 'Registration is closed.')

    def test_registration_not_allowed_for_external_registration(self):
        event = Event.objects.create(
            program=self.program,
            name="External Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            external_registration_url='https://example.com/register'
        )

        allowed, reason = self.service.is_registration_allowed(event)

        self.assertFalse(allowed)
        self.assertEqual(reason, 'Event uses external registration.')

    def test_registration_not_allowed_when_at_capacity(self):
        event = Event.objects.create(
            program=self.program,
            name="Full Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            registration_limit=1
        )
        user = User.objects.create_user(username='testuser', email='test@example.com')
        registration = Registration.objects.create(
            user=user,
            event=event,
            name="Test User",
            first_name="Test",
            last_name="User",
            email="test@example.com"
        )
        registration.confirm()
        registration.save()

        allowed, reason = self.service.is_registration_allowed(event)

        self.assertFalse(allowed)
        self.assertEqual(reason, 'Event has reached capacity.')

    def test_is_registration_allowed_blocks_disabled(self):
        # Arrange
        event = Event.objects.create(
            program=self.program,
            name="Disabled Registration Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            registration_enabled=False,
        )

        # Act
        allowed, reason = self.service.is_registration_allowed(event)

        # Assert
        self.assertFalse(allowed)
        self.assertIsNotNone(reason)


class RegisterMethodTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.program = Program.objects.create(name="Test Program")
        self.route = Route.objects.create(name="Test Route")
        self.event = Event.objects.create(
            program=self.program,
            name="Test Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False
        )
        mail.outbox = []

    def test_register_creates_registration_for_existing_user(self):
        user = User.objects.create_user(
            username='existinguser',
            email='existing@example.com',
            first_name='Existing',
            last_name='User'
        )
        user.profile.phone = "+16135552222"
        user.profile.email_verified = True
        user.profile.save()

        user_detail = UserDetail(
            first_name="Existing",
            last_name="User",
            email="existing@example.com",
            phone="+16135552222"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )

        self.service.register(user_detail, registration_detail, self.event)

        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.user, user)
        self.assertEqual(registration.email, "existing@example.com")

    def test_register_does_not_overwrite_existing_user_pii_when_anonymous(self):
        # Arrange
        user = User.objects.create_user(
            username='victim',
            email='victim@example.com',
            first_name='Real',
            last_name='Member',
        )
        user.profile.phone = "+16135551111"
        user.profile.save()

        attacker_detail = UserDetail(
            first_name="Injected",
            last_name="Name",
            email="victim@example.com",
            phone="+16135559999",
        )
        registration_detail = RegistrationDetail(
            ride=None, ride_leader_preference=None, speed_range_preference=None,
            emergency_contact_name=None, emergency_contact_phone=None,
        )

        # Act
        self.service.register(attacker_detail, registration_detail, self.event, acting_user=None)

        # Assert
        user.refresh_from_db()
        self.assertEqual(user.first_name, "Real")
        self.assertEqual(user.last_name, "Member")
        user.profile.refresh_from_db()
        self.assertEqual(user.profile.phone, "+16135551111")

    def test_register_updates_existing_user_pii_when_authenticated_self(self):
        # Arrange
        user = User.objects.create_user(
            username='selfreg',
            email='selfreg@example.com',
            first_name='Old',
            last_name='Name',
        )
        user.profile.phone = "+16135551111"
        user.profile.email_verified = True
        user.profile.save()

        updated_detail = UserDetail(
            first_name="New",
            last_name="Name",
            email="selfreg@example.com",
            phone="+16135552222",
        )
        registration_detail = RegistrationDetail(
            ride=None, ride_leader_preference=None, speed_range_preference=None,
            emergency_contact_name=None, emergency_contact_phone=None,
        )

        # Act
        self.service.register(updated_detail, registration_detail, self.event, acting_user=user)

        # Assert
        user.refresh_from_db()
        self.assertEqual(user.first_name, "New")
        user.profile.refresh_from_db()
        self.assertEqual(user.profile.phone, "+16135552222")

    def test_register_does_not_overwrite_other_users_pii_when_authenticated(self):
        # Arrange
        victim = User.objects.create_user(
            username='othervictim',
            email='othervictim@example.com',
            first_name='Real',
            last_name='Member',
        )
        victim.profile.phone = "+16135551111"
        victim.profile.save()

        attacker = User.objects.create_user(
            username='attacker',
            email='attacker@example.com',
            first_name='Mal',
            last_name='Actor',
        )

        forged_detail = UserDetail(
            first_name="Injected",
            last_name="Name",
            email="othervictim@example.com",
            phone="+16135559999",
        )
        registration_detail = RegistrationDetail(
            ride=None, ride_leader_preference=None, speed_range_preference=None,
            emergency_contact_name=None, emergency_contact_phone=None,
        )

        # Act
        self.service.register(forged_detail, registration_detail, self.event, acting_user=attacker)

        # Assert
        victim.refresh_from_db()
        self.assertEqual(victim.first_name, "Real")
        self.assertEqual(victim.last_name, "Member")
        victim.profile.refresh_from_db()
        self.assertEqual(victim.profile.phone, "+16135551111")

    def test_register_creates_new_user_when_email_not_exists(self):
        user_detail = UserDetail(
            first_name="New",
            last_name="User",
            email="newuser@example.com",
            phone="+16135553333"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )

        self.service.register(user_detail, registration_detail, self.event)

        self.assertTrue(User.objects.filter(email="newuser@example.com").exists())
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.email, "newuser@example.com")

    def test_register_saves_user_details(self):
        user_detail = UserDetail(
            first_name="Test",
            last_name="Person",
            email="testperson@example.com",
            phone="+16135554444"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )

        self.service.register(user_detail, registration_detail, self.event)

        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.first_name, "Test")
        self.assertEqual(registration.last_name, "Person")
        self.assertEqual(registration.email, "testperson@example.com")
        self.assertEqual(registration.phone, "+16135554444")
        self.assertEqual(registration.name, "Test Person")

    def test_register_saves_ride_and_speed_range_for_event_with_rides(self):
        ride = Ride.objects.create(name="Test Ride", event=self.event, route=self.route)
        speed_range = SpeedRange.objects.create(lower_limit=20, upper_limit=25)
        ride.speed_ranges.add(speed_range)

        user_detail = UserDetail(
            first_name="Rider",
            last_name="Test",
            email="rider@example.com",
            phone="+16135555555"
        )
        registration_detail = RegistrationDetail(
            ride=ride,
            ride_leader_preference=None,
            speed_range_preference=speed_range,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )

        self.service.register(user_detail, registration_detail, self.event)

        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.ride, ride)
        self.assertEqual(registration.speed_range_preference, speed_range)

    def test_register_saves_emergency_contact_when_required(self):
        self.event.requires_emergency_contact = True
        self.event.save()

        user_detail = UserDetail(
            first_name="Emergency",
            last_name="Contact",
            email="emergency@example.com",
            phone="+16135556666"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name="John Doe",
            emergency_contact_phone="+16135557777"
        )

        self.service.register(user_detail, registration_detail, self.event)

        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.emergency_contact_name, "John Doe")
        self.assertEqual(registration.emergency_contact_phone, "+16135557777")

    def test_register_saves_ride_leader_preference_when_wanted(self):
        self.event.ride_leaders_wanted = True
        self.event.save()

        user_detail = UserDetail(
            first_name="Leader",
            last_name="Test",
            email="leader@example.com",
            phone="+16135558888"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=Registration.RideLeaderPreference.YES,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )

        self.service.register(user_detail, registration_detail, self.event)

        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.ride_leader_preference, Registration.RideLeaderPreference.YES)

    def test_register_does_not_create_duplicate_for_already_registered_user(self):
        user = User.objects.create_user(
            username='alreadyregistered',
            email='already@example.com',
            first_name='Already',
            last_name='Registered'
        )
        user.profile.phone = "+16135559999"
        user.profile.save()

        Registration.objects.create(
            user=user,
            event=self.event,
            name="Already Registered",
            first_name="Already",
            last_name="Registered",
            email="already@example.com",
            state=Registration.STATE_CONFIRMED
        )

        user_detail = UserDetail(
            first_name="Already",
            last_name="Registered",
            email="already@example.com",
            phone="+16135559999"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )

        self.service.register(user_detail, registration_detail, self.event)

        registrations = Registration.objects.filter(user=user, event=self.event)
        self.assertEqual(registrations.count(), 1)

    def test_register_allows_reregistration_after_withdrawal(self):
        user = User.objects.create_user(
            username='withdrawnuser',
            email='withdrawn@example.com',
            first_name='Withdrawn',
            last_name='User'
        )
        user.profile.phone = "+16135550000"
        user.profile.email_verified = True
        user.profile.save()

        old_registration = Registration.objects.create(
            user=user,
            event=self.event,
            name="Withdrawn User",
            first_name="Withdrawn",
            last_name="User",
            email="withdrawn@example.com",
            state=Registration.STATE_SUBMITTED
        )
        old_registration.confirm()
        old_registration.withdraw()
        old_registration.save()

        user_detail = UserDetail(
            first_name="Withdrawn",
            last_name="User",
            email="withdrawn@example.com",
            phone="+16135550000"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )

        self.service.register(user_detail, registration_detail, self.event, acting_user=user)

        registrations = Registration.objects.filter(user=user, event=self.event)
        self.assertEqual(registrations.count(), 2)
        new_registration = registrations.exclude(pk=old_registration.pk).first()
        self.assertEqual(new_registration.state, Registration.STATE_CONFIRMED)

    def test_register_sets_registration_state_to_unverified_for_anonymous_verified_user(self):
        # Arrange
        user = User.objects.create_user(
            username='confirmed@example.com',
            email='confirmed@example.com',
            first_name='Confirmed',
            last_name='User',
        )
        user.profile.email_verified = True
        user.profile.save()

        user_detail = UserDetail(
            first_name="Confirmed",
            last_name="User",
            email="confirmed@example.com",
            phone="+16135551111"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )

        # Act
        self.service.register(user_detail, registration_detail, self.event)

        # Assert
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)

    def test_register_sends_confirmation_email_for_authenticated_user(self):
        # Arrange
        user = User.objects.create_user(
            username='emailtest@example.com',
            email='emailtest@example.com',
            first_name='Email',
            last_name='Test',
        )
        user.profile.email_verified = True
        user.profile.save()

        user_detail = UserDetail(
            first_name="Email",
            last_name="Test",
            email="emailtest@example.com",
            phone="+16135552222"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )

        # Act
        self.service.register(user_detail, registration_detail, self.event, acting_user=user)

        # Assert
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertIn("emailtest@example.com", email.to)
        self.assertIn("Confirmed", email.subject)

    def test_register_tells_only_signed_out_riders_that_they_are_already_registered(self):
        user = User.objects.create_user(
            username='noemail',
            email='noemail@example.com',
            first_name='No',
            last_name='Email'
        )
        user.profile.phone = "+16135553333"
        user.profile.save()

        Registration.objects.create(
            user=user,
            event=self.event,
            name="No Email",
            first_name="No",
            last_name="Email",
            email="noemail@example.com",
            state=Registration.STATE_CONFIRMED
        )

        user_detail = UserDetail(
            first_name="No",
            last_name="Email",
            email="noemail@example.com",
            phone="+16135553333"
        )
        registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None
        )

        for acting_user, subjects in (
                (user, []), (None, ['[OBC] You are already registered for Test Event'])):
            with self.subTest(acting_user=acting_user):
                result = self.service.register(
                    user_detail, registration_detail, self.event, acting_user=acting_user)

                self.assertEqual(result, RegistrationResult.DUPLICATE)
                self.assertEqual([message.subject for message in mail.outbox], subjects)

        self.assertEqual(mail.outbox[0].to, ['noemail@example.com'])


class EmailVerificationFlowTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            program=self.program,
            name="Test Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
        )
        self.user_detail = UserDetail(
            first_name="Test",
            last_name="User",
            email="test@example.com",
            phone="+16135552222",
        )
        self.registration_detail = RegistrationDetail(
            ride=None,
            ride_leader_preference=None,
            speed_range_preference=None,
            emergency_contact_name=None,
            emergency_contact_phone=None,
        )
        mail.outbox = []

    def test_register_verified_anonymous_user_holds_for_verification(self):
        # Arrange
        user = User.objects.create_user(
            username='test@example.com',
            email='test@example.com',
            first_name='Test',
            last_name='User',
        )
        user.profile.email_verified = True
        user.profile.save()

        # Act
        result = self.service.register(self.user_detail, self.registration_detail, self.event)

        # Assert
        self.assertEqual(result, RegistrationResult.VERIFICATION_REQUIRED)
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)

    def test_register_authenticated_user_confirms_directly(self):
        # Arrange
        user = User.objects.create_user(
            username='test@example.com',
            email='test@example.com',
            first_name='Test',
            last_name='User',
        )
        request_detail = RequestDetail(
            ip_address='127.0.0.1',
            user_agent='Test',
            authenticated=True,
        )

        # Act
        result = self.service.register(
            self.user_detail, self.registration_detail, self.event, request_detail,
            acting_user=user,
        )

        # Assert
        self.assertEqual(result, RegistrationResult.CONFIRMED)
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.state, Registration.STATE_CONFIRMED)

    def test_register_authenticated_user_sets_email_verified(self):
        # Arrange
        user = User.objects.create_user(
            username='test@example.com',
            email='test@example.com',
            first_name='Test',
            last_name='User',
        )
        request_detail = RequestDetail(
            ip_address='127.0.0.1',
            user_agent='Test',
            authenticated=True,
        )

        # Act
        self.service.register(
            self.user_detail, self.registration_detail, self.event, request_detail,
            acting_user=user,
        )

        # Assert
        user = User.objects.get(email='test@example.com')
        user.profile.refresh_from_db()
        self.assertTrue(user.profile.email_verified)

    def test_register_authenticated_user_with_other_email_holds_for_verification(self):
        # Arrange
        acting_user = User.objects.create_user(
            username='someone-else@example.com',
            email='someone-else@example.com',
            first_name='Someone',
            last_name='Else',
        )
        request_detail = RequestDetail(
            ip_address='127.0.0.1',
            user_agent='Test',
            authenticated=True,
        )

        # Act
        result = self.service.register(
            self.user_detail, self.registration_detail, self.event, request_detail,
            acting_user=acting_user,
        )

        # Assert
        self.assertEqual(result, RegistrationResult.VERIFICATION_REQUIRED)
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)
        user = User.objects.get(email='test@example.com')
        self.assertFalse(user.profile.email_verified)

    def test_register_unverified_unauthenticated_user_holds_for_verification(self):
        # Arrange
        request_detail = RequestDetail(
            ip_address='127.0.0.1',
            user_agent='Test',
            authenticated=False,
        )

        # Act
        result = self.service.register(
            self.user_detail, self.registration_detail, self.event, request_detail
        )

        # Assert
        self.assertEqual(result, RegistrationResult.VERIFICATION_REQUIRED)
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)

    def test_register_verified_unauthenticated_user_receives_verification_email(self):
        # Arrange
        user = User.objects.create_user(
            username='test@example.com',
            email='test@example.com',
            first_name='Test',
            last_name='User',
        )
        user.profile.email_verified = True
        user.profile.save()
        request_detail = RequestDetail(
            ip_address='127.0.0.1',
            user_agent='Test',
            authenticated=False,
        )

        # Act
        result = self.service.register(
            self.user_detail, self.registration_detail, self.event, request_detail,
        )

        # Assert
        self.assertEqual(result, RegistrationResult.VERIFICATION_REQUIRED)
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Verify", mail.outbox[0].subject)

    def test_register_sends_verification_email_not_confirmation(self):
        # Arrange
        request_detail = RequestDetail(
            ip_address='127.0.0.1',
            user_agent='Test',
            authenticated=False,
        )

        # Act
        self.service.register(
            self.user_detail, self.registration_detail, self.event, request_detail
        )

        # Assert
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertIn("Verify", email.subject)
        self.assertNotIn("Confirmed", email.subject)

    def test_register_duplicate_check_includes_unverified(self):
        # Arrange
        request_detail = RequestDetail(
            ip_address='127.0.0.1',
            user_agent='Test',
            authenticated=False,
        )
        self.service.register(
            self.user_detail, self.registration_detail, self.event, request_detail
        )
        mail.outbox = []

        # Act
        result = self.service.register(
            self.user_detail, self.registration_detail, self.event, request_detail
        )

        # Assert
        self.assertEqual(result, RegistrationResult.DUPLICATE)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Verify", mail.outbox[0].subject)

    def test_verify_registration_confirms_and_marks_verified(self):
        # Arrange
        request_detail = RequestDetail(
            ip_address='127.0.0.1',
            user_agent='Test',
            authenticated=False,
        )
        self.service.register(
            self.user_detail, self.registration_detail, self.event, request_detail
        )
        registration = Registration.objects.get(event=self.event)
        signer = TimestampSigner(salt=VERIFICATION_TOKEN_SALT)
        token = signer.sign(str(registration.id))
        mail.outbox = []

        # Act
        result_registration, error = self.service.verify_registration(token)

        # Assert
        self.assertIsNone(error)
        self.assertIsNotNone(result_registration)
        self.assertEqual(result_registration.state, Registration.STATE_CONFIRMED)
        self.assertIsNotNone(result_registration.confirmed_at)
        updated_registration = Registration.objects.get(pk=registration.pk)
        self.assertEqual(updated_registration.state, Registration.STATE_CONFIRMED)
        user = updated_registration.user
        user.profile.refresh_from_db()
        self.assertTrue(user.profile.email_verified)

    def test_verify_registration_sends_confirmation_email(self):
        # Arrange
        request_detail = RequestDetail(
            ip_address='127.0.0.1',
            user_agent='Test',
            authenticated=False,
        )
        self.service.register(
            self.user_detail, self.registration_detail, self.event, request_detail
        )
        registration = Registration.objects.get(event=self.event)
        signer = TimestampSigner(salt=VERIFICATION_TOKEN_SALT)
        token = signer.sign(str(registration.id))
        mail.outbox = []

        # Act
        self.service.verify_registration(token)

        # Assert
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Confirmed", mail.outbox[0].subject)

    def test_verify_expired_token_resends_verification(self):
        # Arrange
        request_detail = RequestDetail(
            ip_address='127.0.0.1',
            user_agent='Test',
            authenticated=False,
        )
        self.service.register(
            self.user_detail, self.registration_detail, self.event, request_detail
        )
        registration = Registration.objects.get(event=self.event)
        signer = TimestampSigner(salt=VERIFICATION_TOKEN_SALT)
        token = signer.sign(str(registration.id))
        mail.outbox = []

        # Act
        future_time = time.time() + 86401
        with patch('django.core.signing.time.time', return_value=future_time):
            result_registration, error = self.service.verify_registration(token)

        # Assert
        self.assertIsNone(result_registration)
        self.assertEqual(error, 'expired')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Verify', mail.outbox[0].subject)

    def test_verify_invalid_token_returns_error(self):
        # Act
        result_registration, error = self.service.verify_registration("totally-invalid-token")

        # Assert
        self.assertIsNone(result_registration)
        self.assertEqual(error, 'invalid')

    def test_verify_already_confirmed_returns_not_found(self):
        # Arrange
        request_detail = RequestDetail(
            ip_address='127.0.0.1',
            user_agent='Test',
            authenticated=False,
        )
        self.service.register(
            self.user_detail, self.registration_detail, self.event, request_detail
        )
        registration = Registration.objects.get(event=self.event)
        signer = TimestampSigner(salt=VERIFICATION_TOKEN_SALT)
        token = signer.sign(str(registration.id))

        self.service.verify_registration(token)
        mail.outbox = []

        # Act
        result_registration, error = self.service.verify_registration(token)

        # Assert
        self.assertIsNone(result_registration)
        self.assertEqual(error, 'not_found')

    def _register_unverified_for_cancelled_event(self) -> str:
        self.service.register(
            self.user_detail, self.registration_detail, self.event,
            RequestDetail(ip_address='127.0.0.1', user_agent='Test', authenticated=False),
        )
        self.event.cancel()
        self.event.save()
        mail.outbox = []
        registration = Registration.objects.get(event=self.event)
        return TimestampSigner(salt=VERIFICATION_TOKEN_SALT).sign(str(registration.id))

    def test_verify_for_a_cancelled_event_does_not_confirm(self):
        # Arrange
        token = self._register_unverified_for_cancelled_event()

        # Act
        result_registration, error = self.service.verify_registration(token)

        # Assert
        self.assertIsNone(result_registration)
        self.assertEqual(error, 'cancelled')
        self.assertEqual(Registration.objects.get(event=self.event).state, Registration.STATE_UNVERIFIED)
        self.assertEqual(mail.outbox, [])

    def test_verify_expired_token_for_a_cancelled_event_sends_no_new_link(self):
        # Arrange
        token = self._register_unverified_for_cancelled_event()

        # Act
        with patch('django.core.signing.time.time', return_value=time.time() + 86401):
            result_registration, error = self.service.verify_registration(token)

        # Assert
        self.assertIsNone(result_registration)
        self.assertEqual(error, 'cancelled')
        self.assertEqual(mail.outbox, [])

    def test_signed_in_rider_is_confirmed_before_the_email_is_sent(self):
        # Arrange
        self.service.register(self.user_detail, self.registration_detail, self.event)
        user = Registration.objects.get(event=self.event).user
        Registration.objects.all().delete()
        states = []

        def record_state(**kwargs):
            states.append(Registration.objects.get(event=self.event).state)

        # Act
        with patch.object(self.service.email_service, 'send_email', side_effect=record_state):
            self.service.register(self.user_detail, self.registration_detail, self.event, acting_user=user)

        # Assert
        self.assertEqual(states, [Registration.STATE_CONFIRMED])


class FirstTimeAttendeeServiceTests(TestCase):
    def setUp(self):
        # Arrange
        self.service = RegistrationService()
        self.user = User.objects.create_user(
            username='ftauser', email='fta@example.com', password='pw',
            first_name='FTA', last_name='User',
        )
        self.user.profile.phone = '+16135552222'
        self.user.profile.email_verified = True
        self.user.profile.save()
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            program=self.program,
            name="Event asks first time",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            ask_first_time_attendee=True,
        )

    def test_register_persists_first_time_attendee_yes(self):
        # Arrange
        user_detail = UserDetail(
            first_name=self.user.first_name, last_name=self.user.last_name,
            email=self.user.email, phone='+16135552222',
        )
        registration_detail = RegistrationDetail(
            ride=None, ride_leader_preference=None, speed_range_preference=None,
            emergency_contact_name=None, emergency_contact_phone=None,
            first_time_attendee=Registration.FirstTimeAttendee.YES,
        )

        # Act
        self.service.register(user_detail, registration_detail, self.event)

        # Assert
        registration = Registration.objects.get(user=self.user, event=self.event)
        self.assertEqual(registration.first_time_attendee, Registration.FirstTimeAttendee.YES)

    def test_register_raises_value_error_when_first_time_attendee_missing(self):
        # Arrange
        user_detail = UserDetail(
            first_name=self.user.first_name, last_name=self.user.last_name,
            email=self.user.email, phone='+16135552222',
        )
        registration_detail = RegistrationDetail(
            ride=None, ride_leader_preference=None, speed_range_preference=None,
            emergency_contact_name=None, emergency_contact_phone=None,
            first_time_attendee=None,
        )

        # Act & Assert
        with self.assertRaises(ValueError):
            self.service.register(user_detail, registration_detail, self.event)


class ProspectiveMemberServiceTests(TestCase):
    def setUp(self):
        # Arrange
        self.service = RegistrationService()
        self.user = User.objects.create_user(
            username='pmuser', email='pm@example.com', password='pw',
            first_name='PM', last_name='User',
        )
        self.user.profile.phone = '+16135552222'
        self.user.profile.email_verified = True
        self.user.profile.save()
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            program=self.program,
            name="Event asks prospective member",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            ask_prospective_member=True,
        )

    def _user_detail(self):
        return UserDetail(
            first_name=self.user.first_name, last_name=self.user.last_name,
            email=self.user.email, phone='+16135552222',
        )

    def test_register_persists_prospective_member_yes(self):
        # Arrange
        registration_detail = RegistrationDetail(
            ride=None, ride_leader_preference=None, speed_range_preference=None,
            emergency_contact_name=None, emergency_contact_phone=None,
            prospective_member=Registration.ProspectiveMember.YES,
        )

        # Act
        self.service.register(self._user_detail(), registration_detail, self.event)

        # Assert
        registration = Registration.objects.get(user=self.user, event=self.event)
        self.assertEqual(registration.prospective_member, Registration.ProspectiveMember.YES)

    def test_register_persists_prospective_member_no(self):
        # Arrange
        registration_detail = RegistrationDetail(
            ride=None, ride_leader_preference=None, speed_range_preference=None,
            emergency_contact_name=None, emergency_contact_phone=None,
            prospective_member=Registration.ProspectiveMember.NO,
        )

        # Act
        self.service.register(self._user_detail(), registration_detail, self.event)

        # Assert
        registration = Registration.objects.get(user=self.user, event=self.event)
        self.assertEqual(registration.prospective_member, Registration.ProspectiveMember.NO)

    def test_register_raises_value_error_when_prospective_member_missing(self):
        # Arrange
        registration_detail = RegistrationDetail(
            ride=None, ride_leader_preference=None, speed_range_preference=None,
            emergency_contact_name=None, emergency_contact_phone=None,
            prospective_member=None,
        )

        # Act & Assert
        with self.assertRaises(ValueError):
            self.service.register(self._user_detail(), registration_detail, self.event)

    def test_register_leaves_prospective_member_not_applicable_when_event_does_not_ask(self):
        # Arrange
        self.event.ask_prospective_member = False
        self.event.save()
        registration_detail = RegistrationDetail(
            ride=None, ride_leader_preference=None, speed_range_preference=None,
            emergency_contact_name=None, emergency_contact_phone=None,
        )

        # Act
        self.service.register(self._user_detail(), registration_detail, self.event)

        # Assert
        registration = Registration.objects.get(user=self.user, event=self.event)
        self.assertEqual(registration.prospective_member, Registration.ProspectiveMember.NOT_APPLICABLE)

    def test_get_event_requirements_reports_prospective_member_flag(self):
        # Arrange
        self.event.ask_prospective_member = True
        self.event.save()

        # Act
        requirements = self.service.get_event_requirements(self.event)

        # Assert
        self.assertTrue(requirements.ask_prospective_member)


class MaskHiddenNamesTestCase(TestCase):
    def setUp(self):
        self.service = RegistrationService()
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            name="Test Event",
            program=self.program,
            starts_at=timezone.now() + datetime.timedelta(days=3),
            registration_closes_at=timezone.now() + datetime.timedelta(days=2),
        )

    def _create_registration(self, email, first_name, last_name, name_visibility=None, with_user=True):
        user = None
        if with_user:
            user = User.objects.create_user(
                username=email,
                email=email,
                first_name=first_name,
                last_name=last_name,
            )
            if name_visibility:
                user.profile.name_visibility = name_visibility
                user.profile.save()

        return Registration.objects.create(
            first_name=first_name,
            last_name=last_name,
            name=f"{first_name} {last_name}",
            email=email,
            event=self.event,
            user=user,
            state=Registration.STATE_CONFIRMED,
        )

    def test_mask_name_with_initials_uses_actual_name(self):
        # Arrange
        registration = self._create_registration('john@example.com', 'John', 'Doe')

        # Act
        first_name, last_name = mask_name_with_initials(registration)

        # Assert
        self.assertEqual(first_name, 'J*')
        self.assertEqual(last_name, 'D*')

    def test_mask_name_with_random_letters_returns_single_capitals(self):
        # Arrange
        registration = self._create_registration('john@example.com', 'John', 'Doe')

        # Act
        first_name, last_name = mask_name_with_random_letters(registration)

        # Assert
        self.assertRegex(first_name, r'^[A-Z]$')
        self.assertRegex(last_name, r'^[A-Z]$')

    def test_mask_name_with_dots_uses_initial_followed_by_dots(self):
        # Arrange
        registration = self._create_registration('john@example.com', 'John', 'Doe')

        # Act
        first_name, last_name = mask_name_with_dots(registration)

        # Assert
        self.assertRegex(first_name, r'^J·{3,6}$')
        self.assertRegex(last_name, r'^D·{3,6}$')

    def test_mask_name_with_dots_is_stable_for_same_name(self):
        # Arrange
        first = self._create_registration('john@example.com', 'John', 'Doe')
        second = self._create_registration('john.b@example.com', 'John', 'Doe')

        # Act
        first_result = mask_name_with_dots(first)
        second_result = mask_name_with_dots(second)

        # Assert
        self.assertEqual(first_result, second_result)

    def test_mask_name_with_dots_does_not_reveal_name_length(self):
        # Arrange
        short_name = self._create_registration('al@example.com', 'Al', 'Ek')
        long_name = self._create_registration('alexandra@example.com', 'Alexandra', 'Ekelundsson')

        # Act
        short_first, short_last = mask_name_with_dots(short_name)
        long_first, long_last = mask_name_with_dots(long_name)

        # Assert
        self.assertNotEqual(len(short_first), len('Al'))
        self.assertNotEqual(len(long_first), len('Alexandra'))
        self.assertNotEqual(len(long_last), len('Ekelundsson'))

    def test_public_name_never_masked(self):
        # Arrange
        registration = self._create_registration('john@example.com', 'John', 'Doe')

        # Act
        self.service.mask_hidden_names([registration], viewer_is_authenticated=False, viewer_is_privileged=False)

        # Assert
        self.assertEqual(registration.name, 'John Doe')

    def test_only_users_name_masked_for_anonymous_viewer(self):
        # Arrange
        registration = self._create_registration(
            'john@example.com', 'John', 'Doe',
            name_visibility=UserProfile.NameVisibility.ONLY_USERS,
        )

        # Act
        self.service.mask_hidden_names([registration], viewer_is_authenticated=False, viewer_is_privileged=False)

        # Assert
        self.assertNotEqual(registration.name, 'John Doe')

    def test_only_users_name_visible_to_authenticated_viewer(self):
        # Arrange
        registration = self._create_registration(
            'john@example.com', 'John', 'Doe',
            name_visibility=UserProfile.NameVisibility.ONLY_USERS,
        )

        # Act
        self.service.mask_hidden_names([registration], viewer_is_authenticated=True, viewer_is_privileged=False)

        # Assert
        self.assertEqual(registration.name, 'John Doe')

    def test_only_required_users_name_masked_for_authenticated_viewer(self):
        # Arrange
        registration = self._create_registration(
            'john@example.com', 'John', 'Doe',
            name_visibility=UserProfile.NameVisibility.ONLY_REQUIRED_USERS,
        )

        # Act
        self.service.mask_hidden_names([registration], viewer_is_authenticated=True, viewer_is_privileged=False)

        # Assert
        self.assertNotEqual(registration.name, 'John Doe')

    def test_only_required_users_name_visible_to_privileged_viewer(self):
        # Arrange
        registration = self._create_registration(
            'john@example.com', 'John', 'Doe',
            name_visibility=UserProfile.NameVisibility.ONLY_REQUIRED_USERS,
        )

        # Act
        self.service.mask_hidden_names([registration], viewer_is_authenticated=True, viewer_is_privileged=True)

        # Assert
        self.assertEqual(registration.name, 'John Doe')

    def test_registration_without_user_masked_for_unprivileged_viewer(self):
        # Arrange
        registration = self._create_registration('john@example.com', 'John', 'Doe', with_user=False)

        # Act
        self.service.mask_hidden_names([registration], viewer_is_authenticated=True, viewer_is_privileged=False)

        # Assert
        self.assertNotEqual(registration.name, 'John Doe')

    def test_registration_without_user_visible_to_privileged_viewer(self):
        # Arrange
        registration = self._create_registration('john@example.com', 'John', 'Doe', with_user=False)

        # Act
        self.service.mask_hidden_names([registration], viewer_is_authenticated=True, viewer_is_privileged=True)

        # Assert
        self.assertEqual(registration.name, 'John Doe')

    def test_masking_does_not_persist_to_database(self):
        # Arrange
        registration = self._create_registration(
            'john@example.com', 'John', 'Doe',
            name_visibility=UserProfile.NameVisibility.ONLY_REQUIRED_USERS,
        )

        # Act
        self.service.mask_hidden_names([registration], viewer_is_authenticated=False, viewer_is_privileged=False)

        # Assert
        registration.refresh_from_db(fields=['name', 'first_name', 'last_name'])
        self.assertEqual(registration.name, 'John Doe')


class AuditLoggingTestCase(TestCase):
    def setUp(self):
        # Arrange
        self.service = RegistrationService()
        self.staff_user = User.objects.create_user(
            username='staffuser', email='staff@example.com', password='password',
        )
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            program=self.program,
            name="Test Event",
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
        )
        mail.outbox = []

    def test_staff_register_creates_audit_event(self):
        # Arrange
        user_detail = UserDetail(
            first_name="Staff", last_name="Added", email="staffadded@example.com", phone="+16135552222",
        )
        registration_detail = RegistrationDetail(
            ride=None, ride_leader_preference=None, speed_range_preference=None,
            emergency_contact_name=None, emergency_contact_phone=None,
        )

        # Act
        addition = self.service.staff_register(user_detail, registration_detail, self.event, self.staff_user)

        # Assert
        audit_event = AuditEvent.objects.get()
        self.assertEqual(audit_event.actor, self.staff_user)
        self.assertEqual(audit_event.action, 'staff_registered')
        self.assertEqual(audit_event.target, addition.registration)
        self.assertFalse(addition.had_signed_up)
        self.assertIsNone(addition.replaced)

    def test_staff_withdraw_creates_audit_event(self):
        # Arrange
        user = User.objects.create_user(username='withdrawme', email='withdrawme@example.com')
        registration = Registration.objects.create(
            user=user, event=self.event, name="Withdraw Me",
            first_name="Withdraw", last_name="Me", email="withdrawme@example.com",
            state=Registration.STATE_SUBMITTED,
        )
        registration.confirm()
        registration.save()

        # Act
        self.service.staff_withdraw(registration, self.staff_user)

        # Assert
        audit_event = AuditEvent.objects.get()
        self.assertEqual(audit_event.actor, self.staff_user)
        self.assertEqual(audit_event.action, 'staff_withdrew')
        self.assertEqual(audit_event.target, registration)

    def test_withdraw_registration_creates_audit_event(self):
        # Arrange
        user = User.objects.create_user(username='selfwithdraw', email='selfwithdraw@example.com')
        registration = Registration.objects.create(
            user=user, event=self.event, name="Self Withdraw",
            first_name="Self", last_name="Withdraw", email="selfwithdraw@example.com",
            state=Registration.STATE_SUBMITTED,
        )
        registration.confirm()
        registration.save()

        # Act
        self.service.withdraw_registration(registration, user)

        # Assert
        audit_event = AuditEvent.objects.get()
        self.assertEqual(audit_event.actor, user)
        self.assertEqual(audit_event.action, 'registration_withdrawn')
        self.assertEqual(audit_event.target, registration)

    def test_withdraw_registration_sends_email_without_blaming_organizer(self):
        # Arrange
        user = User.objects.create_user(username='mailwithdraw', email='mailwithdraw@example.com')
        registration = Registration.objects.create(
            user=user, event=self.event, name="Mail Withdraw",
            first_name="Mail", last_name="Withdraw", email="mailwithdraw@example.com",
            state=Registration.STATE_SUBMITTED,
        )
        registration.confirm()
        registration.save()

        # Act
        self.service.withdraw_registration(registration, user)

        # Assert
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ['mailwithdraw@example.com'])
        self.assertIn('Registration withdrawn for Test Event', message.subject)
        self.assertIn('has been withdrawn', message.body)
        self.assertNotIn('by the event organizer', message.body)

    def test_staff_withdraw_email_still_names_the_organizer(self):
        # Arrange
        user = User.objects.create_user(username='staffmail', email='staffmail@example.com')
        registration = Registration.objects.create(
            user=user, event=self.event, name="Staff Mail",
            first_name="Staff", last_name="Mail", email="staffmail@example.com",
            state=Registration.STATE_SUBMITTED,
        )
        registration.confirm()
        registration.save()

        # Act
        self.service.staff_withdraw(registration, self.staff_user)

        # Assert
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('by the event organizer', mail.outbox[0].body)

    def test_withdraw_registration_rejects_started_event(self):
        # Arrange
        started_event = Event.objects.create(
            program=self.program,
            name="Started Event",
            starts_at=timezone.now() - timezone.timedelta(hours=1),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
        )
        user = User.objects.create_user(username='toolate', email='toolate@example.com')
        registration = Registration.objects.create(
            user=user, event=started_event, name="Too Late",
            first_name="Too", last_name="Late", email="toolate@example.com",
            state=Registration.STATE_SUBMITTED,
        )
        registration.confirm()
        registration.save()

        # Act / Assert
        with self.assertRaises(ValueError):
            self.service.withdraw_registration(registration, user)

        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(
            Registration.objects.get(id=registration.id).state, Registration.STATE_CONFIRMED
        )

    def test_staff_update_registration_creates_audit_event(self):
        # Arrange
        user = User.objects.create_user(username='updateme', email='updateme@example.com')
        registration = Registration.objects.create(
            user=user, event=self.event, name="Update Me",
            first_name="Update", last_name="Me", email="updateme@example.com",
        )

        # Act
        self.service.staff_update_registration(registration, self.staff_user, first_name="Updated")

        # Assert
        audit_event = AuditEvent.objects.get()
        self.assertEqual(audit_event.actor, self.staff_user)
        self.assertEqual(audit_event.action, 'staff_edited')
        self.assertEqual(audit_event.target, registration)

    def test_register_does_not_create_audit_event(self):
        # Arrange
        user_detail = UserDetail(
            first_name="Self", last_name="Serve", email="selfserve@example.com", phone="+16135552222",
        )
        registration_detail = RegistrationDetail(
            ride=None, ride_leader_preference=None, speed_range_preference=None,
            emergency_contact_name=None, emergency_contact_phone=None,
        )

        # Act
        self.service.register(user_detail, registration_detail, self.event)

        # Assert
        self.assertFalse(AuditEvent.objects.exists())

    def test_verify_registration_does_not_create_audit_event(self):
        # Arrange
        request_detail = RequestDetail(ip_address='127.0.0.1', user_agent='Test', authenticated=False)
        user_detail = UserDetail(
            first_name="Verify", last_name="Me", email="verifyme@example.com", phone="+16135552222",
        )
        registration_detail = RegistrationDetail(
            ride=None, ride_leader_preference=None, speed_range_preference=None,
            emergency_contact_name=None, emergency_contact_phone=None,
        )
        self.service.register(user_detail, registration_detail, self.event, request_detail)
        registration = Registration.objects.get(event=self.event)
        signer = TimestampSigner(salt=VERIFICATION_TOKEN_SALT)
        token = signer.sign(str(registration.id))

        # Act
        self.service.verify_registration(token)

        # Assert
        self.assertFalse(AuditEvent.objects.exists())
