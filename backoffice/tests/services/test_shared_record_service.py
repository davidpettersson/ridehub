from datetime import timedelta

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from audit.models import AuditEvent
from backoffice.models import (
    Announcement, Event, Program, Registration, RegistrationSnapshot, Ride, Route, SpeedRange,
)
from backoffice.services.shared_record_service import SHOW_ALL, SHOW_ARCHIVED, SharedRecordService


class SharedRecordServiceTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.program = Program.objects.create(name='Sunday Rides')
        self.route = Route.objects.create(name='River Loop', distance=60)
        self.speed_range = SpeedRange.objects.create(lower_limit=20, upper_limit=24)
        self.actor = User.objects.create_user(username='volunteer', is_staff=True)
        self.service = SharedRecordService()

    def _create_ride(self, days=3, **event_fields):
        starts_at = self.now + timedelta(days=days)
        event = Event.objects.create(**{
            'program': self.program, 'name': 'Ride', 'starts_at': starts_at, 'registration_closes_at': starts_at,
            **event_fields})
        ride = Ride.objects.create(event=event, name='Long', route=self.route)
        ride.speed_ranges.add(self.speed_range)
        return ride

    def _register(self, ride, **fields):
        return Registration.objects.create(**{
            'event': ride.event, 'ride': ride, 'speed_range_preference': self.speed_range, 'name': 'Rider',
            'email': 'rider@example.com', 'state': Registration.STATE_CONFIRMED, **fields})

    def test_usage_counts_upcoming_events_once(self):
        # Arrange
        ride = self._create_ride()
        second = Ride.objects.create(event=ride.event, name='Short', route=self.route)
        second.speed_ranges.add(self.speed_range)
        self._create_ride(days=-3)
        self._create_ride(state=Event.STATE_CANCELLED)
        self._create_ride(state=Event.STATE_ARCHIVED)

        for record in (self.program, self.route, self.speed_range):
            with self.subTest(record=record):
                # Act & Assert
                self.assertEqual(self.service.fetch_usage(record).upcoming_events, 1)

    def test_events_under_way_count_as_upcoming(self):
        # Arrange
        self._create_ride(days=-3, ends_at=self.now + timedelta(days=2))
        self._create_ride(days=-3)

        # Act
        usage = self.service.fetch_usage(self.route)

        # Assert
        self.assertEqual((usage.upcoming_events, usage.events), (1, 2))

    def test_removed_rides_do_not_use_routes_and_speed_ranges(self):
        # Arrange
        self._create_ride()
        Ride.objects.update(deleted=True)

        # Act & Assert
        for record, expected in ((self.program, 1), (self.route, 0), (self.speed_range, 0)):
            with self.subTest(record=record):
                self.assertEqual(self.service.fetch_usage(record).upcoming_events, expected)

    def test_usage_counts_registered_riders_of_upcoming_events(self):
        # Arrange
        ride = self._create_ride()
        self._register(ride)
        self._register(ride, state=Registration.STATE_WITHDRAWN)
        self._register(self._create_ride(days=-3))
        self._register(self._create_ride(days=-3, ends_at=self.now + timedelta(days=2)))
        self._register(self._create_ride(state=Event.STATE_CANCELLED))

        # Act & Assert
        self.assertEqual(self.service.fetch_usage(self.speed_range).riders, 2)

    def test_speed_ranges_in_use_cannot_be_deleted(self):
        # Arrange
        ride = self._create_ride()
        registration = self._register(ride)
        RegistrationSnapshot.objects.create(
            registration=registration, email='rider@example.com', changed_fields=[],
            speed_range_preference=self.speed_range)
        steps = [
            ('ride', lambda: ride.speed_ranges.clear()),
            ('registration', lambda: Registration.objects.update(speed_range_preference=None)),
            ('snapshot', lambda: RegistrationSnapshot.objects.update(speed_range_preference=None)),
        ]

        for name, release in steps:
            with self.subTest(used_by=name):
                # Act & Assert
                self.assertFalse(self.service.is_deletable(self.speed_range))
                with self.assertRaises(ValueError):
                    self.service.delete(self.speed_range, self.actor)
                release()

        self.service.delete(self.speed_range, self.actor)
        self.assertFalse(SpeedRange.objects.exists())

    def test_programs_and_routes_cannot_be_deleted(self):
        for record in (self.program, self.route):
            with self.subTest(record=record), self.assertRaises(ValueError):
                # Act & Assert
                self.service.delete(record, self.actor)

    def test_archiving_can_be_undone_and_is_recorded_once(self):
        for record in (self.program, self.route):
            with self.subTest(record=record):
                # Arrange
                AuditEvent.objects.all().delete()

                # Act
                for archived in (True, True, False):
                    self.service.set_archived(record, archived, self.actor)
                    self.assertEqual(type(record).objects.get(pk=record.pk).archived, archived)

                # Assert
                actions = AuditEvent.objects.order_by('id').values_list('action', flat=True)
                self.assertEqual(list(actions), ['archived', 'restored'])

    def test_updates_keep_what_someone_else_changed(self):
        # Arrange
        Route.objects.update(distance=75)

        # Act
        self.service.update(self.route, {'name': 'River Loop West'}, self.actor)

        # Assert
        route = Route.objects.get()
        self.assertEqual((route.name, route.distance), ('River Loop West', 75))
        entry = AuditEvent.objects.get()
        self.assertEqual(
            (entry.action, entry.actor, entry.details),
            ('updated', self.actor, {'name': 'River Loop West', 'fields': ['name']}))

    def test_updates_without_changes_are_not_recorded(self):
        # Act
        self.service.update(self.route, {}, self.actor)

        # Assert
        self.assertFalse(AuditEvent.objects.exists())

    def test_invalid_records_are_refused(self):
        # Act & Assert
        with self.assertRaises(ValidationError):
            self.service.create(SpeedRange(lower_limit=30, upper_limit=20), self.actor)
        with self.assertRaises(ValidationError):
            self.service.update(self.speed_range, {'upper_limit': 10}, self.actor)
        self.assertFalse(AuditEvent.objects.exists())

    def test_routes_can_be_filtered(self):
        # Arrange
        Route.objects.create(name='Old Loop', archived=True)
        Route.objects.create(name='Gone Loop', deleted=True)
        Route.objects.create(name='Hills')
        cases = [
            ({}, ['Hills', 'River Loop']),
            ({'query': 'loop'}, ['River Loop']),
            ({'show': SHOW_ARCHIVED}, ['Gone Loop', 'Old Loop']),
            ({'show': SHOW_ALL, 'query': 'LOOP'}, ['Gone Loop', 'Old Loop', 'River Loop']),
        ]
        for filters, expected in cases:
            with self.subTest(filters=filters):
                # Act & Assert
                self.assertEqual([route.name for route in self.service.fetch_routes(**filters)], expected)


