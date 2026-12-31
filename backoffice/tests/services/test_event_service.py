import datetime
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone
from django_fsm import TransitionNotAllowed

from audit.models import AuditEvent
from backoffice.models import Event, Forecast, Program, Registration, Ride, Route, SpeedRange
from backoffice.services.event_service import EventService, FIELDS_NOT_DUPLICATED
from backoffice.services.forecast_service import YOW_LOCATION


class BaseEventServiceTest(TestCase):
    def setUp(self):
        # Arrange - Common setup for all test cases
        self.program = Program.objects.create(name="Test Program")
        self.now = timezone.now()

        # Ensure consistent date for testing
        self.today = self.now.date()
        self.yesterday = self.today - timedelta(days=1)
        self.tomorrow = self.today + timedelta(days=1)

        # Create test events
        self._create_test_events()

        # Create service instance
        self.service = EventService()

    def _create_test_events(self):
        # Create visible events
        Event.objects.create(
            program=self.program,
            name="Yesterday",
            starts_at=timezone.make_aware(datetime.datetime.combine(self.yesterday, datetime.datetime.min.time())),
            registration_closes_at=timezone.make_aware(
                datetime.datetime.combine(self.yesterday, datetime.datetime.min.time())),
            state=Event.STATE_LIVE,
        )

        Event.objects.create(
            program=self.program,
            name="Today 00:00",
            starts_at=timezone.make_aware(datetime.datetime.combine(self.today, datetime.datetime.min.time())),
            registration_closes_at=timezone.make_aware(
                datetime.datetime.combine(self.today, datetime.datetime.min.time())),
            state=Event.STATE_LIVE,
        )

        Event.objects.create(
            program=self.program,
            name="Today 23:59",
            starts_at=timezone.make_aware(datetime.datetime.combine(self.today, datetime.time(23, 59))),
            registration_closes_at=timezone.make_aware(datetime.datetime.combine(self.today, datetime.time(23, 59))),
            state=Event.STATE_LIVE,
        )

        Event.objects.create(
            program=self.program,
            name="Tomorrow",
            starts_at=timezone.make_aware(datetime.datetime.combine(self.tomorrow, datetime.datetime.min.time())),
            registration_closes_at=timezone.make_aware(
                datetime.datetime.combine(self.tomorrow, datetime.datetime.min.time())),
            state=Event.STATE_LIVE,
        )

        # Create not visible events
        Event.objects.create(
            program=self.program,
            name="Today 12:00 (Not Visible)",
            starts_at=timezone.make_aware(datetime.datetime.combine(self.today, datetime.time(12, 0))),
            registration_closes_at=timezone.make_aware(datetime.datetime.combine(self.today, datetime.time(12, 0))),
            state=Event.STATE_DRAFT,
        )

        Event.objects.create(
            program=self.program,
            name="Tomorrow (Not Visible)",
            starts_at=timezone.make_aware(datetime.datetime.combine(self.tomorrow, datetime.datetime.min.time())),
            registration_closes_at=timezone.make_aware(
                datetime.datetime.combine(self.tomorrow, datetime.datetime.min.time())),
            state=Event.STATE_DRAFT,
        )


class FetchEventsTests(BaseEventServiceTest):
    def test_with_only_visible_events(self):
        # Arrange
        # (Setup is done in the base class)

        # Act
        result = self.service.fetch_events()

        # Assert
        self.assertEqual(4, result.count(), "Should return only visible events")

    def test_with_all_visibility(self):
        # Arrange
        # (Setup is done in the base class)

        # Act
        result = self.service.fetch_events(only_visible=False)

        # Assert
        self.assertEqual(6, result.count(), "Should return all events regardless of visibility")


class FetchUpcomingEventsLocalDayTests(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name='Test Program')
        self.service = EventService()

    def _create_event(self, name, starts_at):
        return Event.objects.create(
            program=self.program,
            name=name,
            starts_at=starts_at,
            registration_closes_at=starts_at - timedelta(hours=1),
            state=Event.STATE_LIVE,
        )

    def _now_at_local_hour(self, hour):
        local = timezone.localtime(timezone.now()).replace(
            hour=hour, minute=0, second=0, microsecond=0
        )
        return local.astimezone(datetime.timezone.utc)

    def test_event_earlier_today_stays_upcoming_late_in_the_local_evening(self):
        # Arrange
        now = self._now_at_local_hour(23)
        event = self._create_event('Morning ride', now - timedelta(hours=14))

        # Act
        with patch('backoffice.services.event_service.timezone.now', return_value=now):
            result = list(self.service.fetch_upcoming_events())

        # Assert
        self.assertIn(event, result)

    @override_settings(TIME_ZONE='America/Vancouver')
    def test_event_earlier_today_stays_upcoming_in_a_western_timezone(self):
        # Arrange
        now = self._now_at_local_hour(23)
        event = self._create_event('Morning ride', now - timedelta(hours=14))

        # Act
        with patch('backoffice.services.event_service.timezone.now', return_value=now):
            result = list(self.service.fetch_upcoming_events())

        # Assert
        self.assertIn(event, result)

    def test_event_from_the_previous_local_day_is_not_upcoming(self):
        # Arrange
        now = self._now_at_local_hour(23)
        event = self._create_event('Yesterday ride', now - timedelta(hours=25))

        # Act
        with patch('backoffice.services.event_service.timezone.now', return_value=now):
            result = list(self.service.fetch_upcoming_events())

        # Assert
        self.assertNotIn(event, result)


