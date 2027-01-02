import re
from datetime import timedelta
from urllib.parse import urlparse

from django.core.signing import TimestampSigner
from django.test import TestCase
from django.contrib.auth.models import User
from django.utils import timezone
from django.urls import reverse
from django.core import mail

from backoffice.models import Event, Program, UserProfile, Registration, Ride, Route, SpeedRange
from backoffice.services.registration_service import VERIFICATION_TOKEN_SALT
from backoffice.tests.access import allow_managing_registrations


class RegistrationViewPhoneTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            name="Test Event",
            program=self.program,
            starts_at=now + timezone.timedelta(days=3),
            registration_closes_at=now + timezone.timedelta(days=2),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False
        )

    def test_registration_form_initial_data_user_with_profile_and_phone(self):
        # Arrange
        user = User.objects.create_user(
            username='testuser@example.com',
            email='testuser@example.com',
            first_name='Test',
            last_name='User'
        )
        # Profile is automatically created by signals, just update the phone
        user.profile.phone = '+16135550100'
        user.profile.save()
        
        self.client.force_login(user)

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertEqual(form.initial['first_name'], 'Test')
        self.assertEqual(form.initial['last_name'], 'User')
        self.assertEqual(form.initial['email'], 'testuser@example.com')
        self.assertEqual(form.initial['phone'], '+16135550100')

    def test_registration_form_initial_data_user_with_profile_no_phone(self):
        # Arrange
        user = User.objects.create_user(
            username='testuser@example.com',
            email='testuser@example.com',
            first_name='Test',
            last_name='User'
        )
        # Profile is automatically created by signals with empty phone by default
        
        self.client.force_login(user)

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertEqual(form.initial['first_name'], 'Test')
        self.assertEqual(form.initial['last_name'], 'User')
        self.assertEqual(form.initial['email'], 'testuser@example.com')
        self.assertEqual(form.initial['phone'], '')

    def test_registration_form_initial_data_user_with_empty_phone(self):
        # Arrange
        user = User.objects.create_user(
            username='testuser@example.com',
            email='testuser@example.com',
            first_name='Test',
            last_name='User'
        )
        # Profile is automatically created by signals, but let's test with empty phone
        user.profile.phone = ''
        user.profile.save()
        
        self.client.force_login(user)

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertEqual(form.initial['first_name'], 'Test')
        self.assertEqual(form.initial['last_name'], 'User')
        self.assertEqual(form.initial['email'], 'testuser@example.com')
        self.assertEqual(form.initial['phone'], '')

    def test_registration_form_initial_data_anonymous_user(self):
        # Arrange - no user login

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertNotIn('first_name', form.initial)
        self.assertNotIn('last_name', form.initial)
        self.assertNotIn('email', form.initial)
        self.assertNotIn('phone', form.initial)

    def test_registration_form_submission_updates_existing_profile(self):
        # Arrange
        user = User.objects.create_user(
            username='testuser@example.com',
            email='testuser@example.com',
            first_name='Test',
            last_name='User'
        )
        # Profile is automatically created by signals
        initial_phone = user.profile.phone
        
        self.client.force_login(user)

        form_data = {
            'first_name': 'Test',
            'last_name': 'User',
            'email': 'testuser@example.com',
            'phone': '+16139876543',
        }

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), form_data)

        # Assert
        self.assertEqual(response.status_code, 302)  # Redirect to success page
        
        # Check that the profile was updated with the new phone number
        user.refresh_from_db()
        self.assertTrue(hasattr(user, 'profile'))
        self.assertEqual(str(user.profile.phone), '+16139876543')

    def test_anonymous_registration_does_not_overwrite_existing_user_pii(self):
        # Arrange
        user = User.objects.create_user(
            username='victim@example.com',
            email='victim@example.com',
            first_name='Real',
            last_name='Member',
        )
        user.profile.phone = '+16135550100'
        user.profile.save()

        form_data = {
            'first_name': 'Injected',
            'last_name': 'Name',
            'email': 'victim@example.com',
            'phone': '+16139999999',
        }

        # Act - anonymous (not logged in) submission targeting the victim's email
        response = self.client.post(reverse('registration_create', args=[self.event.id]), form_data)

        # Assert
        self.assertEqual(response.status_code, 302)
        user.refresh_from_db()
        self.assertEqual(user.first_name, 'Real')
        self.assertEqual(user.last_name, 'Member')
        user.profile.refresh_from_db()
        self.assertEqual(str(user.profile.phone), '+16135550100')

    def test_registration_form_stores_phone_in_registration_record(self):
        # Arrange
        user = User.objects.create_user(
            username='phonetest@example.com',
            email='phonetest@example.com',
            first_name='Phone',
            last_name='Test'
        )

        self.client.force_login(user)

        form_data = {
            'first_name': 'Phone',
            'last_name': 'Test', 
            'email': 'phonetest@example.com',
            'phone': '+16135551234',
        }

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), form_data)

        # Assert
        self.assertEqual(response.status_code, 302)  # Redirect to success page
        
        # Check that a registration was created
        from backoffice.models import Registration
        registrations = Registration.objects.filter(user=user, event=self.event)
        self.assertEqual(registrations.count(), 1)
        
        # Check that the registration record has the phone number
        registration = registrations.first()
        self.assertEqual(str(registration.phone), '+16135551234')
        
        # Also verify the user profile was updated
        user.refresh_from_db()
        self.assertEqual(str(user.profile.phone), '+16135551234')

    def test_registration_form_stores_phone_for_anonymous_user(self):
        # Arrange - no user login (anonymous registration)
        form_data = {
            'first_name': 'Anonymous',
            'last_name': 'User',
            'email': 'anonymous@example.com',
            'phone': '+16135559876',
        }

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), form_data)

        # Assert
        self.assertEqual(response.status_code, 302)  # Redirect to success page
        
        # Check that a registration was created
        from backoffice.models import Registration
        registrations = Registration.objects.filter(email='anonymous@example.com', event=self.event)
        self.assertEqual(registrations.count(), 1)
        
        # Check that the registration record has the phone number
        registration = registrations.first()
        self.assertEqual(str(registration.phone), '+16135559876')
        
        # Verify user was created and profile has phone
        from django.contrib.auth.models import User
        users = User.objects.filter(email='anonymous@example.com')
        self.assertEqual(users.count(), 1)
        user = users.first()
        self.assertEqual(str(user.profile.phone), '+16135559876')


class RegistrationEmergencyContactTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            name="Test Event",
            program=self.program,
            starts_at=now + timezone.timedelta(days=3),
            registration_closes_at=now + timezone.timedelta(days=2),
            requires_emergency_contact=True,
            ride_leaders_wanted=False,
            requires_membership=False,
        )
        self.event_no_ec = Event.objects.create(
            name="No EC Event",
            program=self.program,
            starts_at=now + timezone.timedelta(days=3),
            registration_closes_at=now + timezone.timedelta(days=2),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False,
        )

    def test_registration_form_prefills_emergency_contact_from_profile(self):
        # Arrange
        user = User.objects.create_user(
            username='ecuser@example.com',
            email='ecuser@example.com',
            first_name='Test',
            last_name='User',
        )
        user.profile.emergency_contact_name = 'Jane Doe'
        user.profile.emergency_contact_phone = '613-555-0199'
        user.profile.save()
        self.client.force_login(user)

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertEqual(form.initial['emergency_contact_name'], 'Jane Doe')
        self.assertEqual(form.initial['emergency_contact_phone'], '613-555-0199')

    def test_registration_form_no_emergency_contact_prefill_for_anonymous_user(self):
        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertNotIn('emergency_contact_name', form.initial)

    def test_registration_saves_emergency_contact_to_profile(self):
        # Arrange
        user = User.objects.create_user(
            username='ecsave@example.com',
            email='ecsave@example.com',
            first_name='Test',
            last_name='User',
        )
        self.client.force_login(user)

        form_data = {
            'first_name': 'Test',
            'last_name': 'User',
            'email': 'ecsave@example.com',
            'phone': '+16135551234',
            'emergency_contact_name': 'John Smith',
            'emergency_contact_phone': '613-555-0200',
        }

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), form_data)

        # Assert
        self.assertEqual(response.status_code, 302)
        user.profile.refresh_from_db()
        self.assertEqual(user.profile.emergency_contact_name, 'John Smith')
        self.assertEqual(user.profile.emergency_contact_phone, '613-555-0200')

    def test_registration_without_emergency_contact_does_not_wipe_profile(self):
        # Arrange
        user = User.objects.create_user(
            username='eckeep@example.com',
            email='eckeep@example.com',
            first_name='Test',
            last_name='User',
        )
        user.profile.emergency_contact_name = 'Existing Contact'
        user.profile.emergency_contact_phone = '613-555-0100'
        user.profile.save()
        self.client.force_login(user)

        form_data = {
            'first_name': 'Test',
            'last_name': 'User',
            'email': 'eckeep@example.com',
            'phone': '+16135551234',
        }

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event_no_ec.id]), form_data)

        # Assert
        self.assertEqual(response.status_code, 302)
        user.profile.refresh_from_db()
        self.assertEqual(user.profile.emergency_contact_name, 'Existing Contact')
        self.assertEqual(user.profile.emergency_contact_phone, '613-555-0100')


class RegistrationCollapsedSectionTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            name="Test Event",
            program=self.program,
            starts_at=now + timezone.timedelta(days=3),
            registration_closes_at=now + timezone.timedelta(days=2),
            requires_emergency_contact=True,
            ride_leaders_wanted=False,
            requires_membership=False,
        )

    def _create_user(self, with_phone=True, with_emergency_contact=True):
        user = User.objects.create_user(
            username='collapse@example.com',
            email='collapse@example.com',
            first_name='Collapse',
            last_name='User',
        )
        if with_phone:
            user.profile.phone = '+16135550100'
        if with_emergency_contact:
            user.profile.emergency_contact_name = 'Jane Doe'
            user.profile.emergency_contact_phone = '613-555-0199'
        user.profile.save()
        return user

    def test_contact_section_collapsed_for_signed_in_user_with_complete_details(self):
        # Arrange
        user = self._create_user()
        self.client.force_login(user)

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['contact_collapsed'])
        self.assertTrue(response.context['emergency_collapsed'])

    def test_contact_section_expanded_for_anonymous_user(self):
        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['contact_collapsed'])
        self.assertFalse(response.context['emergency_collapsed'])

    def test_contact_section_expanded_when_phone_missing(self):
        # Arrange
        user = self._create_user(with_phone=False)
        self.client.force_login(user)

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['contact_collapsed'])
        self.assertTrue(response.context['emergency_collapsed'])

    def test_emergency_section_expanded_when_no_emergency_contact_on_profile(self):
        # Arrange
        user = self._create_user(with_emergency_contact=False)
        self.client.force_login(user)

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['contact_collapsed'])
        self.assertFalse(response.context['emergency_collapsed'])

    def test_emergency_section_not_collapsed_when_event_does_not_require_it(self):
        # Arrange
        event = Event.objects.create(
            name="No EC Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=3),
            registration_closes_at=timezone.now() + timezone.timedelta(days=2),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False,
        )
        user = self._create_user()
        self.client.force_login(user)

        # Act
        response = self.client.get(reverse('registration_create', args=[event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['emergency_collapsed'])

    def test_contact_section_expanded_when_contact_field_has_error(self):
        # Arrange
        user = self._create_user()
        self.client.force_login(user)

        form_data = {
            'first_name': 'C',
            'last_name': 'User',
            'email': user.email,
            'phone': '+16135550100',
            'emergency_contact_name': 'Jane Doe',
            'emergency_contact_phone': '613-555-0199',
        }

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), form_data)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['contact_collapsed'])
        self.assertTrue(response.context['emergency_collapsed'])

    def test_contact_section_stays_collapsed_when_error_is_elsewhere(self):
        # Arrange
        route = Route.objects.create(name="Test Route")
        ride = Ride.objects.create(event=self.event, name="Test Ride", route=route)
        speed_range = SpeedRange.objects.create(lower_limit=20, upper_limit=25)
        ride.speed_ranges.add(speed_range)
        user = self._create_user()
        self.client.force_login(user)

        form_data = {
            'first_name': 'Collapse',
            'last_name': 'User',
            'email': 'collapse@example.com',
            'phone': '+16135550100',
            'emergency_contact_name': 'Jane Doe',
            'emergency_contact_phone': '613-555-0199',
        }

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), form_data)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertIn('ride', response.context['form'].errors)
        self.assertTrue(response.context['contact_collapsed'])
        self.assertTrue(response.context['emergency_collapsed'])

    def test_has_event_fields_reflects_form_contents(self):
        # Arrange
        user = self._create_user()
        self.client.force_login(user)

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertFalse(response.context['has_event_fields'])

    def test_field_order_puts_contact_details_before_event_fields(self):
        # Arrange
        route = Route.objects.create(name="Test Route")
        Ride.objects.create(event=self.event, name="Test Ride", route=route)

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        field_names = list(response.context['form'].fields)
        self.assertLess(field_names.index('emergency_contact_name'), field_names.index('ride'))