class SharedRecordValidationTests(TestCase):
    def test_speed_ranges(self):
        # Arrange
        existing = SpeedRange.objects.create(lower_limit=20, upper_limit=24)
        SpeedRange.objects.create(lower_limit=30)
        cases = [(0, 10), (-5, None), (20, 20), (20, 10), (20, 24), (30, None)]

        for lower_limit, upper_limit in cases:
            with self.subTest(lower_limit=lower_limit, upper_limit=upper_limit):
                # Act & Assert
                with self.assertRaises(ValidationError):
                    SpeedRange(lower_limit=lower_limit, upper_limit=upper_limit).clean()
        existing.clean()
        SpeedRange(lower_limit=20).clean()

    def test_announcements(self):
        # Arrange
        now = timezone.now()
        cases = [
            ('end_at', now, now), ('end_at', now, now - timedelta(hours=1)),
            ('end_at', now, now + timedelta(days=5 * 366 + 1)),
            ('begin_at', now + timedelta(days=5 * 366 + 1), now + timedelta(days=5 * 366 + 2)),
        ]
        for field, begin_at, end_at in cases:
            with self.subTest(begin_at=begin_at, end_at=end_at):
                # Act & Assert
                with self.assertRaises(ValidationError) as raised:
                    Announcement(title='Hi', text='Hi', begin_at=begin_at, end_at=end_at).clean()
                self.assertEqual(list(raised.exception.message_dict), [field])
        Announcement(title='Hi', text='Hi', begin_at=now, end_at=now + timedelta(days=1)).clean()
