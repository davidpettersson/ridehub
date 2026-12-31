from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone

from backoffice.models import Event, Program, Registration, Ride, Route, SpeedRange


class RemovedRideTests(TestCase):
    def setUp(self):
        starts_at = timezone.now() + timedelta(days=2)
        self.event = Event.objects.create(
            program=Program.objects.create(name='Test Program'), name='Ride', starts_at=starts_at,
            registration_closes_at=starts_at, requires_emergency_contact=True)
        self.short = self._create_ride('Short', 30)
        self.long = self._create_ride('Long', 90, deleted=True)
        self._create_ride('Tiny', 5, deleted=True)

    def _create_ride(self, name, distance, **fields):
        return Ride.objects.create(
            event=self.event, name=name, route=Route.objects.create(name=name, distance=distance), **fields)

    def test_rides_are_active_by_default(self):
        # Act & Assert
        self.assertFalse(self.short.deleted)
        self.assertEqual(list(Ride.objects.active()), [self.short])
        self.assertEqual(Ride.objects.count(), 3)

    def test_event_ignores_removed_rides(self):
        # Act & Assert
        self.assertEqual(list(self.event.active_rides), [self.short])
        self.assertEqual(self.event.ride_count, 1)
        self.assertTrue(self.event.has_rides)
        self.assertEqual(self.event.distance_range, (30, 30))

    def test_event_with_only_removed_rides_has_no_rides(self):
        # Arrange
        Ride.objects.update(deleted=True)

        # Act & Assert
        self.assertFalse(self.event.has_rides)
        self.assertEqual(self.event.ride_count, 0)
        self.assertIsNone(self.event.distance_range)

    def test_ride_rules_apply_only_while_there_are_rides(self):
        # Arrange
        registration = Registration(event=self.event, name='Rider', email='rider@example.com')

        # Act & Assert
        with self.assertRaises(ValidationError):
            registration.clean()
        Ride.objects.update(deleted=True)
        registration.clean()

    def test_rides_with_registrations_still_cannot_be_deleted_for_good(self):
        # Arrange
        Registration.objects.create(
            event=self.event, name='Rider', email='rider@example.com', ride=self.long,
            state=Registration.STATE_WITHDRAWN)

        # Act & Assert
        with self.assertRaises(ProtectedError):
            self.long.delete()

    def _build_registration(self, ride):
        return Registration(
            event=self.event, name='Rider', email='rider@example.com', ride=ride,
            ride_leader_preference=Registration.RideLeaderPreference.NO,
            emergency_contact_name='Pat', emergency_contact_phone='555')

    def test_registration_keeps_a_removed_ride_and_its_speed_range(self):
        # Arrange
        speed_range = SpeedRange.objects.create(lower_limit=20, upper_limit=24)
        self.long.speed_ranges.add(speed_range)
        registration = self._build_registration(self.long)
        registration.speed_range_preference = speed_range
        registration.save()

        # Act & Assert
        registration.clean()

    def test_registration_cannot_newly_choose_a_removed_ride(self):
        # Arrange
        saved = self._build_registration(self.short)
        saved.save()
        saved.ride = self.long

        for registration in (self._build_registration(self.long), saved):
            with self.subTest(saved=registration.pk is not None):
                # Act & Assert
                with self.assertRaises(ValidationError) as raised:
                    registration.clean()
                self.assertEqual(list(raised.exception.message_dict), ['ride'])

    def test_removed_rides_say_so(self):
        # Act & Assert
        self.assertEqual((str(self.short), str(self.long)), ('Short', 'Long (removed)'))
