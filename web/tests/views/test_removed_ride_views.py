from django.contrib.auth.models import User
from django.urls import reverse

from backoffice.models import Event, Registration, Ride
from backoffice.services.agent_event_service import AgentEventService
from backoffice.services.event_management_service import EventManagementService
from backoffice.services.event_service import EventService
from web.tests.views.manage.base import BaseManageTestCase


class RemovedRideViewTests(BaseManageTestCase):
    def setUp(self):
        super().setUp()
        self.event = self._create_event(requires_emergency_contact=False, ride_leaders_wanted=False)
        self.kept = self._create_ride(self.event, name='Kept Ride')
        self.removed = self._create_ride(self.event, name='Gone Ride')
        self.removed.deleted = True
        self.removed.save()

    def _get(self, name, *args):
        return self.client.get(reverse(name, args=[self.event.id, *args]))

    def _form_data(self, ride):
        return {
            'first_name': 'New', 'last_name': 'Rider', 'email': 'new@example.com', 'phone': '+16135550100',
            'ride': ride.id, 'speed_range_preference': self.speed_range.id, 'membership_confirmation': 'on',
        }

    def test_riders_do_not_see_removed_rides(self):
        # Arrange
        self.client.logout()

        # Act & Assert
        for page in ('event_detail', 'registration_create'):
            with self.subTest(page=page):
                response = self._get(page)
                self.assertContains(response, 'Kept Ride')
                self.assertNotContains(response, 'Gone Ride')

    def test_riders_cannot_register_for_a_removed_ride(self):
        # Arrange
        self.client.logout()
        url = reverse('registration_create', args=[self.event.id])

        # Act
        refused = self.client.post(url, self._form_data(self.removed))
        accepted = self.client.post(url, self._form_data(self.kept))

        # Assert
        self.assertIn('ride', refused.context['form'].errors)
        self.assertEqual(accepted.status_code, 302)
        self.assertEqual(Registration.objects.get().ride, self.kept)

    def test_riders_can_register_after_every_ride_is_removed(self):
        # Arrange
        self.client.logout()
        Ride.objects.update(deleted=True)

        # Act
        response = self.client.post(
            reverse('registration_create', args=[self.event.id]), self._form_data(self.removed))

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertIsNone(Registration.objects.get().ride)

    def test_volunteers_still_see_riders_of_a_removed_ride(self):
        # Arrange
        self._create_registration(
            self.event, ride=self.removed, speed_range_preference=self.speed_range, user=self.member)

        # Act & Assert
        for page in ('riders_list', 'event_registrations_manage'):
            with self.subTest(page=page):
                response = self._get(page)
                self.assertContains(response, 'Number1')
                self.assertContains(response, 'Gone Ride (removed)')

    def _register_member_on_removed_ride(self, **fields):
        return self._create_registration(
            self.event, ride=self.removed, speed_range_preference=self.speed_range, user=self.member, **fields)

    def test_volunteers_can_correct_a_registration_on_a_removed_ride(self):
        # Arrange
        registration = self._register_member_on_removed_ride()
        url = reverse('staff_registration_edit', args=[self.event.id, registration.id])

        # Act
        page = self.client.get(url)
        self.client.post(url, {**self._form_data(self.removed), 'phone': '+16135550177'})
        corrected = Registration.objects.get(pk=registration.pk)
        self.client.post(url, self._form_data(self.kept))
        self.client.post(url, self._form_data(self.removed))
        moved = Registration.objects.get(pk=registration.pk)

        # Assert
        self.assertContains(page, 'Gone Ride (removed)')
        self.assertEqual((corrected.ride, str(corrected.phone)), (self.removed, '+16135550177'))
        self.assertEqual(moved.ride, self.kept)

    def test_riders_can_edit_their_details_and_keep_a_removed_ride(self):
        # Arrange
        Event.objects.update(requires_emergency_contact=True)
        registration = self._register_member_on_removed_ride()
        self.client.force_login(self.member)
        url = reverse('registration_edit', args=[registration.id])
        data = {'ride': self.removed.id, 'speed_range_preference': self.speed_range.id,
                'emergency_contact_name': 'Pat', 'emergency_contact_phone': '613 555 0199'}

        for all_removed in (False, True):
            with self.subTest(all_removed=all_removed):
                self.kept.deleted = all_removed
                self.kept.save()
                Registration.objects.update(emergency_contact_name='')

                # Act
                page = self.client.get(url)
                response = self.client.post(url, data)

                # Assert
                self.assertContains(page, 'Gone Ride (removed)')
                self.assertEqual(response.status_code, 302)
                saved = Registration.objects.get()
                self.assertEqual((saved.ride, saved.emergency_contact_name), (self.removed, 'Pat'))

    def test_riders_are_told_that_their_ride_was_removed(self):
        # Arrange
        self._register_member_on_removed_ride()
        self.client.force_login(self.member)

        # Act & Assert
        page = self._get('event_detail')
        self.assertContains(page, 'Your ride, Gone Ride, is no longer offered. Edit your registration')
        self.assertContains(self.client.get(reverse('profile')), 'Gone Ride (removed)')
        Ride.objects.update(deleted=True)
        self.assertNotContains(self._get('event_detail'), 'Edit your registration to')
        self.assertContains(self.client.get(reverse('profile')), 'Gone Ride (removed)')

    def test_pending_rider_without_rides_left_registers_without_one(self):
        # Arrange
        self._register_member_on_removed_ride(email=self.member.email, state=Registration.STATE_UNVERIFIED)
        Ride.objects.update(deleted=True)
        self.client.force_login(self.member)

        # Act
        self.client.post(reverse('registration_create', args=[self.event.id]), self._form_data(self.removed))

        # Assert
        registration = Registration.objects.get()
        self.assertEqual((registration.state, registration.ride), (Registration.STATE_CONFIRMED, None))

    def test_filters_offer_a_removed_ride_only_while_it_has_riders(self):
        # Arrange
        slow = type(self.speed_range).objects.create(lower_limit=11, upper_limit=13)
        self.removed.speed_ranges.set([slow])
        self._create_registration(self.event, ride=self.kept, speed_range_preference=self.speed_range)

        for page in ('riders_list', 'event_registrations_manage'):
            with self.subTest(page=page):
                # Act
                without = self._get(page)
                registration = self._create_registration(
                    self.event, 2, ride=self.removed, speed_range_preference=slow)
                with_rider = self._get(page)
                registration.delete()

                # Assert
                self.assertContains(without, 'Kept Ride')
                self.assertNotContains(without, 'Gone Ride')
                self.assertNotContains(without, '11-13 km/h')
                self.assertContains(with_rider, f'<option value="{self.removed.id}">Gone Ride (removed)</option>')

    def test_listings_count_only_the_rides_that_are_left(self):
        # Act
        upcoming = EventService().fetch_upcoming_events().get()
        managed = EventManagementService().fetch_events().get()
        described = AgentEventService('https://obcrides.ca').event_detail(self.event.id)

        # Assert
        self.assertEqual((upcoming.ride_count, managed.ride_count), (1, 1))
        self.assertEqual([ride['name'] for ride in described['rides']], ['Kept Ride'])
        page = self._get('manage:event_detail')
        self.assertContains(page, 'Kept Ride')
        self.assertContains(page, 'Gone Ride (removed)')

    def test_distance_ignores_removed_rides(self):
        # Arrange
        self.removed.route = type(self.route).objects.create(name='Epic', distance=200)
        self.removed.save()

        # Act & Assert
        self.assertEqual(EventService().fetch_upcoming_events().get().distance_range, (60, 60))

    def test_duplicates_leave_removed_rides_out(self):
        # Act
        copy = EventService().duplicate_event(self.event, 'Copy', self.event.starts_at.date())

        # Assert
        self.assertEqual([ride.name for ride in copy.ride_set.all()], ['Kept Ride'])

    def test_admin_can_remove_a_ride_that_has_only_withdrawn_riders_and_bring_it_back(self):
        # Arrange
        self.client.force_login(User.objects.create_superuser(username='root', email='root@example.com'))
        self._create_registration(self.event, ride=self.kept, state=Registration.STATE_WITHDRAWN)
        url = reverse('admin:backoffice_event_change', args=[self.event.id])

        for deleted in (True, False):
            with self.subTest(deleted=deleted):
                # Arrange
                form = self.client.get(url).context['adminform'].form
                formset = self.client.get(url).context['inline_admin_formsets'][0].formset
                data = {name: '' if value is None else value for name, value in form.initial.items()}
                data = {name: value for name, value in data.items() if value is not False}
                for field in ('starts_at', 'ends_at', 'registration_closes_at'):
                    moment = getattr(Event.objects.get(pk=self.event.pk), field)
                    data[f'{field}_0'] = moment.strftime('%Y-%m-%d') if moment else ''
                    data[f'{field}_1'] = moment.strftime('%H:%M:%S') if moment else ''
                data.update(formset.management_form.initial)
                data.update({f'{formset.prefix}-{key}': value for key, value in formset.management_form.initial.items()})
                for index, ride in enumerate([self.kept, self.removed]):
                    prefix = f'{formset.prefix}-{index}'
                    data.update({
                        f'{prefix}-id': ride.id, f'{prefix}-event': self.event.id, f'{prefix}-name': ride.name,
                        f'{prefix}-route': ride.route_id, f'{prefix}-ordering': index,
                        f'{prefix}-speed_ranges': [self.speed_range.id],
                    })
                    if deleted:
                        data[f'{prefix}-deleted'] = 'on'

                # Act
                response = self.client.post(url, data)

                # Assert
                self.assertEqual(response.status_code, 302, getattr(response, 'context', None) and [
                    response.context['adminform'].form.errors, response.context['errors']])
                self.assertEqual(Ride.objects.get(pk=self.kept.pk).deleted, deleted)