class RegistrationWithdrawAccessControlTests(TestCase):
    def setUp(self):
        now = timezone.now()
        program = Program.objects.create(name="Test Program")

        self.event = Event.objects.create(
            name="Test Event",
            program=program,
            starts_at=now + timedelta(days=7),
            ends_at=now + timedelta(days=7, hours=3),
            registration_closes_at=now + timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False
        )

        self.started_event = Event.objects.create(
            name="Started Event",
            program=program,
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=2),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False
        )

        self.user_a = User.objects.create_user(
            username='user_a',
            email='user_a@example.com',
            first_name='User',
            last_name='A'
        )
        self.user_a.profile.phone = '+16135550100'
        self.user_a.profile.save()

        self.user_b = User.objects.create_user(
            username='user_b',
            email='user_b@example.com',
            first_name='User',
            last_name='B'
        )
        self.user_b.profile.phone = '+0987654321'
        self.user_b.profile.save()

        self.registration_a = Registration.objects.create(
            event=self.event,
            user=self.user_a,
            name='User A',
            first_name='User',
            last_name='A',
            email='user_a@example.com',
            state='confirmed'
        )

        self.registration_b = Registration.objects.create(
            event=self.event,
            user=self.user_b,
            name='User B',
            first_name='User',
            last_name='B',
            email='user_b@example.com',
            state='confirmed'
        )

    def test_user_can_withdraw_own_registration(self):
        self.client.force_login(self.user_a)

        response = self.client.post(
            reverse('registration_withdraw', kwargs={'registration_id': self.registration_a.id})
        )

        self.assertEqual(response.status_code, 302)
        updated_registration = Registration.objects.get(id=self.registration_a.id)
        self.assertEqual(updated_registration.state, 'withdrawn')

    def test_withdrawing_sends_confirmation_email_to_the_user(self):
        # Arrange
        self.client.force_login(self.user_a)
        mail.outbox = []

        # Act
        self.client.post(
            reverse('registration_withdraw', kwargs={'registration_id': self.registration_a.id})
        )

        # Assert
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.registration_a.email])

    def test_user_cannot_withdraw_after_event_has_started(self):
        # Arrange
        registration = Registration.objects.create(
            event=self.started_event,
            user=self.user_a,
            state='confirmed'
        )
        self.client.force_login(self.user_a)

        # Act
        response = self.client.post(
            reverse('registration_withdraw', kwargs={'registration_id': registration.id})
        )

        # Assert
        self.assertEqual(response.status_code, 302)
        updated_registration = Registration.objects.get(id=registration.id)
        self.assertEqual(updated_registration.state, 'confirmed')

    def test_user_cannot_withdraw_from_cancelled_event(self):
        # Arrange
        self.event.cancel()
        self.event.save()
        self.client.force_login(self.user_a)

        # Act
        response = self.client.post(
            reverse('registration_withdraw', kwargs={'registration_id': self.registration_a.id})
        )

        # Assert
        self.assertEqual(response.status_code, 302)
        updated_registration = Registration.objects.get(id=self.registration_a.id)
        self.assertEqual(updated_registration.state, 'confirmed')

    def test_withdraw_redirects_to_safe_next_target(self):
        self.client.force_login(self.user_a)

        response = self.client.post(
            reverse('registration_withdraw', kwargs={'registration_id': self.registration_a.id}),
            {'next': f'/events/{self.event.id}'}
        )

        self.assertRedirects(response, f'/events/{self.event.id}')

    def test_withdraw_ignores_next_target_from_query_string(self):
        # Arrange
        self.client.force_login(self.user_a)

        # Act
        response = self.client.get(
            reverse('registration_withdraw', kwargs={'registration_id': self.registration_a.id})
            + f'?next=/events/{self.event.id}'
        )

        # Assert
        self.assertRedirects(response, reverse('profile'))

    def test_withdraw_ignores_external_next_target(self):
        self.client.force_login(self.user_a)

        response = self.client.post(
            reverse('registration_withdraw', kwargs={'registration_id': self.registration_a.id}),
            {'next': 'https://evil.example.com/'}
        )

        self.assertRedirects(response, reverse('profile'))

    def test_user_cannot_withdraw_other_user_registration(self):
        self.client.force_login(self.user_a)

        response = self.client.post(
            reverse('registration_withdraw', kwargs={'registration_id': self.registration_b.id})
        )

        self.assertEqual(response.status_code, 404)
        updated_registration = Registration.objects.get(id=self.registration_b.id)
        self.assertEqual(updated_registration.state, 'confirmed')

    def test_unauthenticated_cannot_withdraw_registration(self):
        response = self.client.post(
            reverse('registration_withdraw', kwargs={'registration_id': self.registration_a.id})
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)
        updated_registration = Registration.objects.get(id=self.registration_a.id)
        self.assertEqual(updated_registration.state, 'confirmed')

    def test_withdraw_with_invalid_id_returns_404(self):
        self.client.force_login(self.user_a)

        response = self.client.post(
            reverse('registration_withdraw', kwargs={'registration_id': 99999})
        )

        self.assertEqual(response.status_code, 404)

    def test_staff_cannot_withdraw_other_user_registration(self):
        staff_user = User.objects.create_user(
            username='staff',
            email='staff@example.com',
            is_staff=True
        )
        self.client.force_login(staff_user)

        response = self.client.post(
            reverse('registration_withdraw', kwargs={'registration_id': self.registration_a.id})
        )

        self.assertEqual(response.status_code, 404)
        updated_registration = Registration.objects.get(id=self.registration_a.id)
        self.assertEqual(updated_registration.state, 'confirmed')


class RidersListAvailabilityTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.program = Program.objects.create(name="Test Program")
        self.route = Route.objects.create(name="Test Route")

    def _create_event_with_registration(self, ends_at):
        event = Event.objects.create(
            name="Test Event",
            program=self.program,
            starts_at=ends_at - timezone.timedelta(hours=2),
            ends_at=ends_at,
            registration_closes_at=ends_at - timezone.timedelta(hours=3),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False,
        )
        ride = Ride.objects.create(event=event, route=self.route, ordering=1)
        user = User.objects.create_user(
            username='rider@example.com',
            email='rider@example.com',
            first_name='Test',
            last_name='Rider',
        )
        reg = Registration.objects.create(
            event=event,
            user=user,
            name='Test Rider',
            first_name='Test',
            last_name='Rider',
            email='rider@example.com',
            ride=ride,
        )
        reg.confirm()
        reg.save()
        return event

    def test_riders_list_shows_riders_for_recent_event(self):
        # Arrange
        event = self._create_event_with_registration(
            ends_at=self.now - timezone.timedelta(hours=24)
        )

        # Act
        response = self.client.get(reverse('riders_list', args=[event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['registrations_available'])
        self.assertEqual(len(response.context['all_riders']), 1)

    def test_riders_list_hides_riders_for_old_event(self):
        # Arrange
        event = self._create_event_with_registration(
            ends_at=self.now - timezone.timedelta(hours=80)
        )

        # Act
        response = self.client.get(reverse('riders_list', args=[event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['registrations_available'])
        self.assertEqual(len(response.context['all_riders']), 0)
        self.assertEqual(response.context['registration_count'], 1)

    def test_riders_list_shows_unavailability_message_for_old_event(self):
        # Arrange
        event = self._create_event_with_registration(
            ends_at=self.now - timezone.timedelta(hours=80)
        )

        # Act
        response = self.client.get(reverse('riders_list', args=[event.id]))

        # Assert
        self.assertContains(response, 'Registration details are no longer available')


class EventDetailAvailabilityTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.program = Program.objects.create(name="Test Program")
        self.route = Route.objects.create(name="Test Route")

    def _create_event_with_ride(self, ends_at):
        event = Event.objects.create(
            name="Test Event",
            program=self.program,
            starts_at=ends_at - timezone.timedelta(hours=2),
            ends_at=ends_at,
            registration_closes_at=ends_at - timezone.timedelta(hours=3),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False,
        )
        Ride.objects.create(event=event, route=self.route, ordering=1)
        speed_range = SpeedRange.objects.create(lower_limit=25, upper_limit=30)
        event.ride_set.first().speed_ranges.add(speed_range)
        return event

    def test_event_detail_shows_rides_for_recent_event(self):
        # Arrange
        event = self._create_event_with_ride(
            ends_at=self.now - timezone.timedelta(hours=24)
        )

        # Act
        response = self.client.get(reverse('event_detail', args=[event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['registrations_available'])
        self.assertTrue(len(response.context['rides']) > 0)

    def test_event_detail_hides_rides_for_old_event(self):
        # Arrange
        event = self._create_event_with_ride(
            ends_at=self.now - timezone.timedelta(hours=80)
        )

        # Act
        response = self.client.get(reverse('event_detail', args=[event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['registrations_available'])
        self.assertEqual(len(response.context['rides']), 0)


class RegistrationCreateErrorCaseTests(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name="Test Program")

    def test_registration_returns_400_for_cancelled_event(self):
        event = Event.objects.create(
            name="Cancelled Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
        )
        event.cancel()
        event.save()

        response = self.client.get(reverse('registration_create', args=[event.id]))

        self.assertEqual(response.status_code, 400)
        self.assertIn(b'Event is cancelled', response.content)

    def test_registration_returns_404_for_archived_event(self):
        event = Event.objects.create(
            name="Archived Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
        )
        event.archive()
        event.save()

        response = self.client.get(reverse('registration_create', args=[event.id]))

        self.assertEqual(response.status_code, 404)

    def test_registration_returns_400_when_registration_closed(self):
        event = Event.objects.create(
            name="Closed Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() - timezone.timedelta(days=1)
        )

        response = self.client.get(reverse('registration_create', args=[event.id]))

        self.assertEqual(response.status_code, 400)
        self.assertIn(b'Registration is closed', response.content)

    def test_registration_returns_400_for_external_registration_url(self):
        event = Event.objects.create(
            name="External Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            external_registration_url='https://example.com/register'
        )

        response = self.client.get(reverse('registration_create', args=[event.id]))

        self.assertEqual(response.status_code, 400)
        self.assertIn(b'Event uses external registration', response.content)

    def test_registration_returns_400_when_at_capacity(self):
        event = Event.objects.create(
            name="Full Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            registration_limit=1
        )
        user = User.objects.create_user(username='existinguser', email='existing@example.com')
        registration = Registration.objects.create(
            user=user,
            event=event,
            name="Existing User",
            first_name="Existing",
            last_name="User",
            email="existing@example.com"
        )
        registration.confirm()
        registration.save()

        response = self.client.get(reverse('registration_create', args=[event.id]))

        self.assertEqual(response.status_code, 400)
        self.assertIn(b'Event has reached capacity', response.content)

    def test_registration_returns_404_for_nonexistent_event(self):
        response = self.client.get(reverse('registration_create', args=[99999]))

        self.assertEqual(response.status_code, 404)

    def test_post_registration_returns_400_for_cancelled_event(self):
        event = Event.objects.create(
            name="Cancelled Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
        )
        event.cancel()
        event.save()

        form_data = {
            'first_name': 'Test',
            'last_name': 'User',
            'email': 'test@example.com',
            'phone': '+16135550100',
        }

        response = self.client.post(reverse('registration_create', args=[event.id]), form_data)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Registration.objects.filter(event=event).count(), 0)


class RegistrationFullFlowTests(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name="Test Program")
        self.route = Route.objects.create(name="Test Route")
        mail.outbox = []

    def test_basic_registration_flow_anonymous_requires_verification(self):
        event = Event.objects.create(
            name="Simple Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False
        )

        form_data = {
            'first_name': 'Test',
            'last_name': 'User',
            'email': 'testuser@example.com',
            'phone': '+16135550100',
        }

        response = self.client.post(reverse('registration_create', args=[event.id]), form_data)

        self.assertEqual(response.status_code, 302)
        self.assertIn('verification-sent', response.url)

        registration = Registration.objects.get(event=event)
        self.assertEqual(registration.first_name, 'Test')
        self.assertEqual(registration.last_name, 'User')
        self.assertEqual(registration.email, 'testuser@example.com')
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)

        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Verify', mail.outbox[0].subject)
        self.assertEqual(mail.outbox[0].to, ['testuser@example.com'])

    def test_registration_with_ride_and_speed_range(self):
        event = Event.objects.create(
            name="Ride Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False
        )
        ride = Ride.objects.create(name="Morning Ride", event=event, route=self.route)
        speed_range = SpeedRange.objects.create(lower_limit=20, upper_limit=25)
        ride.speed_ranges.add(speed_range)

        form_data = {
            'first_name': 'Rider',
            'last_name': 'Test',
            'email': 'rider@example.com',
            'phone': '+16135550100',
            'ride': ride.id,
            'speed_range_preference': speed_range.id,
        }

        response = self.client.post(reverse('registration_create', args=[event.id]), form_data)

        self.assertEqual(response.status_code, 302)

        registration = Registration.objects.get(event=event)
        self.assertEqual(registration.ride, ride)
        self.assertEqual(registration.speed_range_preference, speed_range)
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)

    def test_registration_with_emergency_contact(self):
        event = Event.objects.create(
            name="Emergency Contact Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=True,
            ride_leaders_wanted=False,
            requires_membership=False
        )

        form_data = {
            'first_name': 'Emergency',
            'last_name': 'Test',
            'email': 'emergency@example.com',
            'phone': '+16135550100',
            'emergency_contact_name': 'John Doe',
            'emergency_contact_phone': '+9876543210',
        }

        response = self.client.post(reverse('registration_create', args=[event.id]), form_data)

        self.assertEqual(response.status_code, 302)

        registration = Registration.objects.get(event=event)
        self.assertEqual(registration.emergency_contact_name, 'John Doe')
        self.assertEqual(registration.emergency_contact_phone, '+9876543210')
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)

    def test_registration_with_ride_leader_preference(self):
        event = Event.objects.create(
            name="Ride Leader Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=True,
            requires_membership=False
        )

        form_data = {
            'first_name': 'Leader',
            'last_name': 'Test',
            'email': 'leader@example.com',
            'phone': '+16135550100',
            'ride_leader_preference': Registration.RideLeaderPreference.YES,
        }

        response = self.client.post(reverse('registration_create', args=[event.id]), form_data)

        self.assertEqual(response.status_code, 302)

        registration = Registration.objects.get(event=event)
        self.assertEqual(registration.ride_leader_preference, Registration.RideLeaderPreference.YES)
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)

    def test_registration_with_all_options(self):
        event = Event.objects.create(
            name="Full Options Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=True,
            ride_leaders_wanted=True,
            requires_membership=False
        )
        ride = Ride.objects.create(name="Full Ride", event=event, route=self.route)
        speed_range = SpeedRange.objects.create(lower_limit=25, upper_limit=30)
        ride.speed_ranges.add(speed_range)

        form_data = {
            'first_name': 'Full',
            'last_name': 'Test',
            'email': 'full@example.com',
            'phone': '+16135550100',
            'ride': ride.id,
            'speed_range_preference': speed_range.id,
            'emergency_contact_name': 'Emergency Person',
            'emergency_contact_phone': '+9999999999',
            'ride_leader_preference': Registration.RideLeaderPreference.YES,
        }

        response = self.client.post(reverse('registration_create', args=[event.id]), form_data)

        self.assertEqual(response.status_code, 302)

        registration = Registration.objects.get(event=event)
        self.assertEqual(registration.first_name, 'Full')
        self.assertEqual(registration.last_name, 'Test')
        self.assertEqual(registration.email, 'full@example.com')
        self.assertEqual(registration.ride, ride)
        self.assertEqual(registration.speed_range_preference, speed_range)
        self.assertEqual(registration.emergency_contact_name, 'Emergency Person')
        self.assertEqual(registration.emergency_contact_phone, '+9999999999')
        self.assertEqual(registration.ride_leader_preference, Registration.RideLeaderPreference.YES)
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)

        self.assertEqual(len(mail.outbox), 1)

    def test_authenticated_user_registration_flow(self):
        user = User.objects.create_user(
            username='authuser',
            email='authuser@example.com',
            first_name='Auth',
            last_name='User'
        )
        user.profile.phone = '+16135550100'
        user.profile.save()

        event = Event.objects.create(
            name="Auth Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False
        )

        self.client.force_login(user)

        response = self.client.get(reverse('registration_create', args=[event.id]))
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertEqual(form.initial['first_name'], 'Auth')
        self.assertEqual(form.initial['last_name'], 'User')
        self.assertEqual(form.initial['email'], 'authuser@example.com')

        form_data = {
            'first_name': 'Auth',
            'last_name': 'User',
            'email': 'authuser@example.com',
            'phone': '+16135550100',
        }

        response = self.client.post(reverse('registration_create', args=[event.id]), form_data)

        self.assertEqual(response.status_code, 302)

        registration = Registration.objects.get(event=event)
        self.assertEqual(registration.user, user)
        self.assertEqual(registration.state, Registration.STATE_CONFIRMED)

    def test_registration_creates_user_for_anonymous(self):
        event = Event.objects.create(
            name="Anon Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False
        )

        form_data = {
            'first_name': 'New',
            'last_name': 'Person',
            'email': 'newperson@example.com',
            'phone': '+16135550100',
        }

        response = self.client.post(reverse('registration_create', args=[event.id]), form_data)

        self.assertEqual(response.status_code, 302)

        self.assertTrue(User.objects.filter(email='newperson@example.com').exists())
        user = User.objects.get(email='newperson@example.com')
        self.assertEqual(user.first_name, 'New')
        self.assertEqual(user.last_name, 'Person')

        registration = Registration.objects.get(event=event)
        self.assertEqual(registration.user, user)

    def test_anonymous_registration_redirects_to_verification_sent(self):
        event = Event.objects.create(
            name="Redirect Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False
        )

        form_data = {
            'first_name': 'Redirect',
            'last_name': 'Test',
            'email': 'redirect@example.com',
            'phone': '+16135550100',
        }

        response = self.client.post(reverse('registration_create', args=[event.id]), form_data)

        self.assertEqual(response.status_code, 302)
        self.assertIn('verification-sent', response.url)

    def test_anonymous_verified_user_redirects_to_verification_sent(self):
        # Arrange
        user = User.objects.create_user(
            username='verified@example.com',
            email='verified@example.com',
            first_name='Verified',
            last_name='User',
        )
        user.profile.email_verified = True
        user.profile.save()

        event = Event.objects.create(
            name="Verified Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False,
        )

        form_data = {
            'first_name': 'Verified',
            'last_name': 'User',
            'email': 'verified@example.com',
            'phone': '+16135550100',
        }

        # Act
        response = self.client.post(reverse('registration_create', args=[event.id]), form_data)

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertIn('verification-sent', response.url)


class AnonymousRegistrationVerificationTests(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            name="Flagged Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False,
        )
        self.user = User.objects.create_user(
            username='verified@example.com',
            email='verified@example.com',
            first_name='Verified',
            last_name='User',
        )
        self.user.profile.email_verified = True
        self.user.profile.save()
        self.form_data = {
            'first_name': 'Verified',
            'last_name': 'User',
            'email': 'verified@example.com',
            'phone': '+16135550100',
        }
        mail.outbox = []

    def test_anonymous_verified_user_held_for_verification(self):
        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertIn('verification-sent', response.url)
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Verify', mail.outbox[0].subject)

    def test_signed_in_user_confirmed_directly(self):
        # Arrange
        self.client.force_login(self.user)

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertIn('submitted', response.url)
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.state, Registration.STATE_CONFIRMED)

    def test_anonymous_unverified_user_held_for_verification(self):
        # Arrange
        self.user.profile.email_verified = False
        self.user.profile.save()

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertIn('verification-sent', response.url)
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)