class FetchUpcomingEventsTests(BaseEventServiceTest):
    def test_with_only_visible_events(self):
        # Arrange
        # (Setup is done in the base class)

        # Act
        result = self.service.fetch_upcoming_events(current_date=self.today)

        # Assert
        self.assertEqual(3, result.count(), "Should return only visible upcoming events")

    def test_with_all_visibility(self):
        # Arrange
        # (Setup is done in the base class)

        # Act
        result = self.service.fetch_upcoming_events(only_visible=False, current_date=self.today)

        # Assert
        self.assertEqual(5, result.count(), "Should return all upcoming events regardless of visibility")


class FetchEventsForMonthTests(BaseEventServiceTest):
    def setUp(self):
        super().setUp()

        # Create additional events for specific month testing
        # Events in January 2024
        jan_first = datetime.date(2024, 1, 1)
        jan_last = datetime.date(2024, 1, 31)
        jan_middle = datetime.date(2024, 1, 15)

        Event.objects.create(
            program=self.program,
            name="January First",
            starts_at=timezone.make_aware(datetime.datetime.combine(jan_first, datetime.datetime.min.time())),
            registration_closes_at=timezone.make_aware(
                datetime.datetime.combine(jan_first, datetime.datetime.min.time())),
            state=Event.STATE_LIVE,
        )

        Event.objects.create(
            program=self.program,
            name="January Last",
            starts_at=timezone.make_aware(datetime.datetime.combine(jan_last, datetime.datetime.min.time())),
            registration_closes_at=timezone.make_aware(
                datetime.datetime.combine(jan_last, datetime.datetime.min.time())),
            state=Event.STATE_LIVE,
        )

        Event.objects.create(
            program=self.program,
            name="January Middle",
            starts_at=timezone.make_aware(datetime.datetime.combine(jan_middle, datetime.datetime.min.time())),
            registration_closes_at=timezone.make_aware(
                datetime.datetime.combine(jan_middle, datetime.datetime.min.time())),
            state=Event.STATE_LIVE,
        )

        # Event in February 2024 (should not be included in January tests)
        feb_first = datetime.date(2024, 2, 1)
        Event.objects.create(
            program=self.program,
            name="February First",
            starts_at=timezone.make_aware(datetime.datetime.combine(feb_first, datetime.datetime.min.time())),
            registration_closes_at=timezone.make_aware(
                datetime.datetime.combine(feb_first, datetime.datetime.min.time())),
            state=Event.STATE_LIVE,
        )

        # Not visible event in January
        Event.objects.create(
            program=self.program,
            name="January Hidden",
            starts_at=timezone.make_aware(datetime.datetime.combine(jan_middle, datetime.datetime.min.time())),
            registration_closes_at=timezone.make_aware(
                datetime.datetime.combine(jan_middle, datetime.datetime.min.time())),
            state=Event.STATE_DRAFT,
        )

        # Archived event in January
        Event.objects.create(
            program=self.program,
            name="January Archived",
            starts_at=timezone.make_aware(datetime.datetime.combine(jan_middle, datetime.datetime.min.time())),
            registration_closes_at=timezone.make_aware(
                datetime.datetime.combine(jan_middle, datetime.datetime.min.time())),
            state=Event.STATE_ARCHIVED,
        )

    def test_fetch_events_for_month_with_only_visible(self):
        # Arrange
        # (Setup is done in setUp method)

        # Act
        result = self.service.fetch_events_for_month(2024, 1)

        # Assert
        self.assertEqual(3, result.count(), "Should return only visible events for January 2024")
        event_names = [event.name for event in result]
        self.assertIn("January First", event_names)
        self.assertIn("January Last", event_names)
        self.assertIn("January Middle", event_names)
        self.assertNotIn("February First", event_names)
        self.assertNotIn("January Hidden", event_names)
        self.assertNotIn("January Archived", event_names)

    def test_fetch_events_for_month_with_all_visibility(self):
        # Arrange
        # (Setup is done in setUp method)

        # Act
        result = self.service.fetch_events_for_month(2024, 1, only_visible=False)

        # Assert
        self.assertEqual(4, result.count(),
                         "Should return all non-archived events for January 2024 regardless of visibility")
        event_names = [event.name for event in result]
        self.assertIn("January First", event_names)
        self.assertIn("January Last", event_names)
        self.assertIn("January Middle", event_names)
        self.assertIn("January Hidden", event_names)
        self.assertNotIn("February First", event_names)
        self.assertNotIn("January Archived", event_names)

    def test_fetch_events_for_month_with_archived(self):
        # Arrange
        # (Setup is done in setUp method)

        # Act
        result = self.service.fetch_events_for_month(2024, 1, include_archived=True, only_visible=False)

        # Assert
        self.assertEqual(5, result.count(), "Should return all events for January 2024 including archived")
        event_names = [event.name for event in result]
        self.assertIn("January First", event_names)
        self.assertIn("January Last", event_names)
        self.assertIn("January Middle", event_names)
        self.assertIn("January Hidden", event_names)
        self.assertIn("January Archived", event_names)
        self.assertNotIn("February First", event_names)

    def test_fetch_events_for_month_leap_year_february(self):
        # Arrange - Create event on Feb 29, 2024 (leap year)
        feb_29 = datetime.date(2024, 2, 29)
        Event.objects.create(
            program=self.program,
            name="Leap Day Event",
            starts_at=timezone.make_aware(datetime.datetime.combine(feb_29, datetime.datetime.min.time())),
            registration_closes_at=timezone.make_aware(datetime.datetime.combine(feb_29, datetime.datetime.min.time())),
            state=Event.STATE_LIVE,
        )

        # Act
        result = self.service.fetch_events_for_month(2024, 2)

        # Assert
        self.assertEqual(2, result.count(), "Should include events on leap day")
        event_names = [event.name for event in result]
        self.assertIn("February First", event_names)
        self.assertIn("Leap Day Event", event_names)

    def test_fetch_events_for_month_empty_month(self):
        # Arrange
        # (No events in March 2024)

        # Act
        result = self.service.fetch_events_for_month(2024, 3)

        # Assert
        self.assertEqual(0, result.count(), "Should return no events for empty month")

    def test_fetch_events_for_month_includes_all_day_event_spanning_into_month(self):
        # Arrange - all-day event starts Jan 30, ends Feb 2
        Event.objects.create(
            program=self.program,
            name="Cross Month All Day",
            all_day=True,
            starts_at=timezone.make_aware(datetime.datetime(2024, 1, 30, 0, 0, 0)),
            ends_at=timezone.make_aware(datetime.datetime(2024, 2, 2, 23, 59, 59)),
            registration_enabled=False,
            state=Event.STATE_LIVE,
        )

        # Act
        result = self.service.fetch_events_for_month(2024, 2)

        # Assert
        event_names = [event.name for event in result]
        self.assertIn("Cross Month All Day", event_names,
                      "All-day event spanning previous month should appear in target month")

    def test_fetch_events_for_month_excludes_timed_event_starting_previous_month(self):
        # Arrange - non-all-day event with ends_at extending into Feb
        Event.objects.create(
            program=self.program,
            name="Cross Month Timed",
            all_day=False,
            starts_at=timezone.make_aware(datetime.datetime(2024, 1, 30, 22, 0, 0)),
            ends_at=timezone.make_aware(datetime.datetime(2024, 2, 1, 2, 0, 0)),
            registration_closes_at=timezone.make_aware(datetime.datetime(2024, 1, 30, 22, 0, 0)),
            state=Event.STATE_LIVE,
        )

        # Act
        result = self.service.fetch_events_for_month(2024, 2)

        # Assert
        event_names = [event.name for event in result]
        self.assertNotIn("Cross Month Timed", event_names,
                         "Timed events are not expanded across days; should only appear in start month")


