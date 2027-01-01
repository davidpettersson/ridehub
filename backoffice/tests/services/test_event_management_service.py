from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from audit.context import actor
from audit.models import AuditEvent
from audit.services import AuditService
from backoffice.models import Event, Program, Registration, Ride, Route
from backoffice.services.event_management_service import EventManagementService, RegistrationCounts


class EventManagementServiceTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        self.program = Program.objects.create(name='Test Program')
        self.user = User.objects.create_user(username='staff', email='staff@example.com', is_staff=True)
        self.service = EventManagementService()

    def _create_event(self, name='Ride', starts_at=None, **fields):
        return Event.objects.create(
            program=self.program, name=name, starts_at=starts_at or self.now + timedelta(days=2), **fields)

    def _names(self, **filters):
        return [event.name for event in self.service.fetch_events(**filters)]

    def test_event_earlier_today_is_still_upcoming(self):
        # Arrange
        self._create_event('This morning', starts_at=self.today)
        self._create_event('Yesterday', starts_at=self.today - timedelta(minutes=1))

        # Act & Assert
        self.assertEqual(self._names(), ['This morning'])
        self.assertEqual(self._names(period='past'), ['Yesterday'])

    def test_running_multi_day_event_is_upcoming(self):
        # Arrange
        self._create_event(
            'Tour', starts_at=self.now - timedelta(days=2), ends_at=self.now + timedelta(days=1), all_day=True)

        # Act & Assert
        self.assertEqual(self._names(), ['Tour'])
        self.assertEqual(self._names(period='past'), [])

    def test_past_event_without_an_end_is_listed_as_past(self):
        # Arrange
        self._create_event('Old', starts_at=self.now - timedelta(days=5), ends_at=None)

        # Act & Assert
        self.assertEqual(self._names(period='past'), ['Old'])

    def test_every_event_is_in_exactly_one_period(self):
        # Arrange
        for days in range(-4, 5):
            for length in (None, 1, 3):
                starts_at = self.now + timedelta(days=days)
                self._create_event(
                    f'{days}/{length}', starts_at=starts_at,
                    ends_at=starts_at + timedelta(days=length) if length else None)

        # Act
        upcoming, past = self._names(), self._names(period='past')

        # Assert
        self.assertEqual(len(upcoming) + len(past), 27)
        self.assertFalse(set(upcoming) & set(past))

    def test_counts_registrations_by_state(self):
        # Arrange
        event = self._create_event()
        states = ['confirmed'] * 3 + ['unverified'] * 2 + ['withdrawn'] + ['submitted']
        for number, state in enumerate(states):
            Registration.objects.create(event=event, name='R', email=f'{number}@example.com', state=state)

        # Act & Assert
        self.assertEqual(
            self.service.count_registrations(event),
            RegistrationCounts(confirmed=3, unverified=2, withdrawn=1))

    def test_history_leaves_out_other_events_and_views_of_rider_data(self):
        # Arrange
        event, other = self._create_event(), self._create_event('Other')
        audit = AuditService()
        audit.log(self.user, 'created', target=event)
        audit.log(self.user, 'updated', target=other)
        audit.log(self.user, 'emergency_contacts_revealed', target=event)

        # Act
        history = self.service.fetch_history(event)

        # Assert
        self.assertEqual([entry.description for entry in history], ['Created'])

    def test_history_is_newest_first_and_limited(self):
        # Arrange
        event = self._create_event()
        for _ in range(4):
            AuditService().log(self.user, 'updated', target=event)
        AuditService().log(self.user, 'cancelled', target=event)

        # Act
        history = self.service.fetch_history(event, limit=3)

        # Assert
        self.assertEqual([entry.description for entry in history], ['Cancelled', 'Edited', 'Edited'])

    def test_history_names_the_changed_fields_even_when_one_no_longer_exists(self):
        # Arrange
        event = self._create_event()
        AuditService().log(self.user, 'updated', target=event, details={'fields': ['former_field', 'location_url']})

        # Act
        history = self.service.fetch_history(event)

        # Assert
        self.assertEqual([entry.description for entry in history], ['Edited: former_field, Location URL'])

    def test_history_includes_deleted_rides(self):
        # Arrange
        event, other = self._create_event(), self._create_event('Other')
        route = Route.objects.create(name='R')
        with actor(self.user):
            ride = Ride.objects.create(event=event, name='Long Ride', route=route)
            other_ride = Ride.objects.create(event=other, name='Other Ride', route=route)
            ride.delete()
            other_ride.delete()

        # Act
        history = self.service.fetch_history(event)

        # Assert
        self.assertEqual(
            [entry.description for entry in history],
            ['Deleted ride “Long Ride”', 'Created ride “Long Ride”'])

    def test_counts_are_not_multiplied_by_rides(self):
        # Arrange
        event = self._create_event()
        for number in range(3):
            Ride.objects.create(event=event, name=str(number), route=Route.objects.create(name='R'))
            Registration.objects.create(event=event, name='R', email=f'{number}@example.com', state='confirmed')
        Registration.objects.create(event=event, name='R', email='w@example.com', state='withdrawn')
        self._create_event('Empty', starts_at=self.now + timedelta(days=9))

        # Act
        counts = [(found.registration_count, found.ride_count) for found in self.service.fetch_events()]

        # Assert
        self.assertEqual(counts, [(3, 3), (0, 0)])

    def test_history_does_not_confuse_rides_and_events_with_the_same_id(self):
        # Arrange
        event = self._create_event()
        ride = Ride.objects.create(
            id=event.id + 1, event=event, name='A Ride', route=Route.objects.create(name='R'))
        other = self._create_event('Other')
        self.assertEqual(other.id, ride.id)
        AuditService().log(self.user, 'archived', target=other)

        # Act & Assert
        self.assertEqual(self.service.fetch_history(event), [])
        self.assertEqual(AuditEvent.objects.count(), 1)