class RegistrationVerifyViewTests(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            name="Test Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
        )
        self.user = User.objects.create_user(
            username='verify@example.com',
            email='verify@example.com',
            first_name='Verify',
            last_name='User',
        )
        self.registration = Registration.objects.create(
            event=self.event,
            user=self.user,
            name="Verify User",
            first_name="Verify",
            last_name="User",
            email="verify@example.com",
        )
        self.registration.hold_for_verification()
        self.registration.save()
        mail.outbox = []

    def test_verify_valid_token_confirms_and_logs_in(self):
        # Arrange
        signer = TimestampSigner(salt=VERIFICATION_TOKEN_SALT)
        token = signer.sign(str(self.registration.id))

        # Act
        response = self.client.get(reverse('registration_verify') + f'?token={token}')

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/registrations/verification_success.html')
        updated = Registration.objects.get(pk=self.registration.pk)
        self.assertEqual(updated.state, Registration.STATE_CONFIRMED)
        self.assertEqual(int(self.client.session['_auth_user_id']), self.user.pk)

    def test_verify_does_not_sign_in_when_registration_email_differs_from_account(self):
        # Arrange
        Registration.objects.filter(pk=self.registration.pk).update(email='someone-else@example.com')
        token = TimestampSigner(salt=VERIFICATION_TOKEN_SALT).sign(str(self.registration.id))

        # Act
        response = self.client.get(reverse('registration_verify') + f'?token={token}')

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_staff_cannot_redirect_a_verification_link_to_themselves(self):
        # Arrange
        staff = User.objects.create_user(
            username='staff@example.com', email='staff@example.com', is_staff=True
        )
        allow_managing_registrations(staff)
        form_data = {
            'first_name': 'Verify', 'last_name': 'User',
            'email': 'verify@example.com', 'phone': '+16135550100',
            'membership_confirmation': 'on',
        }
        self.client.force_login(staff)
        self.client.post(
            reverse('staff_registration_edit', args=[self.event.id, self.registration.id]),
            {**form_data, 'email': 'staff@example.com'},
        )
        self.client.logout()
        edited = Registration.objects.get(pk=self.registration.pk)
        self.assertEqual(edited.email, 'staff@example.com')
        mail.outbox = []

        # Act
        self.client.post(reverse('registration_create', args=[self.event.id]), form_data)

        # Assert
        self.assertEqual([message.to for message in mail.outbox], [['verify@example.com']])
        self.assertEqual(Registration.objects.get(pk=self.registration.pk).email, 'verify@example.com')

    def test_verify_invalid_token_shows_error(self):
        # Act
        response = self.client.get(reverse('registration_verify') + '?token=invalid-token')

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/registrations/verification_failed.html')
        self.assertEqual(response.context['reason'], 'invalid')

    def test_verify_missing_token_shows_error(self):
        # Act
        response = self.client.get(reverse('registration_verify'))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/registrations/verification_failed.html')

    def test_verify_already_confirmed_shows_not_found(self):
        # Arrange
        self.registration.confirm()
        self.registration.save()
        signer = TimestampSigner(salt=VERIFICATION_TOKEN_SALT)
        token = signer.sign(str(self.registration.id))

        # Act
        response = self.client.get(reverse('registration_verify') + f'?token={token}')

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/registrations/verification_failed.html')
        self.assertEqual(response.context['reason'], 'not_found')

    def test_verify_while_registration_is_paused_says_so_and_signs_nobody_in(self):
        # Arrange
        Event.objects.filter(pk=self.event.pk).update(state=Event.STATE_DRAFT)
        token = TimestampSigner(salt=VERIFICATION_TOKEN_SALT).sign(str(self.registration.id))

        # Act
        response = self.client.get(reverse('registration_verify') + f'?token={token}')

        # Assert
        self.assertContains(response, 'Registration Closed for Now')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_verify_after_the_event_filled_up_says_the_rider_was_declined(self):
        # Arrange
        Event.objects.filter(pk=self.event.pk).update(registration_limit=1, name='Hills & Coffee')
        Registration.objects.create(
            event=self.event, name='Early Rider', first_name='Early', last_name='Rider',
            email='early@example.com', state=Registration.STATE_CONFIRMED)
        token = TimestampSigner(salt=VERIFICATION_TOKEN_SALT).sign(str(self.registration.id))

        # Act
        response = self.client.get(reverse('registration_verify') + f'?token={token}')

        # Assert
        self.assertContains(response, "You're Not Registered")
        self.assertContains(response, 'Hills &amp; Coffee')
        self.assertContains(
            response, 'had no spots left when you confirmed your email address, so your registration was declined.')
        self.assertContains(response, reverse('event_detail', args=[self.event.id]))
        self.assertNotContains(response, 'Early Rider')
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(
            Registration.objects.get(pk=self.registration.pk).state, Registration.STATE_UNVERIFIED)
        self.assertEqual(mail.outbox, [])

    def test_declined_rider_is_not_told_to_register_again_after_registration_closed(self):
        # Arrange
        Event.objects.filter(pk=self.event.pk).update(
            registration_limit=0, registration_closes_at=timezone.now() - timezone.timedelta(minutes=5))
        token = TimestampSigner(salt=VERIFICATION_TOKEN_SALT).sign(str(self.registration.id))

        # Act
        response = self.client.get(reverse('registration_verify') + f'?token={token}')

        # Assert
        self.assertContains(response, "You're Not Registered")
        self.assertContains(response, 'A spot is only yours once you confirm.')
        self.assertNotContains(response, 'register again')

    def test_verify_for_a_cancelled_event_says_so_and_signs_nobody_in(self):
        # Arrange
        self.event.cancel()
        self.event.save()
        token = TimestampSigner(salt=VERIFICATION_TOKEN_SALT).sign(str(self.registration.id))

        # Act
        response = self.client.get(reverse('registration_verify') + f'?token={token}')

        # Assert
        self.assertContains(response, 'This event has been cancelled, so you are not registered for it.')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_verification_sent_page_renders(self):
        # Act
        response = self.client.get(reverse('registration_verification_sent'))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/registrations/verification_sent.html')


class RegistrationDisabledTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            name="No Registration Event",
            program=self.program,
            starts_at=now + timezone.timedelta(days=3),
            registration_enabled=False,
            registration_closes_at=None,
        )

    def test_registration_create_blocked_when_disabled(self):
        # Arrange
        url = reverse('registration_create', args=[self.event.id])

        # Act
        response = self.client.post(url, {
            'first_name': 'Test',
            'last_name': 'User',
            'email': 'test@example.com',
            'phone': '+16135550100',
        })

        # Assert
        self.assertEqual(response.status_code, 400)

    def test_registration_create_get_blocked_when_disabled(self):
        # Arrange
        url = reverse('registration_create', args=[self.event.id])

        # Act
        response = self.client.get(url)

        # Assert
        self.assertEqual(response.status_code, 400)

class RegistrationEmailLockdownTests(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            name="Lockdown Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False,
        )
        self.user = User.objects.create_user(
            username='member@example.com',
            email='member@example.com',
            first_name='Member',
            last_name='User',
        )
        mail.outbox = []

    def test_email_field_disabled_when_signed_in(self):
        # Arrange
        self.client.force_login(self.user)

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['form'].fields['email'].disabled)

    def test_email_field_editable_when_anonymous(self):
        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['form'].fields['email'].disabled)

    def test_signed_in_user_cannot_register_with_other_email(self):
        # Arrange
        self.client.force_login(self.user)
        form_data = {
            'first_name': 'Member',
            'last_name': 'User',
            'email': 'someone-else@example.invalid',
            'phone': '+16135550100',
        }

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), form_data)

        # Assert
        self.assertEqual(response.status_code, 302)
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.email, 'member@example.com')
        self.assertEqual(registration.user, self.user)
        self.assertFalse(User.objects.filter(email='someone-else@example.invalid').exists())

    def test_signed_in_registration_marks_own_email_verified(self):
        # Arrange
        self.client.force_login(self.user)
        form_data = {
            'first_name': 'Member',
            'last_name': 'User',
            'email': 'member@example.com',
            'phone': '+16135550100',
        }

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), form_data)

        # Assert
        self.assertEqual(response.status_code, 302)
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.state, Registration.STATE_CONFIRMED)
        self.user.profile.refresh_from_db()
        self.assertTrue(self.user.profile.email_verified)

    def test_email_field_editable_when_signed_in_user_has_no_email(self):
        # Arrange
        user = User.objects.create_user(username='no-email-user', email='')
        self.client.force_login(user)

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['form'].fields['email'].disabled)

    def test_signed_in_user_without_email_registers_with_verification(self):
        # Arrange
        user = User.objects.create_user(username='no-email-user', email='')
        self.client.force_login(user)
        form_data = {
            'first_name': 'Member',
            'last_name': 'User',
            'email': 'entered@example.com',
            'phone': '+16135550100',
        }

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), form_data)

        # Assert
        self.assertEqual(response.status_code, 302)
        registration = Registration.objects.get(event=self.event)
        self.assertEqual(registration.email, 'entered@example.com')
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)
        registered_user = User.objects.get(email='entered@example.com')
        self.assertFalse(registered_user.profile.email_verified)


class RegistrationSubmittedRedirectTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            name="Test Event",
            program=self.program,
            starts_at=now + timezone.timedelta(days=3),
            registration_closes_at=now + timezone.timedelta(days=2),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False,
        )
        self.user = User.objects.create_user(
            username='rider@example.com',
            email='rider@example.com',
            first_name='Rider',
            last_name='User',
        )
        self.user.profile.email_verified = True
        self.user.profile.save()

    def test_signed_in_registration_redirects_to_event_scoped_submitted_page(self):
        # Arrange
        self.client.force_login(self.user)
        form_data = {
            'first_name': 'Rider',
            'last_name': 'User',
            'email': 'rider@example.com',
            'phone': '+16135550100',
        }

        # Act
        response = self.client.post(reverse('registration_create', args=[self.event.id]), form_data)

        # Assert
        self.assertRedirects(response, reverse('registration_submitted', args=[self.event.id]))

    def test_submitted_page_links_back_to_the_event(self):
        # Arrange
        self.client.force_login(self.user)

        # Act
        response = self.client.get(reverse('registration_submitted', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['event'], self.event)
        self.assertContains(response, reverse('event_detail', args=[self.event.id]))

    def test_submitted_page_names_the_event(self):
        # Arrange
        self.client.force_login(self.user)

        # Act
        response = self.client.get(reverse('registration_submitted', args=[self.event.id]))

        # Assert
        self.assertContains(response, self.event.name)

    def test_submitted_page_with_unknown_event_returns_not_found(self):
        # Act
        response = self.client.get(reverse('registration_submitted', args=[999999]))

        # Assert
        self.assertEqual(response.status_code, 404)


class SignedInRegistrationRoundTripTests(TestCase):
    def setUp(self):
        # Arrange
        now = timezone.now()
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            name="Round Trip Event",
            program=self.program,
            starts_at=now + timedelta(days=7),
            registration_closes_at=now + timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=True,
            requires_membership=False
        )
        self.user = User.objects.create_user(
            username='rider',
            email='rider@example.com',
            password='password123',
            first_name='Rider',
            last_name='One'
        )
        self.user.profile.phone = '+16135550100'
        self.user.profile.save()
        self.event_url = reverse('event_detail', kwargs={'event_id': self.event.id})

    def _register(self):
        return self.client.post(reverse('registration_create', args=[self.event.id]), {
            'first_name': 'Rider',
            'last_name': 'One',
            'email': 'rider@example.com',
            'phone': '+16135550100',
        })

    def test_register_then_withdraw_returns_user_to_a_registerable_event_page(self):
        # Arrange
        self.client.force_login(self.user)

        # Act - register
        response = self._register()

        # Assert - lands on the submitted page for this event
        self.assertRedirects(
            response, reverse('registration_submitted', args=[self.event.id])
        )

        # Act - follow through to the event page
        response = self.client.get(self.event_url)

        # Assert - registered notice with both actions
        self.assertContains(response, "You're registered for this event")
        self.assertContains(response, 'Edit registration')
        self.assertContains(response, 'Withdraw')
        self.assertNotContains(response, 'class="btn btn-primary">Register</a>')

        # Act - returning to the form redirects back to the event
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertRedirects(response, self.event_url)

        # Act - withdraw from the event page
        registration = Registration.objects.get(event=self.event, user=self.user)
        mail.outbox = []
        response = self.client.post(
            reverse('registration_withdraw', kwargs={'registration_id': registration.id}),
            {'next': self.event_url}
        )

        # Assert - back on the event page, notice gone, able to register again
        self.assertRedirects(response, self.event_url)
        self.assertEqual(
            Registration.objects.get(id=registration.id).state, Registration.STATE_WITHDRAWN
        )
        self.assertEqual(len(mail.outbox), 1)

        response = self.client.get(self.event_url)
        self.assertNotContains(response, "You're registered for this event")
        self.assertContains(response, 'Register')

        # Act - re-registering after withdrawing works
        response = self._register()

        # Assert
        self.assertRedirects(
            response, reverse('registration_submitted', args=[self.event.id])
        )
        self.assertEqual(
            Registration.objects.filter(
                event=self.event, user=self.user, state=Registration.STATE_CONFIRMED
            ).count(),
            1,
        )


