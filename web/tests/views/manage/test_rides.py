from unittest.mock import patch

from django.urls import reverse

from backoffice.models import Registration, Ride, Route, SpeedRange
from backoffice.services.ride_service import RideService
from web.tests.views.manage.base import BaseManageTestCase


class RideViewTests(BaseManageTestCase):
    def setUp(self):
        super().setUp()
        self.event = self._create_event()
        self.event_url = reverse('manage:event_detail', args=[self.event.id])
        self.ride = self._create_ride(self.event, name='First Ride')

    def _url(self, name, ride=None):
        return reverse(f'manage:{name}', args=[self.event.id, *([ride.id] if ride else [])])

    def _data(self, **changes):
        return {'name': 'Long Ride', 'route': self.route.id, 'speed_ranges': [self.speed_range.id],
                'description': '', **changes}

    def test_ride_is_added(self):
        # Act
        page = self.client.get(self._url('ride_create'))
        response = self.client.post(self._url('ride_create'), self._data())

        # Assert
        self.assertContains(page, 'importmap')
        self.assertRedirects(response, self.event_url)
        ride = Ride.objects.get(name='Long Ride')
        self.assertEqual((ride.event, ride.route, ride.ordering), (self.event, self.route, 1))
        self.assertEqual(list(ride.speed_ranges.all()), [self.speed_range])

    def test_ride_needs_name_route_and_speed_range(self):
        for field in ('name', 'route', 'speed_ranges'):
            with self.subTest(field=field):
                # Act
                response = self.client.post(self._url('ride_create'), self._data(**{field: ''}))

                # Assert
                self.assertIn(field, response.context['form'].errors)
        self.assertEqual(Ride.objects.count(), 1)

    def test_only_current_routes_can_be_chosen(self):
        # Arrange
        for name, fields in (('Old', {'archived': True}), ('Gone', {'deleted': True})):
            with self.subTest(name=name):
                route = Route.objects.create(name=name, **fields)

                # Act
                response = self.client.post(self._url('ride_create'), self._data(route=route.id))

                # Assert
                self.assertIn('route', response.context['form'].errors)

    def test_ride_keeps_a_route_that_was_archived_later(self):
        # Arrange
        Route.objects.update(archived=True)

        # Act
        self.client.post(self._url('ride_edit', self.ride), self._data(name='Renamed'))

        # Assert
        self.assertEqual(Ride.objects.get().name, 'Renamed')

    def test_speed_ranges_in_use_have_to_stay(self):
        # Arrange
        other = SpeedRange.objects.create(lower_limit=30)
        self._create_registration(self.event, ride=self.ride, speed_range_preference=self.speed_range)

        # Act
        response = self.client.post(self._url('ride_edit', self.ride), self._data(speed_ranges=[other.id]))

        # Assert
        self.assertContains(response, 'Riders have already chosen 20-24 km/h')
        self.assertContains(response, '1 rider chose this ride')
        self.assertEqual(list(self.ride.speed_ranges.all()), [self.speed_range])

    def test_two_editors_keep_each_others_changes(self):
        # Arrange
        other = SpeedRange.objects.create(lower_limit=30)
        url = self._url('ride_edit', self.ride)
        first, second = self._open_form(url), self._open_form(url)

        # Act
        self.client.post(url, {**second, 'speed_ranges': [self.speed_range.id, other.id]})
        self.client.post(url, {**first, 'name': 'Renamed'})
        conflict = self.client.post(url, {**second, 'name': 'Mine'})

        # Assert
        ride = Ride.objects.get()
        self.assertEqual((ride.name, ride.speed_ranges.count()), ('Renamed', 2))
        self.assertEqual(list(conflict.context['form'].errors), ['name'])

    def test_speed_ranges_follow_what_someone_else_saved(self):
        # Arrange
        other = SpeedRange.objects.create(lower_limit=30)
        url = self._url('ride_edit', self.ride)
        opened = self._open_form(url)
        self.ride.speed_ranges.add(other)
        self._create_registration(self.event, ride=self.ride, speed_range_preference=other)

        # Act
        response = self.client.post(url, {**opened, 'name': 'Renamed'})

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertEqual(set(Ride.objects.get().speed_ranges.all()), {self.speed_range, other})

    def test_order_of_speed_ranges_is_not_a_change(self):
        # Arrange
        other = SpeedRange.objects.create(lower_limit=30)
        self.ride.speed_ranges.add(other)
        url = self._url('ride_edit', self.ride)

        for order in ([self.speed_range.id, other.id], [other.id, self.speed_range.id]):
            with self.subTest(order=order):
                # Act
                response = self.client.post(url, {**self._open_form(url), 'speed_ranges': order}, follow=True)

                # Assert
                self.assertContains(response, 'There was nothing to change.')

    def test_losing_a_race_shows_a_message(self):
        cases = [('ride_edit', 'update_ride'), ('ride_move', 'move_ride'), ('ride_remove', 'remove_ride')]
        for name, method in cases:
            with self.subTest(name=name), patch.object(RideService, method, side_effect=ValueError):
                # Act
                response = self.client.post(self._url(name, self.ride), self._data(name='New'), follow=True)

                # Assert
                self.assertContains(response, 'Nothing was changed')
        Ride.objects.update(deleted=True)
        with patch.object(RideService, 'restore_ride', side_effect=ValueError):
            self.assertContains(
                self.client.post(self._url('ride_restore', self.ride), follow=True), 'Nothing was changed')

    def test_a_ride_can_be_removed_after_a_rider_moved_away(self):
        # Arrange
        second = self._create_ride(self.event, name='Second Ride')
        registration = self._create_registration(
            self.event, ride=self.ride, speed_range_preference=self.speed_range, user=self.member)
        self.client.force_login(self.member)
        moved = self.client.post(reverse('registration_edit', args=[registration.id]), {
            'ride': second.id, 'speed_range_preference': self.speed_range.id, 'emergency_contact_name': 'Pat',
            'emergency_contact_phone': '613 555 0199', 'membership_confirmation': 'on'})
        self.client.force_login(self.volunteer)

        # Act
        response = self.client.post(self._url('ride_remove', self.ride), follow=True)

        # Assert
        self.assertEqual(moved.status_code, 302)
        self.assertEqual(Registration.objects.get().ride, second)
        self.assertContains(response, 'First Ride is removed.')
        self.assertTrue(Ride.objects.get(pk=self.ride.pk).deleted)

    def test_removing_the_only_ride_says_so(self):
        # Act & Assert
        self.assertContains(self.client.get(self._url('ride_remove', self.ride)), 'only ride of this event')
        self._create_ride(self.event, name='Second Ride')
        self.assertNotContains(self.client.get(self._url('ride_remove', self.ride)), 'only ride of this event')

    def test_rides_are_reordered(self):
        # Arrange
        self.client.post(self._url('ride_create'), self._data(name='Second Ride'))
        second = Ride.objects.get(name='Second Ride')

        for direction, expected in (('up', ['Second Ride', 'First Ride']), ('sideways', ['Second Ride', 'First Ride']),
                                    ('down', ['First Ride', 'Second Ride'])):
            with self.subTest(direction=direction):
                # Act
                response = self.client.post(self._url('ride_move', second), {'direction': direction})

                # Assert
                self.assertRedirects(response, self.event_url)
                self.assertEqual([ride.name for ride in self.event.active_rides], expected)

    def test_removing_warns_about_registered_riders(self):
        # Arrange
        self._create_registration(self.event, ride=self.ride)

        # Act
        page = self.client.get(self._url('ride_remove', self.ride))
        still_there = Ride.objects.active().exists()
        response = self.client.post(self._url('ride_remove', self.ride), follow=True)

        # Assert
        self.assertContains(page, '1 rider chose this ride')
        self.assertTrue(still_there)
        self.assertContains(response, 'First Ride (removed)')
        self.assertContains(response, 'Bring back')
        self.assertEqual(Registration.objects.get().ride, self.ride)

    def test_removed_ride_can_be_brought_back(self):
        # Arrange
        Ride.objects.update(deleted=True)

        # Act
        response = self.client.post(self._url('ride_restore', self.ride), follow=True)

        # Assert
        self.assertContains(response, 'First Ride is back.')
        self.assertFalse(Ride.objects.get().deleted)

    def test_unused_ride_disappears(self):
        # Act
        response = self.client.post(self._url('ride_remove', self.ride), follow=True)

        # Assert
        self.assertFalse(Ride.objects.exists())
        self.assertContains(response, 'First Ride is removed.')
        self.assertContains(response, 'Deleted ride “First Ride”')

    def test_ride_pages_belong_to_their_event_and_state(self):
        # Arrange
        other_event = self._create_event(name='Other')
        cases = [
            ('ride_edit', other_event, False), ('ride_move', other_event, False), ('ride_remove', other_event, False),
            ('ride_restore', other_event, True), ('ride_edit', self.event, True), ('ride_move', self.event, True),
            ('ride_remove', self.event, True), ('ride_restore', self.event, False),
        ]
        for name, event, deleted in cases:
            with self.subTest(name=name, deleted=deleted):
                Ride.objects.update(deleted=deleted)

                # Act
                response = self.client.post(reverse(f'manage:{name}', args=[event.id, self.ride.id]), self._data())

                # Assert
                self.assertEqual(response.status_code, 404)

    def test_opening_the_address_of_a_button_changes_nothing(self):
        for name in ('ride_move', 'ride_restore'):
            with self.subTest(name=name):
                # Act & Assert
                self.assertRedirects(self.client.get(self._url(name, self.ride)), self.event_url)