class DuplicateEventTestCase(TestCase):
    def setUp(self):
        self.service = EventService()
        self.program = Program.objects.create(name="Test Program")
        self.route1 = Route.objects.create(name="Route 1")
        self.route2 = Route.objects.create(name="Route 2")
        self.speed_range_slow = SpeedRange.objects.create(lower_limit=15, upper_limit=20)
        self.speed_range_fast = SpeedRange.objects.create(lower_limit=25, upper_limit=30)

        self.base_start_time = timezone.make_aware(
            datetime.datetime(2025, 6, 15, 9, 0, 0)
        )
        self.base_end_time = self.base_start_time + datetime.timedelta(hours=3)
        self.base_registration_close = self.base_start_time - datetime.timedelta(hours=2)

        self.source_event = Event.objects.create(
            program=self.program,
            name="Original Event",
            state=Event.STATE_LIVE,
            location="Test Location",
            location_url="https://maps.example.com/test",
            starts_at=self.base_start_time,
            ends_at=self.base_end_time,
            registration_closes_at=self.base_registration_close,
            external_registration_url="https://external.example.com",
            registration_limit=50,
            description="Original description",
            virtual=True,
            ride_leaders_wanted=True,
            requires_emergency_contact=True,
            requires_membership=True,
            organizer_email="organizer@example.com",
        )

        self.ride1 = Ride.objects.create(
            event=self.source_event,
            name="Ride A",
            description="Ride A description",
            route=self.route1,
            ordering=0,
        )
        self.ride1.speed_ranges.add(self.speed_range_slow)

        self.ride2 = Ride.objects.create(
            event=self.source_event,
            name="Ride B",
            description="Ride B description",
            route=self.route2,
            ordering=1,
        )
        self.ride2.speed_ranges.add(self.speed_range_slow, self.speed_range_fast)

    def test_duplicate_event_copies_basic_fields(self):
        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event Name", new_date
        )

        self.assertEqual(new_event.name, "New Event Name")
        self.assertEqual(new_event.program, self.program)
        self.assertEqual(new_event.location, "Test Location")
        self.assertEqual(new_event.location_url, "https://maps.example.com/test")
        self.assertEqual(new_event.external_registration_url, "https://external.example.com")
        self.assertEqual(new_event.registration_limit, 50)
        self.assertEqual(new_event.description, "Original description")
        self.assertEqual(new_event.virtual, True)
        self.assertEqual(new_event.ride_leaders_wanted, True)
        self.assertEqual(new_event.requires_emergency_contact, True)
        self.assertEqual(new_event.requires_membership, True)
        self.assertEqual(new_event.organizer_email, "organizer@example.com")

    def test_duplicate_event_copies_registration_question_flags(self):
        # Arrange
        self.source_event.ask_first_time_attendee = True
        self.source_event.ask_prospective_member = True
        self.source_event.save()
        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        # Act
        new_event = self.service.duplicate_event(
            self.source_event, "New Event Name", new_date
        )

        # Assert
        self.assertTrue(new_event.ask_first_time_attendee)
        self.assertTrue(new_event.ask_prospective_member)

    def test_duplicate_event_preserves_live_state(self):
        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        self.assertEqual(new_event.state, Event.STATE_LIVE)

    def test_duplicate_event_preserves_announced_state(self):
        self.source_event.announce()
        self.source_event.save()

        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        self.assertEqual(new_event.state, Event.STATE_ANNOUNCED)

    def test_duplicate_event_preserves_draft_state(self):
        self.source_event.draft()
        self.source_event.save()

        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        self.assertEqual(new_event.state, Event.STATE_DRAFT)

    def test_duplicate_event_defaults_cancelled_to_draft(self):
        self.source_event.cancel()
        self.source_event.save()

        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        self.assertEqual(new_event.state, Event.STATE_DRAFT)

    def test_duplicate_event_defaults_archived_to_draft(self):
        self.source_event.cancel()
        self.source_event.save()
        self.source_event.archive()
        self.source_event.save()

        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        self.assertEqual(new_event.state, Event.STATE_DRAFT)

    def test_duplicate_event_inherits_same_times(self):
        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        self.assertEqual(new_event.starts_at.time(), self.source_event.starts_at.time())
        self.assertEqual(new_event.ends_at.time(), self.source_event.ends_at.time())
        self.assertEqual(new_event.starts_at.date(), new_date)
        self.assertEqual(new_event.ends_at.date(), new_date)

    def test_duplicate_event_preserves_multi_day_span(self):
        self.source_event.ends_at = self.source_event.starts_at + datetime.timedelta(days=2, hours=3)
        self.source_event.save()

        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        original_duration = self.source_event.ends_at - self.source_event.starts_at
        new_duration = new_event.ends_at - new_event.starts_at
        self.assertEqual(new_duration, original_duration)
        self.assertEqual(new_event.ends_at.date(), new_date + datetime.timedelta(days=2))

    def test_duplicate_event_inherits_registration_closes_at_time(self):
        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        self.assertEqual(
            new_event.registration_closes_at.time(),
            self.source_event.registration_closes_at.time()
        )
        expected_reg_close_date = self.source_event.registration_closes_at.date() + datetime.timedelta(days=7)
        self.assertEqual(new_event.registration_closes_at.date(), expected_reg_close_date)

    def test_duplicate_event_handles_null_ends_at(self):
        self.source_event.ends_at = None
        self.source_event.save()

        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        self.assertIsNone(new_event.ends_at)

    def test_duplicate_event_creates_new_event_object(self):
        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        self.assertNotEqual(new_event.pk, self.source_event.pk)
        self.assertEqual(Event.objects.count(), 2)

    def test_duplicate_event_deep_copies_rides(self):
        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        self.assertEqual(new_event.ride_set.count(), 2)
        self.assertEqual(Ride.objects.count(), 4)

        new_rides = list(new_event.ride_set.all())
        original_ride_pks = [self.ride1.pk, self.ride2.pk]
        for new_ride in new_rides:
            self.assertNotIn(new_ride.pk, original_ride_pks)

    def test_duplicate_event_copies_ride_fields(self):
        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        new_rides = list(new_event.ride_set.order_by('ordering'))
        self.assertEqual(new_rides[0].name, "Ride A")
        self.assertEqual(new_rides[0].description, "Ride A description")
        self.assertEqual(new_rides[0].ordering, 0)
        self.assertEqual(new_rides[1].name, "Ride B")
        self.assertEqual(new_rides[1].description, "Ride B description")
        self.assertEqual(new_rides[1].ordering, 1)

    def test_duplicate_event_rides_reference_same_routes(self):
        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        new_rides = list(new_event.ride_set.order_by('ordering'))
        self.assertEqual(new_rides[0].route, self.route1)
        self.assertEqual(new_rides[1].route, self.route2)
        self.assertEqual(Route.objects.count(), 2)

    def test_duplicate_event_rides_have_same_speed_range_associations(self):
        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        new_rides = list(new_event.ride_set.order_by('ordering'))

        self.assertEqual(list(new_rides[0].speed_ranges.all()), [self.speed_range_slow])
        self.assertEqual(
            set(new_rides[1].speed_ranges.all()),
            {self.speed_range_slow, self.speed_range_fast}
        )
        self.assertEqual(SpeedRange.objects.count(), 2)

    def test_duplicate_event_does_not_copy_registrations(self):
        user = User.objects.create_user(username="testuser", email="test@example.com")
        Registration.objects.create(
            event=self.source_event,
            name="Test User",
            email="test@example.com",
            user=user,
        )

        new_date = self.base_start_time.date() + datetime.timedelta(days=7)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        self.assertEqual(self.source_event.registration_set.count(), 1)
        self.assertEqual(new_event.registration_set.count(), 0)

    def test_duplicate_event_accepts_date_object(self):
        new_date = datetime.date(2025, 7, 1)

        new_event = self.service.duplicate_event(
            self.source_event, "New Event", new_date
        )

        self.assertEqual(new_event.starts_at.date(), new_date)


