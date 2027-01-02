from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from backoffice.models import Event, Program, Registration, Ride, Route, SpeedRange
from backoffice.services.registration_service import RegistrationService
from backoffice.services.user_service import UserService
from backoffice.tests.access import allow_managing_registrations


class EventChangesDuringSignUpTests(TestCase):
    def setUp(self):
        starts_at = timezone.now() + timedelta(days=3)
        self.event = Event.objects.create(
            program=Program.objects.create(name='Sunday Rides'), name='Sunday Ride', starts_at=starts_at,
            registration_closes_at=starts_at, requires_emergency_contact=False, ride_leaders_wanted=False,
            requires_membership=False)
        self.rider = User.objects.create_user(username='rider', email='rider@example.com', first_name='Rider')
        self.staff = allow_managing_registrations(
            User.objects.create_user(username='staff', email='staff@example.com', is_staff=True))
        self.data = {
            'first_name': 'Rider', 'last_name': 'Example', 'email': 'rider@example.com', 'phone': '+16135550100'}

    def _submit(self, name, data=None, **changes):
        find_user = UserService.find_by_email_or_create

        def change_event_first(*args, **kwargs):
            Event.objects.filter(pk=self.event.pk).update(**changes)
            return find_user(*args, **kwargs)

        with patch.object(UserService, 'find_by_email_or_create', autospec=True, side_effect=change_event_first):
            return self.client.post(reverse(name, args=[self.event.id]), data or self.data)

    def test_rider_is_not_told_they_are_registered_when_the_event_closes(self):
        for user in (None, self.rider):
            for state in (Event.STATE_CANCELLED, Event.STATE_DRAFT, Event.STATE_ANNOUNCED):
                with self.subTest(user=user, state=state):
                    # Arrange
                    Event.objects.update(state=Event.STATE_LIVE, requires_emergency_contact=False)
                    if user:
                        self.client.force_login(user)

                    # Act
                    response = self._submit(
                        'registration_create', state=state, requires_emergency_contact=True)

                    # Assert
                    self.assertRedirects(response, reverse('event_detail', args=[self.event.id]))
                    self.assertFalse(Registration.objects.exists())
                    self.assertEqual(mail.outbox, [])

    def test_new_questions_are_asked_before_registering(self):
        cases = [
            ('registration_create', self.rider, {'requires_emergency_contact': True}, 'emergency_contact_name'),
            ('registration_create', self.rider, {'ask_first_time_attendee': True}, 'first_time_attendee'),
            ('staff_registration_add', self.staff, {'ask_first_time_attendee': True}, 'first_time_attendee'),
            ('staff_registration_add', self.staff, {'ask_prospective_member': True}, 'prospective_member'),
        ]
        for name, user, changes, question in cases:
            with self.subTest(name=name, question=question):
                # Arrange
                Event.objects.update(
                    requires_emergency_contact=False, ask_first_time_attendee=False, ask_prospective_member=False)
                self.client.force_login(user)

                # Act
                response = self._submit(name, **changes)

                # Assert
                self.assertContains(response, 'The event was changed just now.')
                self.assertContains(response, f'name="{question}"')
                self.assertFalse(Registration.objects.exists())

    def test_staff_can_add_riders_until_the_event_is_cancelled(self):
        # Arrange
        self.client.force_login(self.staff)

        for number, state in enumerate((Event.STATE_DRAFT, Event.STATE_ANNOUNCED, Event.STATE_CANCELLED)):
            with self.subTest(state=state):
                # Act
                response = self._submit(
                    'staff_registration_add', {**self.data, 'email': f'rider{number}@example.com'}, state=state)

                # Assert
                page = 'event_detail' if state == Event.STATE_CANCELLED else 'event_registrations_manage'
                self.assertRedirects(response, reverse(page, args=[self.event.id]))
        self.assertEqual(Registration.objects.count(), 2)

    def test_staff_cannot_add_riders_once_the_event_is_archived(self):
        # Arrange
        self.client.force_login(self.staff)

        # Act
        self._submit('staff_registration_add', state=Event.STATE_ARCHIVED)

        # Assert
        self.assertFalse(Registration.objects.exists())

    def test_failed_confirmation_email_is_logged_without_the_address(self):
        # Arrange
        self.client.force_login(self.rider)

        # Act
        with patch('backoffice.services.email_service.EmailService.send_email',
                   side_effect=ValueError('rider@example.com refused')), self.assertLogs(
                       'backoffice.services.registration_service', 'ERROR') as logs:
            self.client.post(reverse('registration_create', args=[self.event.id]), self.data)

        # Assert
        self.assertEqual(Registration.objects.get().state, Registration.STATE_CONFIRMED)
        self.assertIn('ValueError', logs.output[0])
        self.assertNotIn('rider@example.com', logs.output[0])

    def test_rider_is_not_registered_once_registration_closes(self):
        cases = [
            {'registration_enabled': False}, {'registration_closes_at': timezone.now()},
            {'external_registration_url': 'https://example.com'}, {'registration_limit': 0},
        ]
        for user in (None, self.rider):
            for changes in cases:
                with self.subTest(user=user, changes=changes):
                    # Arrange
                    Event.objects.update(
                        registration_enabled=True, registration_closes_at=self.event.starts_at,
                        external_registration_url='', registration_limit=None)
                    if user:
                        self.client.force_login(user)

                    # Act
                    response = self._submit('registration_create', **changes)

                    # Assert
                    self.assertRedirects(response, reverse('event_detail', args=[self.event.id]))
                    self.assertFalse(Registration.objects.exists())
                    self.assertEqual(mail.outbox, [])

    def test_staff_can_add_riders_to_a_full_or_closed_event(self):
        # Arrange
        self.client.force_login(self.staff)

        # Act
        self._submit('staff_registration_add', registration_limit=0, registration_enabled=False)

        # Assert
        self.assertEqual(Registration.objects.get().state, Registration.STATE_CONFIRMED)

    def test_staff_are_not_asked_again_when_only_membership_becomes_required(self):
        # Arrange
        self.client.force_login(self.staff)

        # Act
        self._submit('staff_registration_add', requires_membership=True)

        # Assert
        self.assertTrue(Registration.objects.exists())

    def test_known_emergency_contact_is_filled_in_when_it_becomes_required(self):
        # Arrange
        self.rider.profile.emergency_contact_name = 'Known Contact'
        self.rider.profile.emergency_contact_phone = '+16135550122'
        self.rider.profile.save()
        self.client.force_login(self.rider)

        # Act
        response = self._submit('registration_create', requires_emergency_contact=True)

        # Assert
        self.assertContains(response, 'The event was changed just now.')
        self.assertContains(response, 'Known Contact')
        self.assertTrue(response.wsgi_request.user.is_authenticated)
        self.assertEqual(self.client.get(reverse('profile')).status_code, 200)

    def test_choices_that_disappear_have_to_be_made_again(self):
        # Arrange
        route = Route.objects.create(name='River Loop')
        slow, fast = SpeedRange.objects.create(lower_limit=20), SpeedRange.objects.create(lower_limit=30)
        ride, other = (Ride.objects.create(event=self.event, name=name, route=route) for name in ('A', 'B'))
        for each in (ride, other):
            each.speed_ranges.set([slow, fast])
        data = {**self.data, 'ride': ride.id, 'speed_range_preference': fast.id}
        cases = [
            ('ride removed', lambda: Ride.objects.filter(pk=ride.pk).update(deleted=True)),
            ('speed range removed', lambda: ride.speed_ranges.remove(fast)),
        ]
        find_user = UserService.find_by_email_or_create

        for name, change in cases:
            for page, user in (('registration_create', self.rider), ('staff_registration_add', self.staff)):
                with self.subTest(name=name, page=page):
                    # Arrange
                    Ride.objects.update(deleted=False)
                    ride.speed_ranges.set([slow, fast])
                    self.client.force_login(user)

                    def change_first(*args, **kwargs):
                        change()
                        return find_user(*args, **kwargs)

                    # Act
                    with patch.object(UserService, 'find_by_email_or_create', autospec=True, side_effect=change_first):
                        response = self.client.post(reverse(page, args=[self.event.id]), data)

                    # Assert
                    self.assertContains(response, 'The event was changed just now.')
                    self.assertFalse(Registration.objects.exists())

    def _change_before(self, method, change):
        real = getattr(RegistrationService, method)

        def change_first(*args, **kwargs):
            change()
            return real(*args, **kwargs)

        return patch.object(RegistrationService, method, change_first)

    def _create_registration(self):
        registration = Registration.objects.create(
            event=self.event, user=self.rider, name='Rider Example', first_name='Rider', last_name='Example',
            email='rider@example.com', phone='+16135550100')
        registration.confirm()
        registration.save()
        return registration

    def test_editing_asks_again_when_the_event_changes(self):
        # Arrange
        Event.objects.update(ride_leaders_wanted=True)
        registration = self._create_registration()
        pages = [
            (self.rider, reverse('registration_edit', args=[registration.id]), 'edit_registration'),
            (self.staff, reverse('staff_registration_edit', args=[self.event.id, registration.id]),
             'staff_update_registration'),
        ]
        for user, url, method in pages:
            with self.subTest(user=user.username):
                # Arrange
                Event.objects.update(ask_first_time_attendee=False)
                self.client.force_login(user)

                # Act
                with self._change_before(method, lambda: Event.objects.update(ask_first_time_attendee=True)):
                    response = self.client.post(url, {**self.data, 'ride_leader_preference': 'on'})
                saved = Registration.objects.get().ride_leader_preference
                self.client.post(url, {**self.data, 'ride_leader_preference': 'on', 'first_time_attendee': 'on'})

                # Assert
                self.assertContains(response, 'The event was changed just now.')
                self.assertContains(response, 'name="first_time_attendee"')
                self.assertNotEqual(saved, Registration.RideLeaderPreference.YES)
                self.assertEqual(Registration.objects.get().first_time_attendee, Registration.FirstTimeAttendee.YES)
                Registration.objects.update(ride_leader_preference='na', first_time_attendee='na')

    def test_withdrawing_twice_is_harmless(self):
        # Arrange
        Event.objects.update(ride_leaders_wanted=True)
        registration = self._create_registration()
        pages = [
            (self.rider, reverse('registration_withdraw', args=[registration.id]), 'withdraw_registration', 'profile', []),
            (self.rider, reverse('registration_edit', args=[registration.id]), 'edit_registration', 'profile', []),
            (self.staff, reverse('staff_registration_withdraw', args=[self.event.id, registration.id]),
             'staff_withdraw', 'event_registrations_manage', [self.event.id]),
        ]
        for user, url, method, target, arguments in pages:
            with self.subTest(url=url):
                # Arrange
                Registration.objects.update(state=Registration.STATE_CONFIRMED)
                self.client.force_login(user)

                # Act
                with self._change_before(
                        method, lambda: Registration.objects.update(state=Registration.STATE_WITHDRAWN)):
                    response = self.client.post(url, {'ride_leader_preference': 'on'})

                # Assert
                self.assertRedirects(response, reverse(target, args=arguments))
                self.assertEqual(Registration.objects.get().state, Registration.STATE_WITHDRAWN)
                self.assertEqual(mail.outbox, [])

    def test_withdrawing_shows_no_error_when_the_email_fails(self):
        # Arrange
        registration = self._create_registration()
        pages = [
            (self.rider, reverse('registration_withdraw', args=[registration.id]), reverse('profile')),
            (self.staff, reverse('staff_registration_withdraw', args=[self.event.id, registration.id]),
             reverse('event_registrations_manage', args=[self.event.id])),
        ]
        for user, url, target in pages:
            with self.subTest(url=url):
                # Arrange
                Registration.objects.update(state=Registration.STATE_CONFIRMED)
                self.client.force_login(user)

                # Act
                with patch('backoffice.services.email_service.EmailService.send_email', side_effect=OSError('down')), \
                        self.assertLogs('backoffice.services.registration_service', 'ERROR'):
                    response = self.client.post(url)

                # Assert
                self.assertRedirects(response, target)
                self.assertEqual(Registration.objects.get().state, Registration.STATE_WITHDRAWN)

    def test_rider_can_answer_a_new_membership_question(self):
        # Arrange
        Event.objects.update(ride_leaders_wanted=True)
        registration = self._create_registration()
        Event.objects.update(ask_prospective_member=True)
        self.client.force_login(self.rider)
        url = reverse('registration_edit', args=[registration.id])

        # Act
        before = self.client.get(url)
        self.client.post(url, {'prospective_member': 'on'})
        after = self.client.get(url)

        # Assert
        self.assertContains(before, 'I am not (yet) a member')
        self.assertEqual(Registration.objects.get().prospective_member, Registration.ProspectiveMember.YES)
        self.assertNotContains(after, 'I am not (yet) a member')