class StaleUnverifiedRegistrationTests(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            name="Pending Verification Event",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=3),
            registration_closes_at=timezone.now() + timezone.timedelta(days=2),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False,
        )
        self.user = User.objects.create_user(
            username='rider@example.com',
            email='rider@example.com',
            first_name='Stale',
            last_name='Rider',
        )
        self.user.profile.email_verified = True
        self.user.profile.save()
        self.form_data = {
            'first_name': 'Stale',
            'last_name': 'Rider',
            'email': 'rider@example.com',
            'phone': '+16135550100',
        }

    def _register_anonymously(self) -> Registration:
        self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)
        mail.outbox = []
        return Registration.objects.get(event=self.event)

    def test_anonymous_registration_is_held_unverified(self):
        # Act
        registration = self._register_anonymously()

        # Assert
        self.assertEqual(registration.state, Registration.STATE_UNVERIFIED)

    def test_event_page_offers_register_button_while_unverified(self):
        # Arrange
        self._register_anonymously()
        self.client.force_login(self.user)

        # Act
        response = self.client.get(reverse('event_detail', args=[self.event.id]))

        # Assert
        self.assertFalse(response.context['user_is_registered'])

    def test_signed_in_user_reaches_form_instead_of_silent_redirect(self):
        # Arrange
        self._register_anonymously()
        self.client.force_login(self.user)

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/events/registration.html')

    def test_signed_in_resubmission_confirms_stale_unverified_registration(self):
        # Arrange
        registration = self._register_anonymously()
        self.client.force_login(self.user)

        # Act
        response = self.client.post(
            reverse('registration_create', args=[self.event.id]), self.form_data
        )

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertIn('submitted', response.url)
        self.assertEqual(
            Registration.objects.get(pk=registration.pk).state,
            Registration.STATE_CONFIRMED,
        )

    def test_signed_in_resubmission_does_not_create_duplicate_registration(self):
        # Arrange
        registration = self._register_anonymously()

        self.client.force_login(self.user)

        # Act
        self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)

        # Assert
        self.assertEqual(Registration.objects.filter(event=self.event).count(), 1)
        self.assertEqual(Registration.objects.get(event=self.event).pk, registration.pk)

    def test_signed_in_resubmission_preserves_original_submitted_at(self):
        # Arrange
        registration = self._register_anonymously()
        original_submitted_at = registration.submitted_at
        self.client.force_login(self.user)

        # Act
        self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)

        # Assert
        adopted = Registration.objects.get(pk=registration.pk)
        self.assertEqual(adopted.submitted_at, original_submitted_at)
        self.assertIsNotNone(adopted.confirmed_at)

    def test_signed_in_resubmission_records_registration_as_authenticated(self):
        # Arrange
        registration = self._register_anonymously()
        self.assertFalse(registration.authenticated)
        self.client.force_login(self.user)

        # Act
        self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)

        # Assert
        self.assertTrue(Registration.objects.get(pk=registration.pk).authenticated)

    def test_signed_in_resubmission_sends_confirmation_not_verification_email(self):
        # Arrange
        self._register_anonymously()
        self.client.force_login(self.user)

        # Act
        self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)

        # Assert
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Confirmed', mail.outbox[0].subject)
        self.assertNotIn('Verify', mail.outbox[0].subject)

    def test_signed_in_resubmission_marks_profile_email_verified(self):
        # Arrange
        self.user.profile.email_verified = False
        self.user.profile.save()
        self._register_anonymously()
        self.client.force_login(self.user)

        # Act
        self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)

        # Assert
        self.user.profile.refresh_from_db()
        self.assertTrue(self.user.profile.email_verified)

    def test_anonymous_resubmission_resends_verification_email(self):
        # Arrange
        self._register_anonymously()

        # Act
        self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)

        # Assert
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Verify', mail.outbox[0].subject)

    def test_anonymous_resubmission_replaces_the_answers_that_any_link_confirms(self):
        # Arrange
        event = self.event
        route = Route.objects.create(name='River Loop')
        speed_range = SpeedRange.objects.create(lower_limit=25)
        rides = [Ride.objects.create(event=event, name=name, route=route) for name in ('Long', 'Short')]
        for ride in rides:
            ride.speed_ranges.add(speed_range)
        url = reverse('registration_create', args=[event.id])
        answers = {**self.form_data, 'speed_range_preference': speed_range.id}
        self.client.post(url, {**answers, 'ride': rides[0].id})
        first_link = re.search(r'token=(\S+)', mail.outbox[0].body).group(1)

        # Act
        response = self.client.post(url, {**answers, 'ride': rides[1].id, 'phone': '+16135550199'})
        held = Registration.objects.get(event=event)
        self.client.get(reverse('registration_verify'), {'token': first_link})

        # Assert
        self.assertRedirects(response, reverse('registration_verification_sent'))
        self.assertEqual(held.state, Registration.STATE_UNVERIFIED)
        registration = Registration.objects.get(event=event)
        self.assertEqual(
            (registration.pk, registration.state, registration.ride, registration.phone),
            (held.pk, Registration.STATE_CONFIRMED, rides[1], '+16135550199'))
        self.assertEqual(registration.snapshots.get().changed_fields, ['phone', 'ride'])

    def test_anonymous_sign_up_by_a_registered_rider_changes_nothing_and_tells_them(self):
        # Arrange
        registration = self._register_anonymously()
        registration.confirm()
        registration.save()

        # Act
        response = self.client.post(
            reverse('registration_create', args=[self.event.id]), {**self.form_data, 'phone': '+16135550199'},
            follow=True)

        # Assert
        self.assertContains(response, 'If you were already registered, the email says so')
        self.assertEqual(Registration.objects.get(event=self.event).phone, '+16135550100')
        self.assertEqual(
            [(message.to, message.subject) for message in mail.outbox],
            [(['rider@example.com'], '[OBC] You are already registered for Pending Verification Event')])


class VerificationEmailRoundTripTests(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name="Test Program")
        self.event = Event.objects.create(
            name="Round Trip Ride",
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=5),
            registration_closes_at=timezone.now() + timezone.timedelta(days=4),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False,
        )
        self.form_data = {
            'first_name': 'Round',
            'last_name': 'Trip',
            'email': 'roundtrip@example.com',
            'phone': '+16135550100',
        }
        mail.outbox = []

    def _verification_target(self) -> str:
        body = mail.outbox[0].body
        match = re.search(r'https?://\S+/registrations/verify\?token=\S+', body)
        self.assertIsNotNone(match, f"no verification URL found in email body: {body}")
        parsed = urlparse(match.group(0))
        return f"{parsed.path}?{parsed.query}"

    def test_registering_and_verifying_logs_no_email_address(self):
        # Act
        with self.assertLogs('backoffice', level='INFO') as logs:
            self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)
            self.client.get(self._verification_target())

        # Assert
        self.assertNotIn('@', ''.join(logs.output))

    def test_verification_email_contains_a_followable_link(self):
        # Arrange
        self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)

        # Act
        response = self.client.get(self._verification_target())

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/registrations/verification_success.html')

    def test_following_verification_link_confirms_registration(self):
        # Arrange
        self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)
        registration = Registration.objects.get(event=self.event)

        # Act
        self.client.get(self._verification_target())

        # Assert
        self.assertEqual(
            Registration.objects.get(pk=registration.pk).state,
            Registration.STATE_CONFIRMED,
        )

    def test_following_verification_link_signs_the_user_in(self):
        # Arrange
        self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)

        # Act
        self.client.get(self._verification_target())

        # Assert
        response = self.client.get(reverse('event_detail', args=[self.event.id]))
        self.assertTrue(response.context['user'].is_authenticated)
        self.assertEqual(response.context['user'].email, 'roundtrip@example.com')

    def test_following_verification_link_twice_is_not_an_error(self):
        # Arrange
        self.client.post(reverse('registration_create', args=[self.event.id]), self.form_data)
        target = self._verification_target()
        self.client.get(target)

        # Act
        response = self.client.get(target)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/registrations/verification_failed.html')