class DuplicateEventScheduleTests(TestCase):
    def setUp(self):
        self.service = EventService()
        self.program = Program.objects.create(name='Test Program')

    def _local(self, *parts):
        return timezone.make_aware(datetime.datetime(*parts))

    def _create_event(self, starts_at, **fields):
        event = Event.objects.create(
            **{'program': self.program, 'name': 'Ride', 'starts_at': starts_at,
               'registration_closes_at': starts_at, **fields})
        return Event.objects.get(pk=event.pk)

    def _duplicate(self, event, *new_date):
        duplicate = self.service.duplicate_event(event, 'Copy', datetime.date(*new_date))
        return Event.objects.get(pk=duplicate.pk)

    def test_evening_event_lands_on_the_chosen_date(self):
        for hour in (0, 9, 19, 20, 23):
            with self.subTest(hour=hour):
                # Arrange
                event = self._create_event(self._local(2027, 1, 5, hour))

                # Act
                duplicate = self._duplicate(event, 2027, 1, 12)

                # Assert
                self.assertEqual(duplicate.starts_at, self._local(2027, 1, 12, hour))

    def test_time_of_day_is_kept_when_clocks_go_forward(self):
        # Arrange
        event = self._create_event(
            self._local(2027, 3, 4, 9), ends_at=self._local(2027, 3, 4, 12),
            registration_closes_at=self._local(2027, 3, 3, 20))

        # Act
        duplicate = self._duplicate(event, 2027, 4, 1)

        # Assert
        self.assertEqual(duplicate.starts_at, self._local(2027, 4, 1, 9))
        self.assertEqual(duplicate.ends_at, self._local(2027, 4, 1, 12))
        self.assertEqual(duplicate.registration_closes_at, self._local(2027, 3, 31, 20))

    def test_time_of_day_is_kept_when_clocks_go_back(self):
        # Arrange
        event = self._create_event(self._local(2027, 10, 28, 9))

        # Act
        duplicate = self._duplicate(event, 2027, 11, 11)

        # Assert
        self.assertEqual(duplicate.starts_at, self._local(2027, 11, 11, 9))

    def test_event_can_be_duplicated_to_an_earlier_or_the_same_date(self):
        # Arrange
        event = self._create_event(self._local(2027, 6, 10, 20))

        # Act
        earlier = self._duplicate(event, 2027, 6, 3)
        same = self._duplicate(event, 2027, 6, 10)

        # Assert
        self.assertEqual(earlier.starts_at, self._local(2027, 6, 3, 20))
        self.assertEqual(same.starts_at, event.starts_at)

    def test_all_day_event_stays_all_day(self):
        # Arrange
        event = self._create_event(
            self._local(2027, 6, 4, 0), ends_at=self._local(2027, 6, 6, 23, 59), all_day=True)

        # Act
        duplicate = self._duplicate(event, 2027, 7, 2)

        # Assert
        self.assertTrue(duplicate.all_day)
        self.assertEqual(duplicate.day_span, 3)

    def test_registration_stays_switched_off(self):
        # Arrange
        event = self._create_event(
            self._local(2027, 6, 4, 9), registration_enabled=False, registration_closes_at=None)

        # Act
        duplicate = self._duplicate(event, 2027, 6, 11)

        # Assert
        self.assertFalse(duplicate.registration_enabled)
        self.assertIsNone(duplicate.registration_closes_at)
        self.assertFalse(duplicate.registration_open)


