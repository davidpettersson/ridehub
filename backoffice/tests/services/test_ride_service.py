from datetime import timedelta

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from audit.models import AuditEvent
from backoffice.models import Event, Program, Registration, RegistrationSnapshot, Ride, Route, SpeedRange
from backoffice.services.ride_service import RideService


class RideServiceTests(TestCase):
    def setUp(self):
        starts_at = timezone.now() + timedelta(days=3)
        self.event = Event.objects.create(
            program=Program.objects.create(name='Sunday Rides'), name='Sunday Ride', starts_at=starts_at,
            registration_closes_at=starts_at, description='<p>Bring water</p>')
        self.route = Route.objects.create(name='River Loop', distance=60)
        self.slow = SpeedRange.objects.create(lower_limit=18, upper_limit=22)
        self.fast = SpeedRange.objects.create(lower_limit=28)
        self.actor = User.objects.create_user(username='volunteer', is_staff=True)
        self.service = RideService()

    def _create_ride(self, name, **fields):
        ride = Ride(event=self.event, name=name, route=self.route, **fields)
        return self.service.create_ride(ride, [self.slow, self.fast], self.actor)

    def _register(self, ride, **fields):
        return Registration.objects.create(**{
            'event': self.event, 'ride': ride, 'name': 'Rider', 'email': 'rider@example.com',
            'state': Registration.STATE_CONFIRMED, **fields})

    def _names(self):
        return [ride.name for ride in self.event.active_rides.order_by('ordering')]

    def test_new_rides_are_added_at_the_end(self):
        # Act
        for name in ('A', 'B', 'C'):
            self._create_ride(name)

        # Assert
        self.assertEqual(self._names(), ['A', 'B', 'C'])
        self.assertEqual(list(Ride.objects.first().speed_ranges.all()), [self.slow, self.fast])

    def test_a_ride_needs_a_speed_range(self):
        # Act & Assert
        with self.assertRaises(ValueError):
            self.service.create_ride(Ride(event=self.event, name='A', route=self.route), [], self.actor)
        self.assertFalse(Ride.objects.exists())

    def test_descriptions_are_cleaned(self):
        # Act
        ride = self._create_ride('A', description='<p>Hi</p><script>alert(1)</script>')

        # Assert
        self.assertNotIn('<script', Ride.objects.get(pk=ride.pk).description)

    def test_rides_of_archived_events_cannot_change(self):
        # Arrange
        ride = self._create_ride('A')
        Event.objects.update(state=Event.STATE_ARCHIVED)
        actions = {
            'create': lambda: self._create_ride('B'),
            'save': lambda: self.service.update_ride(ride, {'speed_ranges': [self.slow]}, self.actor),
            'move': lambda: self.service.move_ride(ride, 1),
            'remove': lambda: self.service.remove_ride(ride, self.actor),
        }

        # Act & Assert
        for name, action in actions.items():
            with self.subTest(action=name), self.assertRaises(ValueError):
                action()
        self.assertEqual(self._names(), ['A'])

    def test_speed_ranges_that_riders_chose_cannot_be_taken_away(self):
        # Arrange
        ride = self._create_ride('A')
        registration = self._register(ride, speed_range_preference=self.slow)

        # Act & Assert
        self.assertEqual(list(self.service.fetch_speed_ranges_in_use(ride)), [self.slow])
        with self.assertRaises(ValueError):
            self.service.update_ride(ride, {'speed_ranges': [self.fast]}, self.actor)
        self.assertEqual(ride.speed_ranges.count(), 2)

        registration.withdraw()
        registration.save()
        self.service.update_ride(ride, {'speed_ranges': [self.fast]}, self.actor)
        self.assertEqual(list(ride.speed_ranges.all()), [self.fast])

    def test_a_ride_nobody_registered_for_is_deleted(self):
        # Arrange
        ride = self._create_ride('A')

        # Act
        self.service.remove_ride(ride, self.actor)

        # Assert
        self.assertFalse(Ride.objects.exists())
        entry = AuditEvent.objects.filter(action='deleted').get()
        self.assertEqual(entry.details, {'event_id': self.event.id, 'name': 'A'})

    def test_a_ride_with_any_registration_is_kept_as_removed(self):
        for state in (Registration.STATE_CONFIRMED, Registration.STATE_WITHDRAWN):
            with self.subTest(state=state):
                # Arrange
                ride = self._create_ride(state)
                registration = self._register(ride, state=state)

                # Act
                self.service.remove_ride(ride, self.actor)

                # Assert
                self.assertTrue(Ride.objects.get(pk=ride.pk).deleted)
                self.assertEqual(Registration.objects.get(pk=registration.pk).ride, ride)

    def test_a_ride_that_a_rider_moved_away_from_is_kept_as_removed(self):
        # Arrange
        ride = self._create_ride('A')
        registration = self._register(self._create_ride('B'))
        RegistrationSnapshot.objects.create(
            registration=registration, email='rider@example.com', changed_fields=['ride'], ride=ride)

        # Act
        self.service.remove_ride(ride, self.actor)

        # Assert
        self.assertTrue(Ride.objects.get(pk=ride.pk).deleted)

    def test_updates_keep_what_someone_else_changed(self):
        # Arrange
        ride = self._create_ride('A')
        Ride.objects.update(description='<p>New</p>')

        # Act
        self.service.update_ride(ride, {'name': 'A2'}, self.actor)

        # Assert
        saved = Ride.objects.get()
        self.assertEqual((saved.name, saved.description, saved.speed_ranges.count()), ('A2', '<p>New</p>', 2))

    def test_invalid_updates_are_refused(self):
        # Arrange
        ride = self._create_ride('A')

        for changes in ({'name': ''}, {'name': 'x' * 200}):
            with self.subTest(changes=changes):
                # Act & Assert
                with self.assertRaises(ValidationError):
                    self.service.update_ride(ride, changes, self.actor)
                self.assertEqual(Ride.objects.get().name, 'A')

    def test_updates_without_changes_are_not_recorded(self):
        # Arrange
        ride = self._create_ride('A')

        # Act
        self.service.update_ride(ride, {}, self.actor)

        # Assert
        self.assertFalse(AuditEvent.objects.filter(action='updated').exists())

    def test_last_ride_is_recognized(self):
        # Arrange
        first = self._create_ride('A')

        # Act & Assert
        self.assertTrue(self.service.is_last_ride(first))
        self._create_ride('B')
        self.assertFalse(self.service.is_last_ride(first))

    def test_a_restored_ride_goes_to_the_end(self):
        # Arrange
        first, _ = self._create_ride('A'), self._create_ride('B')
        self._register(first)
        self.service.remove_ride(first, self.actor)

        # Act
        self.service.restore_ride(first, self.actor)

        # Assert
        self.assertEqual(self._names(), ['B', 'A'])

    def test_saving_an_outdated_copy_does_not_bring_back_a_removed_ride(self):
        # Arrange
        kept, gone = self._create_ride('A'), self._create_ride('B')
        self._register(kept)
        outdated = [Ride.objects.get(pk=kept.pk), Ride.objects.get(pk=gone.pk)]
        for ride in (kept, gone):
            self.service.remove_ride(ride, self.actor)

        # Act & Assert
        for ride in outdated:
            with self.subTest(ride=ride), self.assertRaises(ValueError):
                self.service.update_ride(ride, {'speed_ranges': [self.slow]}, self.actor)
        self.assertEqual(self._names(), [])

    def test_saving_an_outdated_copy_keeps_the_new_position(self):
        # Arrange
        first, _ = self._create_ride('A'), self._create_ride('B')
        outdated = Ride.objects.get(pk=first.pk)
        self.service.move_ride(first, 1)

        # Act
        self.service.update_ride(outdated, {'name': 'A2'}, self.actor)

        # Assert
        self.assertEqual(self._names(), ['B', 'A2'])

    def test_rides_move_within_the_list(self):
        # Arrange
        rides = {name: self._create_ride(name) for name in ('A', 'B', 'C')}
        Ride.objects.update(ordering=0)
        cases = [('C', -1, 'ACB'), ('A', -1, 'ACB'), ('A', 1, 'CAB'), ('B', 1, 'CAB'), ('B', 0, 'CAB')]

        for name, offset, expected in cases:
            with self.subTest(name=name, offset=offset):
                # Act
                self.service.move_ride(rides[name], offset)

                # Assert
                self.assertEqual(''.join(self._names()), expected)

    def test_registrations_are_counted_without_withdrawn_riders(self):
        # Arrange
        ride = self._create_ride('A')
        for state in (Registration.STATE_CONFIRMED, Registration.STATE_UNVERIFIED, Registration.STATE_WITHDRAWN):
            self._register(ride, state=state)

        # Act & Assert
        self.assertEqual(self.service.count_registrations(ride), 2)

    def test_changes_are_recorded(self):
        # Arrange
        ride = self._create_ride('A')
        self._register(ride)

        # Act
        self.service.update_ride(ride, {'speed_ranges': [self.slow]}, self.actor)
        self.service.remove_ride(ride, self.actor)
        self.service.restore_ride(ride, self.actor)

        # Assert
        entries = AuditEvent.objects.order_by('id')
        self.assertEqual([entry.action for entry in entries], ['created', 'updated', 'deleted', 'restored'])
        self.assertEqual({entry.actor for entry in entries}, {self.actor})
