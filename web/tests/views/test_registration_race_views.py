from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from backoffice.models import Event, Program, Registration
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