class DuplicateEventFieldTests(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name='Test Program')
        self.starts_at = timezone.now() + datetime.timedelta(days=3)

    def test_every_field_is_copied_unless_listed(self):
        # Arrange
        source = Event.objects.create(
            program=self.program, name='Source', starts_at=self.starts_at,
            ends_at=self.starts_at + datetime.timedelta(days=1), registration_closes_at=self.starts_at,
            location='Park', location_url='https://example.com/map', registration_limit=7,
            external_registration_url='https://example.com/register', description='<p>Hello</p>',
            virtual=True, ride_leaders_wanted=False, requires_emergency_contact=False,
            requires_membership=False, ask_first_time_attendee=True, ask_prospective_member=True,
            registration_enabled=False, all_day=True, organizer_email='organizer@example.com',
        )
        copied = [f for f in Event._meta.concrete_fields if f.name not in FIELDS_NOT_DUPLICATED]

        # Act
        duplicate = EventService().duplicate_event(source, 'Copy', datetime.date(2027, 5, 1))
        duplicate = Event.objects.get(pk=duplicate.pk)

        # Assert
        for field in copied:
            with self.subTest(field=field.name):
                self.assertNotEqual(getattr(source, field.name), field.get_default())
                self.assertEqual(getattr(duplicate, field.name), getattr(source, field.name))

    def test_history_of_the_source_is_not_copied(self):
        # Arrange
        source = Event.objects.create(
            program=self.program, name='Source', starts_at=self.starts_at, registration_closes_at=self.starts_at,
            rescheduled_at=timezone.now(), reschedule_reason='Rain', previous_starts_at=self.starts_at,
            previous_ends_at=self.starts_at, legacy=True, legacy_event_id='123', cancellation_reason='Snow')
        source.cancel()
        source.save()
        source.archival_reason = 'Old'
        source.archive()
        source.save()

        # Act
        duplicate = EventService().duplicate_event(source, 'Copy', datetime.date(2027, 5, 1))

        # Assert
        self.assertEqual(duplicate.state, Event.STATE_DRAFT)
        self.assertFalse(duplicate.legacy)
        for name in ('cancelled_at', 'rescheduled_at', 'previous_starts_at', 'previous_ends_at', 'archived_at'):
            self.assertIsNone(getattr(duplicate, name), name)
        for name in ('cancellation_reason', 'reschedule_reason', 'archival_reason', 'legacy_event_id'):
            self.assertEqual(getattr(duplicate, name), '', name)

    def test_nothing_is_created_when_copying_rides_fails(self):
        # Arrange
        source = Event.objects.create(program=self.program, name='Source', starts_at=self.starts_at)

        # Act
        with patch.object(EventService, '_copy_rides', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                EventService().duplicate_event(source, 'Copy', datetime.date(2027, 5, 1))

        # Assert
        self.assertFalse(Event.objects.filter(name='Copy').exists())


class FetchUpcomingEventsQueryFilterTests(TestCase):
    def setUp(self):
        self.road = Program.objects.create(name='Road')
        self.gravel = Program.objects.create(name='Gravel')
        tomorrow = timezone.now() + timedelta(days=1)
        self.road_event = Event.objects.create(
            program=self.road, name='Tuesday Morning Ride',
            starts_at=tomorrow, state=Event.STATE_LIVE,
        )
        self.gravel_event = Event.objects.create(
            program=self.gravel, name='Weekend Explorer',
            starts_at=tomorrow + timedelta(days=1), state=Event.STATE_LIVE,
        )
        self.service = EventService()

    def test_query_filters_by_event_name(self):
        result = list(self.service.fetch_upcoming_events(query='Tuesday'))

        self.assertIn(self.road_event, result)
        self.assertNotIn(self.gravel_event, result)

    def test_query_filters_by_program_name(self):
        result = list(self.service.fetch_upcoming_events(query='Gravel'))

        self.assertIn(self.gravel_event, result)
        self.assertNotIn(self.road_event, result)

    def test_query_is_case_insensitive(self):
        result = list(self.service.fetch_upcoming_events(query='tuesday'))

        self.assertIn(self.road_event, result)

    def test_query_with_no_match_returns_empty(self):
        result = list(self.service.fetch_upcoming_events(query='Nonexistent'))

        self.assertEqual([], result)

    def test_no_query_returns_all_events(self):
        result = list(self.service.fetch_upcoming_events())

        self.assertIn(self.road_event, result)
        self.assertIn(self.gravel_event, result)

    def test_query_matching_both_name_and_program_does_not_duplicate(self):
        Event.objects.create(
            program=self.road, name='Road Special',
            starts_at=timezone.now() + timedelta(days=3), state=Event.STATE_LIVE,
        )

        result = list(self.service.fetch_upcoming_events(query='Road'))

        road_events = [e for e in result if e.name == 'Road Special']
        self.assertEqual(1, len(road_events))


class FetchEventsForMonthQueryFilterTests(TestCase):
    def setUp(self):
        self.road = Program.objects.create(name='Road')
        self.gravel = Program.objects.create(name='Gravel')
        self.road_event = Event.objects.create(
            program=self.road, name='Club Ride',
            starts_at=timezone.make_aware(datetime.datetime(2024, 1, 10, 9, 0)),
            state=Event.STATE_LIVE,
        )
        self.gravel_event = Event.objects.create(
            program=self.gravel, name='Trail Blast',
            starts_at=timezone.make_aware(datetime.datetime(2024, 1, 20, 9, 0)),
            state=Event.STATE_LIVE,
        )
        self.service = EventService()

    def test_query_filters_by_event_name(self):
        result = list(self.service.fetch_events_for_month(2024, 1, query='Club'))

        self.assertIn(self.road_event, result)
        self.assertNotIn(self.gravel_event, result)

    def test_query_filters_by_program_name(self):
        result = list(self.service.fetch_events_for_month(2024, 1, query='Gravel'))

        self.assertIn(self.gravel_event, result)
        self.assertNotIn(self.road_event, result)

    def test_query_with_no_match_returns_empty(self):
        result = list(self.service.fetch_events_for_month(2024, 1, query='Nonexistent'))

        self.assertEqual([], result)

    def test_no_query_returns_all_events_in_month(self):
        result = list(self.service.fetch_events_for_month(2024, 1))

        self.assertIn(self.road_event, result)
        self.assertIn(self.gravel_event, result)


def _mock_response(payload):
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def _hour_range(start, end, hours_before=0):
    hours = []
    hour = start - timedelta(hours=hours_before)
    while hour <= end:
        hours.append(hour)
        hour += timedelta(hours=1)
    return hours


def _mock_get(start, end):
    weather_hours = _hour_range(start, end)
    weather_payload = {
        'utc_offset_seconds': 0,
        'hourly': {
            'time': [h.strftime('%Y-%m-%dT%H:%M') for h in weather_hours],
            'weather_code': [0] * len(weather_hours),
            'temperature_2m': [10.0] * len(weather_hours),
        },
    }
    air_quality_hours = _hour_range(start, end, hours_before=2)
    air_quality_payload = {
        'utc_offset_seconds': 0,
        'hourly': {
            'time': [h.strftime('%Y-%m-%dT%H:%M') for h in air_quality_hours],
            'pm2_5': [8.0] * len(air_quality_hours),
            'nitrogen_dioxide': [15.0] * len(air_quality_hours),
            'ozone': [60.0] * len(air_quality_hours),
        },
    }

    def side_effect(url, **kwargs):
        if 'air-quality' in url:
            return _mock_response(air_quality_payload)
        return _mock_response(weather_payload)

    return side_effect


class EventServiceForecastTestCase(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name='Test Program')
        self.service = EventService()
        self.starts_at = (timezone.now() + timedelta(days=1)).replace(
            minute=0, second=0, microsecond=0
        )
        self.latitude, self.longitude = YOW_LOCATION

    def _create_event(self, name='Test Event', starts_at=None, ends_at=None, virtual=False):
        starts_at = starts_at or self.starts_at
        return Event.objects.create(
            program=self.program,
            name=name,
            description='Description',
            starts_at=starts_at,
            ends_at=ends_at,
            registration_closes_at=starts_at - timedelta(hours=1),
            virtual=virtual,
        )

    def _create_forecast(self, start_time=None, end_time=None):
        start_time = start_time or self.starts_at
        return Forecast.objects.create(
            latitude=self.latitude,
            longitude=self.longitude,
            start_time=start_time,
            end_time=end_time or start_time + timedelta(hours=1),
            hourly=[{
                'time': start_time.isoformat(),
                'condition': 'sun',
                'temperature': 10,
                'aqhi': 3,
            }],
        )

    def test_fetch_forecasts_returns_fresh_forecasts_by_event_id(self):
        # Arrange
        event = self._create_event()
        forecast = self._create_forecast()

        # Act
        forecasts = self.service.fetch_forecasts([event])

        # Assert
        self.assertEqual(forecasts, {event.id: forecast})

    def test_fetch_forecasts_omits_events_with_only_stale_data(self):
        # Arrange
        event = self._create_event()
        forecast = self._create_forecast()
        Forecast.objects.filter(pk=forecast.pk).update(
            prepared_at=timezone.now() - timedelta(hours=7)
        )

        # Act
        forecasts = self.service.fetch_forecasts([event])

        # Assert
        self.assertEqual(forecasts, {})

    def test_fetch_forecasts_groups_events_sharing_a_window(self):
        # Arrange
        first = self._create_event('First', self.starts_at + timedelta(minutes=1))
        second = self._create_event('Second', self.starts_at + timedelta(minutes=55))
        forecast = self._create_forecast(end_time=self.starts_at + timedelta(hours=2))

        # Act
        forecasts = self.service.fetch_forecasts([first, second])

        # Assert
        self.assertEqual(forecasts, {first.id: forecast, second.id: forecast})

    def test_fetch_forecasts_skips_virtual_events(self):
        # Arrange
        event = self._create_event(virtual=True)
        self._create_forecast()

        # Act
        forecasts = self.service.fetch_forecasts([event])

        # Assert
        self.assertEqual(forecasts, {})

    def test_fetch_forecasts_never_calls_the_forecast_api(self):
        # Arrange
        event = self._create_event()

        with patch('backoffice.services.forecast_service.requests.get') as mock_get:
            # Act
            self.service.fetch_forecasts([event])

        # Assert
        mock_get.assert_not_called()

    def test_fetch_forecast_returns_the_forecast_for_a_single_event(self):
        # Arrange
        event = self._create_event()
        forecast = self._create_forecast()

        # Act
        result = self.service.fetch_forecast(event)

        # Assert
        self.assertEqual(result, forecast)

    def test_fetch_forecast_returns_none_for_virtual_event(self):
        # Arrange
        event = self._create_event(virtual=True)
        self._create_forecast()

        # Act
        result = self.service.fetch_forecast(event)

        # Assert
        self.assertIsNone(result)

    def test_refresh_forecasts_fetches_once_per_shared_window(self):
        # Arrange
        first = self._create_event('First', self.starts_at + timedelta(minutes=1))
        second = self._create_event('Second', self.starts_at + timedelta(minutes=55))

        with patch('backoffice.services.forecast_service.requests.get') as mock_get:
            mock_get.side_effect = _mock_get(self.starts_at, self.starts_at + timedelta(hours=2))

            # Act
            refreshed = self.service.refresh_forecasts([first, second])

        # Assert
        self.assertEqual(refreshed, 1)
        self.assertEqual(Forecast.objects.count(), 1)

    def test_refresh_forecasts_skips_virtual_events(self):
        # Arrange
        event = self._create_event(virtual=True)

        with patch('backoffice.services.forecast_service.requests.get') as mock_get:
            # Act
            refreshed = self.service.refresh_forecasts([event])

        # Assert
        self.assertEqual(refreshed, 0)
        mock_get.assert_not_called()

    def test_fetch_events_within_forecast_horizon_covers_the_next_seven_days(self):
        # Arrange
        soon = self._create_event('Soon', timezone.now() + timedelta(days=1))
        edge = self._create_event('Edge', timezone.now() + timedelta(days=6, hours=23))
        self._create_event('Beyond', timezone.now() + timedelta(days=8))
        self._create_event('Virtual', timezone.now() + timedelta(days=1), virtual=True)

        # Act
        events = list(self.service.fetch_events_within_forecast_horizon())

        # Assert
        self.assertEqual(events, [soon, edge])

    def test_fetch_events_within_forecast_horizon_excludes_past_and_hidden_events(self):
        # Arrange
        upcoming = self._create_event('Upcoming', timezone.now() + timedelta(days=1))
        self._create_event('Past', timezone.now() - timedelta(days=1))
        draft = self._create_event('Draft', timezone.now() + timedelta(days=2))
        Event.objects.filter(pk=draft.pk).update(state=Event.STATE_DRAFT)
        archived = self._create_event('Archived', timezone.now() + timedelta(days=2))
        Event.objects.filter(pk=archived.pk).update(state=Event.STATE_ARCHIVED)

        # Act
        events = list(self.service.fetch_events_within_forecast_horizon())

        # Assert
        self.assertEqual(events, [upcoming])

    def test_fetch_forecast_history_returns_forecasts_for_event_window_newest_first(self):
        # Arrange
        event = self._create_event()
        older = self._create_forecast()
        Forecast.objects.filter(pk=older.pk).update(
            prepared_at=timezone.now() - timedelta(minutes=30)
        )
        newer = self._create_forecast()

        # Act
        forecasts = list(self.service.fetch_forecast_history(event))

        # Assert
        self.assertEqual(forecasts, [newer, older])

    def test_fetch_forecast_history_returns_empty_for_virtual_event(self):
        # Arrange
        event = self._create_event(virtual=True)
        self._create_forecast()

        # Act
        forecasts = list(self.service.fetch_forecast_history(event))

        # Assert
        self.assertEqual(forecasts, [])

    def test_fetch_forecast_history_uses_event_duration(self):
        # Arrange
        event = self._create_event(ends_at=self.starts_at + timedelta(hours=3))
        self._create_forecast(end_time=self.starts_at + timedelta(hours=3))

        # Act
        forecasts = list(self.service.fetch_forecast_history(event))

        # Assert
        self.assertEqual(len(forecasts), 1)


class EventStateChangeTests(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name='Test Program')
        self.user = User.objects.create_user(username='staff', email='staff@example.com', is_staff=True)
        self.event = Event.objects.create(
            program=self.program, name='Ride', starts_at=timezone.now() + timedelta(days=2),
            registration_closes_at=timezone.now() + timedelta(days=1))
        self.service = EventService()

    def _register(self):
        Registration.objects.create(
            event=self.event, name='Rider', email='rider@example.com', state=Registration.STATE_CONFIRMED)

    def test_change_state_is_saved_and_recorded(self):
        # Act
        self.service.change_state(self.event, Event.STATE_DRAFT, self.user)

        # Assert
        self.assertEqual(Event.objects.get(pk=self.event.pk).state, Event.STATE_DRAFT)
        self.assertEqual(AuditEvent.objects.get().action, 'hidden')

    def test_change_state_refuses_cancelling_and_archiving(self):
        for state in (Event.STATE_CANCELLED, Event.STATE_ARCHIVED, ''):
            with self.subTest(state=state), self.assertRaises(ValueError):
                # Act & Assert
                self.service.change_state(self.event, state, self.user)

    def test_event_cancelled_after_it_was_loaded_stays_cancelled(self):
        # Arrange
        outdated = Event.objects.get(pk=self.event.pk)
        self.service.cancel_event(self.event, 'Snow', self.user)

        # Act & Assert
        with self.assertRaises(TransitionNotAllowed):
            self.service.change_state(outdated, Event.STATE_DRAFT, self.user)
        self.assertEqual(Event.objects.get(pk=self.event.pk).state, Event.STATE_CANCELLED)

    def test_archiving_an_outdated_copy_keeps_the_cancellation(self):
        # Arrange
        outdated = Event.objects.get(pk=self.event.pk)
        self.service.cancel_event(self.event, 'Snow', self.user)

        # Act
        self.service.archive_event(outdated, 'Entered twice', self.user)

        # Assert
        self.assertEqual(Event.objects.get(pk=self.event.pk).cancellation_reason, 'Snow')

    def test_change_state_checks_registrations_made_after_the_event_was_loaded(self):
        # Arrange
        self.assertEqual(self.event.registration_count, 0)
        self._register()

        # Act & Assert
        with self.assertRaises(TransitionNotAllowed):
            self.service.change_state(self.event, Event.STATE_DRAFT, self.user)
        self.assertEqual(Event.objects.get(pk=self.event.pk).state, Event.STATE_LIVE)
        self.assertFalse(AuditEvent.objects.exists())

    def test_archive_is_saved_and_recorded(self):
        # Act
        self.service.archive_event(self.event, ' Entered twice ', self.user)

        # Assert
        event = Event.objects.get(pk=self.event.pk)
        self.assertEqual((event.state, event.archival_reason), (Event.STATE_ARCHIVED, 'Entered twice'))
        self.assertIsNotNone(event.archived_at)
        self.assertEqual(AuditEvent.objects.get().action, 'archived')

    def test_archive_needs_a_reason_and_no_registered_riders(self):
        # Act & Assert
        with self.assertRaises(ValueError):
            self.service.archive_event(self.event, ' ', self.user)
        self._register()
        with self.assertRaises(TransitionNotAllowed):
            self.service.archive_event(self.event, 'Oops', self.user)
        self.assertEqual(Event.objects.get(pk=self.event.pk).archival_reason, '')

    def test_duplicate_records_who_made_it(self):
        # Act
        copy = self.service.duplicate_event(self.event, 'Copy', timezone.localdate(), actor=self.user)

        # Assert
        audit_event = AuditEvent.objects.get()
        self.assertEqual((audit_event.action, audit_event.target, audit_event.actor), ('duplicated', copy, self.user))
