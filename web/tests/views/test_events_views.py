from datetime import timedelta, datetime, date
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEvent
from backoffice.models import Event, Program, Registration, Ride, SpeedRange, Route
from backoffice.tests.access import allow_managing_registrations


class BaseEventViewTestCase(TestCase):
    """Base test case with common setup for event view tests."""

    def setUp(self):
        # Create users
        self.user = User.objects.create_user(
            username='regular_user',
            email='regular@example.com',
            password='password123',
            first_name='Regular'
        )

        self.staff_user = User.objects.create_user(
            username='staff_user',
            email='staff@example.com',
            password='password123',
            first_name='Staff',
            is_staff=True
        )
        allow_managing_registrations(self.staff_user)

        self.leader_user = User.objects.create_user(
            username='leader_user',
            email='leader@example.com',
            password='password123',
            first_name='Leader'
        )

        # Create program and event
        self.program = Program.objects.create(name='Test Program')

        now = timezone.now()
        self.event_starts_at = now + timedelta(days=7)
        self.registration_closes_at_time = self.event_starts_at - timedelta(days=1)

        self.event = Event.objects.create(
            program=self.program,
            name='Test Event',
            description='Test Description',
            location='Test Location',
            starts_at=self.event_starts_at,
            registration_closes_at=self.registration_closes_at_time,
            ride_leaders_wanted=True
        )

        # Create ride components
        self.route = Route.objects.create(
            name='Test Route'
        )

        self.ride = Ride.objects.create(
            name='Test Ride',
            event=self.event,
            route=self.route
        )

        self.speed_range = SpeedRange.objects.create(
            lower_limit=25,
            upper_limit=30
        )

        # Create registrations
        self.regular_registration = Registration.objects.create(
            first_name='Regular',
            last_name='User',
            name='Regular User',
            email='regular@example.com',
            event=self.event,
            ride=self.ride,
            speed_range_preference=self.speed_range,
            ride_leader_preference=Registration.RideLeaderPreference.NO,
            emergency_contact_name='Emergency Contact',
            emergency_contact_phone='123-456-7890',
            user=self.user,
            state=Registration.STATE_CONFIRMED
        )

        self.leader_registration = Registration.objects.create(
            first_name='Leader',
            last_name='User',
            name='Leader User',
            email='leader@example.com',
            event=self.event,
            ride=self.ride,
            speed_range_preference=self.speed_range,
            ride_leader_preference=Registration.RideLeaderPreference.YES,
            emergency_contact_name='Emergency Contact',
            emergency_contact_phone='123-456-7890',
            user=self.leader_user,
            state=Registration.STATE_CONFIRMED
        )

        self.client = Client()


class EventRegistrationsViewTests(BaseEventViewTestCase):
    """Tests for the event_registrations view."""

    def setUp(self):
        super().setUp()
        self.url = reverse('riders_list', kwargs={'event_id': self.event.id})

    def test_ride_leader_access(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/events/registrations.html')
        self.assertTrue(response.context['is_ride_leader'])
        self.assertTrue(response.context['can_access_rider_contacts'])
        self.assertTrue(response.context['can_reveal_contacts'])
        self.assertFalse(response.context['contacts_revealed'])
        self.assertNotContains(response, 'Emergency Contact')
        self.assertNotContains(response, '456-7890')
        self.assertNotContains(response, '+11234567890')
        self.assertNotContains(response, 'mailto:regular@example.com')
        self.assertContains(response, '(hidden)')
        self.assertContains(response, 'Reveal contact details')

    def test_staff_user_access(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/events/registrations.html')
        self.assertFalse(response.context['is_ride_leader'])
        self.assertTrue(response.context['can_access_rider_contacts'])
        self.assertTrue(response.context['can_reveal_contacts'])
        self.assertFalse(response.context['contacts_revealed'])
        self.assertNotContains(response, 'Emergency Contact')
        self.assertNotContains(response, '456-7890')
        self.assertNotContains(response, '+11234567890')
        self.assertNotContains(response, 'mailto:regular@example.com')
        self.assertContains(response, '(hidden)')
        self.assertContains(response, 'Reveal contact details')

    def test_regular_user_access(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/events/registrations.html')
        self.assertFalse(response.context['is_ride_leader'])
        self.assertFalse(response.context['can_access_rider_contacts'])
        # Check that specific private data is not exposed
        self.assertNotContains(response, 'Emergency Contact')  # The actual emergency contact name
        self.assertNotContains(response, '456-7890')  # The actual emergency contact phone
        self.assertNotContains(response, '+11234567890')
        self.assertNotContains(response, 'mailto:regular@example.com')  # Email links

    def test_anonymous_access(self):
        # Arrange - using a client without login
        client = Client()

        # Act
        response = client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/events/registrations.html')
        self.assertFalse(response.context['is_ride_leader'])
        self.assertFalse(response.context['can_access_rider_contacts'])
        # Check that specific private data is not exposed
        self.assertNotContains(response, 'Emergency Contact')  # The actual emergency contact name
        self.assertNotContains(response, '456-7890')  # The actual emergency contact phone
        self.assertNotContains(response, '+11234567890')
        self.assertNotContains(response, 'mailto:regular@example.com')  # Email links

    def _add_unverified_registration(self):
        unverified_user = User.objects.create_user(
            username='bob_user',
            email='bob@bobson.com',
            password='password123',
            first_name='Bob',
            last_name='Bobson'
        )
        return Registration.objects.create(
            first_name='Bob',
            last_name='Bobson',
            name='Bob Bobson',
            email='bob@bobson.com',
            event=self.event,
            ride=self.ride,
            speed_range_preference=self.speed_range,
            ride_leader_preference=Registration.RideLeaderPreference.NO,
            user=unverified_user,
            state=Registration.STATE_UNVERIFIED
        )

    def test_staff_sees_unverified_rider_with_badge(self):
        # Arrange
        unverified = self._add_unverified_registration()
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertIn(unverified, response.context['filtered_riders'])
        self.assertContains(response, 'Bob Bobson')
        self.assertContains(response, '>Unverified</span>')

    def test_ride_leader_does_not_see_unverified_rider(self):
        # Arrange
        self._add_unverified_registration()
        self.client.login(username='leader_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertNotIn('Bob Bobson', response.content.decode())
        self.assertNotContains(response, 'Unverified')

    def test_anonymous_does_not_see_unverified_rider(self):
        # Arrange
        self._add_unverified_registration()

        # Act
        response = Client().get(self.url)

        # Assert
        self.assertNotIn('Bob Bobson', response.content.decode())
        self.assertNotContains(response, 'Unverified')

    def test_unverified_rider_does_not_enable_ride_leader_emails(self):
        # Arrange
        unverified = self._add_unverified_registration()
        unverified.ride_leader_preference = Registration.RideLeaderPreference.YES
        unverified.save()
        self.leader_registration.ride_leader_preference = Registration.RideLeaderPreference.NO
        self.leader_registration.save()
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertFalse(response.context['has_ride_leaders'])

    def _add_confirmed_registration(self, user, days_offset):
        event = Event.objects.create(
            program=self.program,
            name=f'Extra Event {days_offset}',
            starts_at=self.event_starts_at + timedelta(days=days_offset),
            registration_closes_at=self.registration_closes_at_time + timedelta(days=days_offset),
        )
        return Registration.objects.create(
            first_name=user.first_name, last_name='User', name=user.get_full_name(),
            email=user.email, event=event, user=user,
            ride_leader_preference=Registration.RideLeaderPreference.NO,
            state=Registration.STATE_CONFIRMED,
        )

    def test_staff_sees_ride_leader_badge(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertContains(response, 'badge-ride-leader')

    def test_staff_sees_first_ride_badge(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertContains(response, 'badge-ride-count-1')
        self.assertContains(response, '1st ride')

    def test_ride_leader_sees_ride_count_badge(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertContains(response, 'badge-ride-count-1')

    def test_count_badge_reflects_prior_confirmed_registrations(self):
        # Arrange
        self._add_confirmed_registration(self.user, days_offset=30)
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertContains(response, 'badge-ride-count-2')
        self.assertContains(response, '2nd ride')

    def test_regular_user_does_not_see_ride_count_badge(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertNotContains(response, 'badge-ride-count-1')
        self.assertNotContains(response, '1st ride')

    def test_ride_leader_column_removed(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertNotContains(response, 'sort=ride_leader_preference')


class PastEventRegistrationsVisibilityTests(BaseEventViewTestCase):

    def setUp(self):
        super().setUp()
        self.url = reverse('riders_list', kwargs={'event_id': self.event.id})

    def _make_event_old(self):
        self.event.starts_at = timezone.now() - timedelta(hours=80)
        self.event.ends_at = timezone.now() - timedelta(hours=78)
        self.event.registration_closes_at = timezone.now() - timedelta(hours=81)
        self.event.save()

    def test_staff_can_see_registrations_for_old_event(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')
        self._make_event_old()

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['registrations_available'])
        self.assertContains(response, 'Regular')
        self.assertContains(response, 'Leader')

    def test_regular_user_cannot_see_registrations_for_old_event(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')
        self._make_event_old()

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['registrations_available'])
        self.assertNotContains(response, 'Leader User')

    def test_anonymous_user_cannot_see_registrations_for_old_event(self):
        # Arrange
        self._make_event_old()

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['registrations_available'])
        self.assertNotContains(response, 'Leader User')


class PastEventDetailVisibilityTests(BaseEventViewTestCase):

    def setUp(self):
        super().setUp()
        self.url = reverse('event_detail', kwargs={'event_id': self.event.id})
        self.ride.speed_ranges.add(self.speed_range)

    def _make_event_old(self):
        self.event.starts_at = timezone.now() - timedelta(hours=80)
        self.event.ends_at = timezone.now() - timedelta(hours=78)
        self.event.registration_closes_at = timezone.now() - timedelta(hours=81)
        self.event.save()

    def test_staff_sees_rides_for_old_event(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')
        self._make_event_old()

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['registrations_available'])
        self.assertTrue(len(response.context['rides']) > 0)

    def test_regular_user_does_not_see_rides_for_old_event(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')
        self._make_event_old()

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['registrations_available'])
        self.assertEqual(response.context['rides'], {})


class PastEventEmergencyContactsVisibilityTests(BaseEventViewTestCase):

    def setUp(self):
        super().setUp()
        self.url = reverse('event_emergency_contacts', kwargs={'event_id': self.event.id})

    def _make_event_old(self):
        self.event.starts_at = timezone.now() - timedelta(hours=80)
        self.event.ends_at = timezone.now() - timedelta(hours=78)
        self.event.registration_closes_at = timezone.now() - timedelta(hours=81)
        self.event.save()

    def test_staff_can_access_emergency_contacts_for_old_event(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')
        self._make_event_old()

        # Act
        response = self.client.get(self.url, HTTP_HX_REQUEST='true')

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['contacts_revealed'])

    def test_ride_leader_cannot_access_emergency_contacts_for_old_event(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')
        self._make_event_old()

        # Act
        response = self.client.get(self.url, HTTP_HX_REQUEST='true')

        # Assert
        self.assertEqual(response.status_code, 302)


class EventEmergencyContactsViewTests(BaseEventViewTestCase):

    def setUp(self):
        super().setUp()
        self.url = reverse('event_emergency_contacts', kwargs={'event_id': self.event.id})

    def test_ride_leader_htmx_reveals_contacts(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        response = self.client.get(self.url, HTTP_HX_REQUEST='true')

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/events/_registrations_list.html')
        self.assertTrue(response.context['contacts_revealed'])
        self.assertContains(response, 'Emergency Contact')
        self.assertContains(response, 'tel:+11234567890')
        self.assertContains(response, '(123) 456-7890')
        self.assertContains(response, 'mailto:regular@example.com')
        self.assertNotContains(response, 'Reveal contact details')

    def test_staff_htmx_reveals_contacts(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url, HTTP_HX_REQUEST='true')

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Emergency Contact')

    def test_regular_user_denied(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')

        # Act
        response = self.client.get(self.url, HTTP_HX_REQUEST='true')

        # Assert
        self.assertEqual(response.status_code, 403)

    def test_anonymous_user_redirected_to_login(self):
        # Arrange
        client = Client()

        # Act
        response = client.get(self.url, HTTP_HX_REQUEST='true')

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login', response.url)

    def test_non_htmx_request_redirects(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('riders_list', kwargs={'event_id': self.event.id}))

    def test_ride_leader_reveal_logs_audit_event(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        self.client.get(self.url, HTTP_HX_REQUEST='true')

        # Assert
        self.assertEqual(AuditEvent.objects.count(), 1)
        audit_event = AuditEvent.objects.get()
        self.assertEqual(audit_event.action, 'emergency_contacts_revealed')
        self.assertEqual(audit_event.target, self.event)

    def test_staff_reveal_logs_audit_event(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        self.client.get(self.url, HTTP_HX_REQUEST='true')

        # Assert
        self.assertEqual(AuditEvent.objects.count(), 1)
        audit_event = AuditEvent.objects.get()
        self.assertEqual(audit_event.action, 'emergency_contacts_revealed')
        self.assertEqual(audit_event.target, self.event)

    def test_regular_user_denied_logs_no_audit_event(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')

        # Act
        self.client.get(self.url, HTTP_HX_REQUEST='true')

        # Assert
        self.assertEqual(AuditEvent.objects.count(), 0)

    def test_response_is_not_cacheable(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        response = self.client.get(self.url, HTTP_HX_REQUEST='true')

        # Assert
        self.assertIn('no-store', response['Cache-Control'])

    def test_ride_leader_reveal_records_only_filtered_riders(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        self.client.get(f'{self.url}?ride_leader_preference=n', HTTP_HX_REQUEST='true')

        # Assert
        details = AuditEvent.objects.get().details
        self.assertEqual(details['roles'], ['ride_leader'])
        self.assertEqual(details['fields'], ['email', 'phone', 'emergency_contact_name', 'emergency_contact_phone'])
        self.assertEqual(details['registration_ids'], [self.regular_registration.id])


class EventRegistrationsPrintViewTests(BaseEventViewTestCase):

    def setUp(self):
        super().setUp()
        self.url = reverse('event_registrations_print', kwargs={'event_id': self.event.id})

    def test_ride_leader_sees_printable_contacts(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/events/registrations_print.html')
        self.assertTrue(response.context['contacts_revealed'])
        self.assertContains(response, 'Emergency Contact')
        self.assertContains(response, 'tel:+11234567890')
        self.assertContains(response, '(123) 456-7890')
        self.assertContains(response, 'mailto:regular@example.com')

    def test_staff_sees_printable_contacts(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/events/registrations_print.html')
        self.assertContains(response, 'Emergency Contact')

    def test_regular_user_denied(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 403)

    def test_anonymous_user_redirected_to_login(self):
        # Arrange
        client = Client()

        # Act
        response = client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login', response.url)

    def test_ride_leader_view_logs_audit_event(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        self.client.get(self.url)

        # Assert
        self.assertEqual(AuditEvent.objects.count(), 1)
        audit_event = AuditEvent.objects.get()
        self.assertEqual(audit_event.action, 'printable_emergency_contacts_viewed')
        self.assertEqual(audit_event.target, self.event)

    def test_staff_view_logs_audit_event(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        self.client.get(self.url)

        # Assert
        self.assertEqual(AuditEvent.objects.count(), 1)
        audit_event = AuditEvent.objects.get()
        self.assertEqual(audit_event.action, 'printable_emergency_contacts_viewed')
        self.assertEqual(audit_event.target, self.event)

    def test_regular_user_denied_logs_no_audit_event(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')

        # Act
        self.client.get(self.url)

        # Assert
        self.assertEqual(AuditEvent.objects.count(), 0)

    def test_response_is_not_cacheable(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertIn('no-store', response['Cache-Control'])

    def _make_event_old(self):
        self.event.starts_at = timezone.now() - timedelta(hours=80)
        self.event.ends_at = timezone.now() - timedelta(hours=78)
        self.event.registration_closes_at = timezone.now() - timedelta(hours=81)
        self.event.save()

    def test_staff_can_access_printable_contacts_for_old_event(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')
        self._make_event_old()

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['contacts_revealed'])

    def test_ride_leader_cannot_access_printable_contacts_for_old_event(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')
        self._make_event_old()

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('riders_list', kwargs={'event_id': self.event.id}))

    def test_registrations_page_shows_print_button_for_ride_leader(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        response = self.client.get(reverse('riders_list', kwargs={'event_id': self.event.id}))

        # Assert
        self.assertContains(response, 'Print contact details')
        self.assertContains(response, self.url)

    def test_registrations_page_hides_print_button_for_regular_user(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')

        # Act
        response = self.client.get(reverse('riders_list', kwargs={'event_id': self.event.id}))

        # Assert
        self.assertNotContains(response, 'Print contact details')

    def test_ride_leader_view_records_which_data_was_shown(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        self.client.get(self.url)

        # Assert
        details = AuditEvent.objects.get().details
        self.assertEqual(details['roles'], ['ride_leader'])
        self.assertEqual(details['fields'], ['email', 'phone', 'emergency_contact_name', 'emergency_contact_phone'])
        self.assertEqual(details['registration_ids'], sorted([self.regular_registration.id, self.leader_registration.id]))


class EventEmailsViewTests(BaseEventViewTestCase):

    def setUp(self):
        super().setUp()
        self.url = reverse('event_emails', kwargs={'event_id': self.event.id})

    def test_staff_fetch_returns_emails_and_logs_audit_event(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        emails = response.content.decode()
        self.assertIn('regular@example.com', emails)
        self.assertIn('leader@example.com', emails)
        audit_event = AuditEvent.objects.get()
        self.assertEqual(audit_event.action, 'all_emails_copied')
        self.assertEqual(audit_event.target, self.event)

    def test_leaders_type_returns_only_ride_leader_emails(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url, {'type': 'leaders'})

        # Assert
        emails = response.content.decode()
        self.assertIn('leader@example.com', emails)
        self.assertNotIn('regular@example.com', emails)
        self.assertEqual(AuditEvent.objects.get().action, 'ride_leader_emails_copied')

    def test_ride_leader_fetch_logs_audit_event(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AuditEvent.objects.get().action, 'all_emails_copied')

    def test_regular_user_denied(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 403)
        self.assertNotIn('leader@example.com', response.content.decode())
        self.assertEqual(AuditEvent.objects.count(), 0)

    def test_anonymous_user_redirected_to_login(self):
        # Arrange
        client = Client()

        # Act
        response = client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login', response.url)

    def test_copied_emails_record_whose_addresses_were_shared(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')

        # Act
        self.client.get(self.url, {'type': 'leaders'})

        # Assert
        self.assertEqual(AuditEvent.objects.get().details, {
            'roles': ['ride_leader'],
            'fields': ['email'],
            'registration_ids': [self.leader_registration.id],
        })

    def test_no_emails_are_returned_when_recording_fails(self):
        # Arrange
        self.client.login(username='leader_user', password='password123')
        self.client.raise_request_exception = False

        # Act
        with patch('audit.services.AuditEvent.objects.create', side_effect=RuntimeError):
            response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 500)
        self.assertNotIn('regular@example.com', response.content.decode())

    def test_roster_page_contains_no_email_addresses_for_staff(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(reverse('riders_list', kwargs={'event_id': self.event.id}))

        # Assert
        self.assertNotContains(response, 'regular@example.com')
        self.assertNotContains(response, 'leader@example.com')


class EventRegistrationsFilterTests(BaseEventViewTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('riders_list', kwargs={'event_id': self.event.id})

        self.ride.speed_ranges.add(self.speed_range)

        self.ride_b = Ride.objects.create(
            name='Ride B', event=self.event, route=self.route, ordering=2
        )
        self.speed_range_b = SpeedRange.objects.create(lower_limit=35, upper_limit=40)
        self.ride_b.speed_ranges.add(self.speed_range_b)

        self.rider_b = User.objects.create_user(
            username='rider_b', email='riderb@example.com', password='password123',
            first_name='Rider', last_name='B',
        )
        self.reg_ride_b = Registration.objects.create(
            first_name='Rider', last_name='B', name='Rider B',
            email='riderb@example.com', event=self.event,
            ride=self.ride_b, speed_range_preference=self.speed_range_b,
            ride_leader_preference=Registration.RideLeaderPreference.NO,
            emergency_contact_name='EC B', emergency_contact_phone='555-0001',
            user=self.rider_b, state=Registration.STATE_CONFIRMED,
        )

    def test_filter_by_ride(self):
        # Act
        response = self.client.get(self.url, {'ride': self.ride.id})

        # Assert
        self.assertEqual(response.status_code, 200)
        filtered = list(response.context['filtered_riders'])
        filtered_ids = [r.id for r in filtered]
        self.assertIn(self.regular_registration.id, filtered_ids)
        self.assertIn(self.leader_registration.id, filtered_ids)
        self.assertNotIn(self.reg_ride_b.id, filtered_ids)

    def test_filter_by_speed_range(self):
        # Act
        response = self.client.get(self.url, {'speed_range_preference': self.speed_range.id})

        # Assert
        self.assertEqual(response.status_code, 200)
        filtered = list(response.context['filtered_riders'])
        filtered_ids = [r.id for r in filtered]
        self.assertIn(self.regular_registration.id, filtered_ids)
        self.assertNotIn(self.reg_ride_b.id, filtered_ids)

    def test_filter_by_ride_leader(self):
        # Act
        response = self.client.get(self.url, {'ride_leader_preference': 'y'})

        # Assert
        self.assertEqual(response.status_code, 200)
        filtered = list(response.context['filtered_riders'])
        filtered_ids = [r.id for r in filtered]
        self.assertIn(self.leader_registration.id, filtered_ids)
        self.assertNotIn(self.regular_registration.id, filtered_ids)
        self.assertNotIn(self.reg_ride_b.id, filtered_ids)

    def test_combined_filters(self):
        # Act
        response = self.client.get(self.url, {
            'ride': self.ride.id, 'ride_leader_preference': 'y',
        })

        # Assert
        self.assertEqual(response.status_code, 200)
        filtered = list(response.context['filtered_riders'])
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0].id, self.leader_registration.id)

    def test_no_filters_shows_all(self):
        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        filtered = list(response.context['filtered_riders'])
        self.assertEqual(len(filtered), 3)

    def test_filter_preserves_contact_hidden_for_staff(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url, {'ride_leader_preference': 'y'})

        # Assert
        self.assertTrue(response.context['can_access_rider_contacts'])
        self.assertFalse(response.context['contacts_revealed'])
        self.assertNotContains(response, 'mailto:leader@example.com')
        self.assertContains(response, '(hidden)')

    def test_filter_preserves_contact_hidden_for_anonymous(self):
        # Act
        response = self.client.get(self.url, {'ride_leader_preference': 'y'})

        # Assert
        self.assertFalse(response.context['can_access_rider_contacts'])
        self.assertNotContains(response, 'mailto:leader@example.com')

    def test_filter_card_visible_on_page(self):
        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertContains(response, 'name="ride"')
        self.assertContains(response, 'name="ride_leader_preference"')
        self.assertContains(response, 'name="speed_range_preference"')


class EventRegistrationsSortTests(BaseEventViewTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('riders_list', kwargs={'event_id': self.event.id})

    def test_sort_by_name_ascending(self):
        # Act
        response = self.client.get(self.url, {'sort': 'name'})

        # Assert
        self.assertEqual(response.status_code, 200)
        table = response.context['table']
        rows = list(table.rows)
        names = [row.get_cell('name') for row in rows]
        self.assertEqual(len(names), 2)
        leader_idx = next(i for i, n in enumerate(names) if 'Leader' in str(n))
        regular_idx = next(i for i, n in enumerate(names) if 'Regular' in str(n))
        self.assertLess(leader_idx, regular_idx)

    def test_sort_by_name_descending(self):
        # Act
        response = self.client.get(self.url, {'sort': '-name'})

        # Assert
        self.assertEqual(response.status_code, 200)
        table = response.context['table']
        rows = list(table.rows)
        names = [row.get_cell('name') for row in rows]
        leader_idx = next(i for i, n in enumerate(names) if 'Leader' in str(n))
        regular_idx = next(i for i, n in enumerate(names) if 'Regular' in str(n))
        self.assertGreater(leader_idx, regular_idx)


class EventRegistrationsColumnTests(BaseEventViewTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('riders_list', kwargs={'event_id': self.event.id})

    def test_anonymous_user_no_email_column(self):
        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertNotContains(response, 'mailto:regular@example.com')

    def test_staff_user_sees_hidden_email_column(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertNotContains(response, 'mailto:regular@example.com')
        self.assertContains(response, '(hidden)')

    def test_ride_leader_column_present_for_all_users(self):
        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertContains(response, 'Ride leader')


class EventRegistrationsProspectiveMemberColumnTests(BaseEventViewTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('riders_list', kwargs={'event_id': self.event.id})
        self.event.ask_prospective_member = True
        self.event.save(update_fields=['ask_prospective_member'])
        self.regular_registration.prospective_member = Registration.ProspectiveMember.YES
        self.regular_registration.save(update_fields=['prospective_member'])

    def _column_names(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return [col.name for col in response.context['table'].columns]

    def test_column_hidden_from_anonymous_user_even_when_event_asks(self):
        # Act
        column_names = self._column_names()

        # Assert
        self.assertNotIn('prospective_member', column_names)

    def test_column_visible_to_staff_when_event_asks(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        column_names = self._column_names()

        # Assert
        self.assertIn('prospective_member', column_names)

    def test_column_hidden_from_staff_when_event_does_not_ask(self):
        # Arrange
        self.event.ask_prospective_member = False
        self.event.save(update_fields=['ask_prospective_member'])
        self.client.login(username='staff_user', password='password123')

        # Act
        column_names = self._column_names()

        # Assert
        self.assertNotIn('prospective_member', column_names)

    def test_first_time_column_still_hidden_from_staff_when_only_prospective_asked(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        column_names = self._column_names()

        # Assert
        self.assertNotIn('first_time_attendee', column_names)


class EventDetailViewTests(BaseEventViewTestCase):
    """Tests for the event_detail view."""

    def setUp(self):
        super().setUp()
        self.url = reverse('event_detail', kwargs={'event_id': self.event.id})

        # Add multiple speed ranges to the ride
        self.speed_range_slow = SpeedRange.objects.create(
            lower_limit=20,
            upper_limit=25
        )
        self.speed_range_fast = SpeedRange.objects.create(
            lower_limit=30,
            upper_limit=35
        )

        # Add all speed ranges to the ride
        self.ride.speed_ranges.add(self.speed_range, self.speed_range_slow, self.speed_range_fast)

    def test_all_speed_ranges_displayed(self):
        # Arrange
        # We already have registrations for self.speed_range (25-30 km/h)
        # but no registrations for slow (20-25) or fast (30-35) ranges

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/events/detail.html')

        # Check that all speed ranges are displayed
        self.assertContains(response, '20-25 km/h')
        self.assertContains(response, '25-30 km/h')
        self.assertContains(response, '30-35 km/h')

        # Check rider counts
        self.assertContains(response, '20-25 km/h')
        self.assertContains(response, '(0 riders)')  # No riders in 20-25
        self.assertContains(response, '25-30 km/h')
        self.assertContains(response, '(1 rider + 1 leader)')  # 1 regular rider + 1 leader in 25-30
        self.assertContains(response, '30-35 km/h')
        self.assertContains(response, '(0 riders)')  # No riders in 30-35

    def test_ride_without_speed_ranges(self):
        # Arrange
        # Create a new ride without speed ranges
        ride_no_ranges = Ride.objects.create(
            name='Ride Without Speed Ranges',
            event=self.event,
            route=self.route
        )

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ride Without Speed Ranges')
        self.assertContains(response, 'No speed ranges configured for this ride')

    def test_rider_count_display_variations(self):
        # Arrange
        # Create additional users and registrations to test different scenarios
        user3 = User.objects.create_user(username='user3', password='password123')
        user4 = User.objects.create_user(username='user4', password='password123')
        user5 = User.objects.create_user(username='user5', password='password123')
        
        # Scenario 1: All riders are leaders in speed_range_fast
        Registration.objects.create(
            name='Leader 1',
            email='leader1@example.com',
            event=self.event,
            ride=self.ride,
            speed_range_preference=self.speed_range_fast,
            ride_leader_preference=Registration.RideLeaderPreference.YES,
            emergency_contact_name='Emergency',
            emergency_contact_phone='123-456-7890',
            user=user3,
            state=Registration.STATE_CONFIRMED
        )
        Registration.objects.create(
            name='Leader 2',
            email='leader2@example.com',
            event=self.event,
            ride=self.ride,
            speed_range_preference=self.speed_range_fast,
            ride_leader_preference=Registration.RideLeaderPreference.YES,
            emergency_contact_name='Emergency',
            emergency_contact_phone='123-456-7890',
            user=user4,
            state=Registration.STATE_CONFIRMED
        )
        
        # Scenario 2: Only regular riders in speed_range_slow
        Registration.objects.create(
            name='Regular 1',
            email='regular1@example.com',
            event=self.event,
            ride=self.ride,
            speed_range_preference=self.speed_range_slow,
            ride_leader_preference=Registration.RideLeaderPreference.NO,
            emergency_contact_name='Emergency',
            emergency_contact_phone='123-456-7890',
            user=user5,
            state=Registration.STATE_CONFIRMED
        )

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        
        # Check scenario 1: All leaders (30-35 km/h)
        self.assertContains(response, '30-35 km/h')
        self.assertContains(response, '(2 leaders)')
        
        # Check scenario 2: No leaders (20-25 km/h)
        self.assertContains(response, '20-25 km/h')
        self.assertContains(response, '(1 rider)')
        
        # Check existing scenario: Mixed (25-30 km/h)
        self.assertContains(response, '25-30 km/h')
        self.assertContains(response, '(1 rider + 1 leader)')

    def test_authenticated_user_sees_registration_status(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['user_is_registered'])
        self.assertContains(response, "You're registered for this event")
        self.assertContains(response, 'Withdraw')

    def test_unauthenticated_user_does_not_see_registration_status(self):
        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['user_is_registered'])
        self.assertNotContains(response, "You're registered for this event")

    def test_registered_user_does_not_see_registration_status_for_cancelled_event(self):
        # Arrange
        self.event.cancel()
        self.event.save()
        self.client.login(username='regular_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "You're registered for this event")
        self.assertContains(response, 'This event was cancelled on')

    def test_registered_user_keeps_actions_after_registration_closes(self):
        # Arrange
        self.event.registration_closes_at = timezone.now() - timedelta(hours=1)
        self.event.save()
        self.client.login(username='regular_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "You're registered for this event")
        self.assertContains(response, 'Withdraw')
        self.assertNotContains(response, 'Registration for this event is closed')

    def test_unregistered_user_sees_registration_closed_message(self):
        # Arrange
        self.event.registration_closes_at = timezone.now() - timedelta(hours=1)
        self.event.save()

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Registration for this event is closed')

    def test_registered_user_is_redirected_from_registration_form_to_event(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')

        # Act
        response = self.client.get(reverse('registration_create', args=[self.event.id]))

        # Assert
        self.assertRedirects(response, reverse('event_detail', args=[self.event.id]))

    def test_event_detail_with_external_registration_url_and_no_registration_closes_at(self):
        now = timezone.now()
        event = Event.objects.create(
            program=self.program,
            name='External Registration Event',
            starts_at=now + timedelta(days=7),
            registration_closes_at=None,
            external_registration_url='https://example.com/register'
        )
        url = reverse('event_detail', kwargs={'event_id': event.id})

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/events/detail.html')


class EventDetailStaffActionsTests(BaseEventViewTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('event_detail', kwargs={'event_id': self.event.id})
        self.manage_url = reverse('manage:event_detail', args=[self.event.id])
        self.duplicate_url = reverse('manage:event_duplicate', args=[self.event.id])
        self.cancel_url = reverse('manage:event_cancel', args=[self.event.id])

    def test_staff_buttons_open_the_management_pages(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        for text, url in (
                ('Manage event', self.manage_url), ('Duplicate event', self.duplicate_url),
                ('Cancel event', self.cancel_url)):
            with self.subTest(text=text):
                self.assertContains(response, text)
                self.assertContains(response, f'href="{url}"', count=1)
                self.assertEqual(self.client.get(url).status_code, 200)
        self.assertNotContains(response, '/admin/backoffice')

    def test_non_staff_sees_no_staff_action_buttons(self):
        # Arrange
        self.client.login(username='regular_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        for url in (self.manage_url, self.duplicate_url, self.cancel_url):
            self.assertNotContains(response, url)

    def test_cancelled_event_hides_cancel_but_keeps_duplicate(self):
        # Arrange
        self.event.cancel()
        self.event.save()
        self.client.login(username='staff_user', password='password123')

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertNotContains(response, self.cancel_url)
        self.assertContains(response, self.duplicate_url)

    def test_staff_buttons_load_whole_pages(self):
        # Arrange
        self.client.login(username='staff_user', password='password123')

        # Act
        content = self.client.get(self.url).content.decode()

        # Assert
        start = content.rindex('<div', 0, content.index(self.manage_url))
        self.assertIn('hx-boost="false"', content[start:content.index('>', start)])


class AdminLinkTests(BaseEventViewTestCase):
    def test_admin_link_is_in_the_account_menu_for_people_with_admin_rights(self):
        # Arrange
        permitted = User.objects.create_user(username='permitted', is_staff=True)
        permitted.user_permissions.add(Permission.objects.get(
            content_type=ContentType.objects.get_for_model(Event), codename='change_event'))
        superuser = User.objects.create_superuser(username='superuser')
        not_staff = User.objects.create_user(username='not_staff')
        not_staff.user_permissions.set(permitted.user_permissions.all())
        cases = [(permitted, 2), (superuser, 2), (self.staff_user, 0), (self.user, 0), (not_staff, 0)]

        for user, count in cases:
            with self.subTest(user=user.username):
                self.client.force_login(user)

                # Act
                response = self.client.get(reverse('upcoming'))

                # Assert
                self.assertContains(response, f'href="{reverse("admin:index")}"', count=count)
                self.assertContains(
                    response, f'href="{reverse("manage:index")}"', count=2 if user.is_staff else 0)


class ArchivedEventDetailViewTests(BaseEventViewTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('event_detail', kwargs={'event_id': self.event.id})
        self.event.cancel()
        self.event.save()
        self.event.archive()
        self.event.save()

    def test_archived_event_is_not_found(self):
        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertEqual(response.status_code, 404)
        self.assertTemplateUsed(response, '404.html')
        self.assertNotContains(response, self.event.name, status_code=404)

    def test_archived_event_hidden_from_event_list(self):
        # Act
        response = self.client.get(reverse('events'), follow=True)

        # Assert
        self.assertNotContains(response, self.event.name)


class EventViewTimezoneTests(TestCase):
    """Tests for timezone handling in event views."""

    def setUp(self):
        self.program = Program.objects.create(name='Test Program')
        self.client = Client()
        
    def test_calendar_view_timezone_handling(self):
        """Test that events are placed on correct calendar dates regardless of UTC vs local time."""
        # Create an event at 7 PM local time in the future
        # When converted to UTC, this becomes the next day (midnight UTC)
        # This tests that the calendar uses local dates, not UTC dates
        now = timezone.now()
        future_date = now + timedelta(days=30)

        local_datetime = datetime(future_date.year, future_date.month, future_date.day, 19, 0, tzinfo=ZoneInfo('America/Toronto'))

        event = Event.objects.create(
            program=self.program,
            name='Evening Event',
            description='Test event at 7 PM',
            starts_at=local_datetime,
            registration_closes_at=local_datetime - timedelta(days=1),
        )

        # Get calendar view for the event's month
        url = reverse('calendar_month', kwargs={'year': future_date.year, 'month': future_date.month})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        # The event should appear on the correct local date in the events_by_date context
        events_by_date = response.context['events_by_date']

        # Check that the event is on the correct date (local date, not UTC date)
        event_date = date(future_date.year, future_date.month, future_date.day)
        self.assertIn(event_date, events_by_date)
        self.assertEqual(len(events_by_date[event_date]), 1)
        self.assertEqual(events_by_date[event_date][0]["event"].name, 'Evening Event')

        # Ensure it's NOT on the next day (which would be the UTC date)
        next_day = future_date + timedelta(days=1)
        wrong_date = date(next_day.year, next_day.month, next_day.day)
        if wrong_date in events_by_date:
            # If the date exists, it should not contain our evening event
            event_names = [e["event"].name for e in events_by_date[wrong_date]]
            self.assertNotIn('Evening Event', event_names)
    
    def test_event_list_view_timezone_handling(self):
        """Test that events are grouped by correct dates in the event list view."""
        # Create two events: one in the evening of day 1, one in the morning of day 2
        # Use future dates to ensure they appear in the upcoming view
        now = timezone.now()
        future_date = now + timedelta(days=30)

        evening_datetime = datetime(future_date.year, future_date.month, future_date.day, 19, 0, tzinfo=ZoneInfo('America/Toronto'))
        next_day = future_date + timedelta(days=1)
        morning_datetime = datetime(next_day.year, next_day.month, next_day.day, 9, 0, tzinfo=ZoneInfo('America/Toronto'))

        evening_event = Event.objects.create(
            program=self.program,
            name='Evening Event',
            description='Test event at 7 PM',
            starts_at=evening_datetime,
            registration_closes_at=evening_datetime - timedelta(days=1),
        )

        morning_event = Event.objects.create(
            program=self.program,
            name='Morning Event',
            description='Test event at 9 AM',
            starts_at=morning_datetime,
            registration_closes_at=morning_datetime - timedelta(days=1),
        )

        url = reverse('upcoming')
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        # Check that events are grouped by correct local dates
        events_by_date = response.context['events_by_date']

        # Should have two groups for the two different days
        self.assertEqual(len(events_by_date), 2)

        # Verify each event is in the correct date group
        date_groups = dict(events_by_date)

        evening_date = date(future_date.year, future_date.month, future_date.day)
        evening_events = date_groups[evening_date]
        self.assertEqual(len(evening_events), 1)
        self.assertEqual(evening_events[0].name, 'Evening Event')

        morning_date = date(next_day.year, next_day.month, next_day.day)
        morning_events = date_groups[morning_date]
        self.assertEqual(len(morning_events), 1)
        self.assertEqual(morning_events[0].name, 'Morning Event')


class CalendarMonthPreservationTests(TestCase):
    """Tests for preserving selected month when navigating between calendar and event details."""

    def setUp(self):
        self.program = Program.objects.create(name='Test Program')
        self.client = Client()

        now = timezone.now()

        # Create event 30 days in the future
        first_event_date = now + timedelta(days=30)
        first_event_datetime = datetime(first_event_date.year, first_event_date.month, first_event_date.day, 10, 0, tzinfo=ZoneInfo('America/Toronto'))
        self.first_event = Event.objects.create(
            program=self.program,
            name='First Event',
            description='Event in first month',
            starts_at=first_event_datetime,
            registration_closes_at=first_event_datetime - timedelta(days=1),
        )

        # Create event 90 days in the future (different month)
        second_event_date = now + timedelta(days=90)
        second_event_datetime = datetime(second_event_date.year, second_event_date.month, second_event_date.day, 10, 0, tzinfo=ZoneInfo('America/Toronto'))
        self.second_event = Event.objects.create(
            program=self.program,
            name='Second Event',
            description='Event in second month',
            starts_at=second_event_datetime,
            registration_closes_at=second_event_datetime - timedelta(days=1),
        )

        # Store the dates for use in tests
        self.first_month = first_event_date.month
        self.first_year = first_event_date.year
        self.second_month = second_event_date.month
        self.second_year = second_event_date.year

    def test_calendar_view_stores_selected_month_in_session(self):
        # Arrange
        url = reverse('calendar_month', kwargs={'year': self.first_year, 'month': self.first_month})

        # Act
        response = self.client.get(url)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.session['calendar_selected_year'], self.first_year)
        self.assertEqual(self.client.session['calendar_selected_month'], self.first_month)

    def test_events_redirect_uses_stored_month(self):
        # Arrange
        session = self.client.session
        session['preferred_events_view'] = 'calendar'
        session['calendar_selected_year'] = self.first_year
        session['calendar_selected_month'] = self.first_month
        session.save()

        # Act
        response = self.client.get(reverse('events'))

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('calendar_month', kwargs={'year': self.first_year, 'month': self.first_month}))

    def test_events_redirect_falls_back_to_calendar_without_stored_month(self):
        # Arrange
        session = self.client.session
        session['preferred_events_view'] = 'calendar'
        session.save()

        # Act
        response = self.client.get(reverse('events'))

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('calendar'))

    def test_navigation_to_event_detail_and_back_preserves_month(self):
        # Arrange
        calendar_url = reverse('calendar_month', kwargs={'year': self.first_year, 'month': self.first_month})

        # Act - View first month calendar
        calendar_response = self.client.get(calendar_url)
        self.assertEqual(calendar_response.status_code, 200)

        # Act - View event detail
        event_detail_url = reverse('event_detail', kwargs={'event_id': self.first_event.id})
        detail_response = self.client.get(event_detail_url)
        self.assertEqual(detail_response.status_code, 200)

        # Act - Navigate back to events
        back_response = self.client.get(reverse('events'))

        # Assert - Should return to first month, not current month
        self.assertEqual(back_response.status_code, 302)
        self.assertEqual(back_response.url, reverse('calendar_month', kwargs={'year': self.first_year, 'month': self.first_month}))

    def test_switching_months_updates_session(self):
        # Arrange
        first_url = reverse('calendar_month', kwargs={'year': self.first_year, 'month': self.first_month})
        second_url = reverse('calendar_month', kwargs={'year': self.second_year, 'month': self.second_month})

        # Act - View first month
        self.client.get(first_url)
        self.assertEqual(self.client.session['calendar_selected_month'], self.first_month)
        self.assertEqual(self.client.session['calendar_selected_year'], self.first_year)

        # Act - Switch to second month
        self.client.get(second_url)

        # Assert - Session should be updated
        self.assertEqual(self.client.session['calendar_selected_month'], self.second_month)
        self.assertEqual(self.client.session['calendar_selected_year'], self.second_year)

    def test_events_redirect_prefers_upcoming_when_not_calendar(self):
        # Arrange
        session = self.client.session
        session['preferred_events_view'] = 'upcoming'
        session['calendar_selected_year'] = self.first_year
        session['calendar_selected_month'] = self.first_month
        session.save()

        # Act
        response = self.client.get(reverse('events'))

        # Assert - Should redirect to upcoming, not calendar
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('upcoming'))


class AnnouncedEventDashedBorderTests(TestCase):

    def setUp(self):
        self.program = Program.objects.create(name='Test Program', color='#3498db')
        self.client = Client()

        now = timezone.now()
        future_date = now + timedelta(days=7)

        self.announced_event = Event.objects.create(
            program=self.program,
            name='Announced Event',
            description='An announced event',
            starts_at=future_date,
            registration_closes_at=future_date - timedelta(days=1),
            state=Event.STATE_ANNOUNCED,
        )

        self.live_event = Event.objects.create(
            program=self.program,
            name='Live Event',
            description='A live event',
            starts_at=future_date + timedelta(hours=2),
            registration_closes_at=future_date - timedelta(days=1),
            state=Event.STATE_LIVE,
        )

    def test_upcoming_view_announced_event_has_dashed_border_class(self):
        # Act
        response = self.client.get(reverse('upcoming'))

        # Assert
        self.assertContains(response, 'event-card-announced')

    def test_upcoming_view_live_event_does_not_have_dashed_border_class(self):
        # Arrange
        self.announced_event.delete()

        # Act
        response = self.client.get(reverse('upcoming'))

        # Assert
        self.assertNotContains(response, 'event-card-announced')

    def test_calendar_view_announced_event_has_dashed_border_class(self):
        # Arrange
        event_date = self.announced_event.starts_at

        # Act
        response = self.client.get(reverse('calendar_month', kwargs={
            'year': event_date.year,
            'month': event_date.month,
        }))

        # Assert
        self.assertContains(response, 'calendar-event-announced')

    def test_calendar_view_live_event_does_not_have_dashed_border_class(self):
        # Arrange
        self.announced_event.delete()
        event_date = self.live_event.starts_at

        # Act
        response = self.client.get(reverse('calendar_month', kwargs={
            'year': event_date.year,
            'month': event_date.month,
        }))

        # Assert
        self.assertNotContains(response, 'calendar-event-announced')


class AllDayEventViewTests(TestCase):

    def setUp(self):
        self.program = Program.objects.create(name='Test Program')
        self.client = Client()

        self.now = timezone.now()

    def _multi_day_start_date(self, span_days):
        start = (self.now + timedelta(days=5)).date()
        if (start + timedelta(days=span_days - 1)).month != start.month:
            start = (start.replace(day=1) + timedelta(days=32)).replace(day=1)
        return start

    def _make_all_day_event(self, name, start_date, end_date, **kwargs):
        import datetime
        starts_at = timezone.make_aware(datetime.datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0))
        ends_at = timezone.make_aware(datetime.datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59))
        return Event.objects.create(
            program=self.program,
            name=name,
            starts_at=starts_at,
            ends_at=ends_at,
            all_day=True,
            registration_enabled=False,
            **kwargs,
        )

    def test_upcoming_renders_all_day_label(self):
        # Arrange
        from datetime import date
        import datetime
        future_date = (self.now + timedelta(days=7)).date()
        event = self._make_all_day_event('All Day Event', future_date, future_date)

        # Act
        response = self.client.get(reverse('upcoming'))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'All day')

    def test_calendar_expands_multi_day_all_day_event(self):
        # Arrange
        start_date = self._multi_day_start_date(span_days=3)
        end_date = start_date + timedelta(days=2)
        event = self._make_all_day_event('Multi Day Event', start_date, end_date)

        # Act
        response = self.client.get(reverse('calendar_month', kwargs={
            'year': start_date.year,
            'month': start_date.month,
        }))

        # Assert
        self.assertEqual(response.status_code, 200)
        events_by_date = response.context['events_by_date']
        days_with_event = [
            d for d, entries in events_by_date.items()
            if any(e['event'].id == event.id for e in entries)
        ]
        self.assertEqual(len(days_with_event), 3)

    def test_calendar_all_day_title_has_day_suffix(self):
        # Arrange
        start_date = self._multi_day_start_date(span_days=3)
        end_date = start_date + timedelta(days=2)
        event = self._make_all_day_event('Multi Day Event', start_date, end_date)

        # Act
        response = self.client.get(reverse('calendar_month', kwargs={
            'year': start_date.year,
            'month': start_date.month,
        }))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'day 2/3')

    def test_calendar_all_day_sorts_first_within_day(self):
        # Arrange
        from datetime import date
        import datetime
        future = self.now + timedelta(days=5)
        event_date = future.date()

        all_day_event = self._make_all_day_event('All Day Event', event_date, event_date)

        timed_starts = timezone.make_aware(datetime.datetime(event_date.year, event_date.month, event_date.day, 8, 0, 0))
        timed_event = Event.objects.create(
            program=self.program,
            name='Timed Event',
            starts_at=timed_starts,
            ends_at=timed_starts + timedelta(hours=2),
            registration_enabled=False,
        )

        # Act
        response = self.client.get(reverse('calendar_month', kwargs={
            'year': event_date.year,
            'month': event_date.month,
        }))

        # Assert
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        all_day_pos = content.find('All Day Event')
        timed_pos = content.find('Timed Event')
        self.assertGreater(all_day_pos, 0)
        self.assertGreater(timed_pos, 0)
        self.assertLess(all_day_pos, timed_pos)

    def test_detail_hides_registration_block_when_disabled(self):
        # Arrange
        from datetime import date
        import datetime
        future_date = (self.now + timedelta(days=7)).date()
        event = Event.objects.create(
            program=self.program,
            name='No Reg Event',
            starts_at=timezone.make_aware(datetime.datetime(future_date.year, future_date.month, future_date.day, 10, 0, 0)),
            ends_at=timezone.make_aware(datetime.datetime(future_date.year, future_date.month, future_date.day, 12, 0, 0)),
            registration_enabled=False,
            registration_closes_at=None,
        )

        # Act
        response = self.client.get(reverse('event_detail', kwargs={'event_id': event.id}))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Register')

    def test_detail_shows_all_day_label(self):
        # Arrange
        from datetime import date
        import datetime
        future_date = (self.now + timedelta(days=7)).date()
        event = self._make_all_day_event('All Day Label Event', future_date, future_date)

        # Act
        response = self.client.get(reverse('event_detail', kwargs={'event_id': event.id}))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'All day')


class UpcomingViewQueryCountTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.program = Program.objects.create(name='Query Count Program', emoji='🚴', color='#ff0000')
        self.speed_range = SpeedRange.objects.create(lower_limit=25, upper_limit=30)
        self.user = User.objects.create_user(
            username='query_count_user',
            email='query_count@example.com',
            password='password123'
        )

    def _create_event_with_activity(self, offset):
        event = Event.objects.create(
            program=self.program,
            name=f'Query Count Event {offset}',
            description='Description',
            location='Location',
            starts_at=timezone.now() + timedelta(days=offset + 1),
        )
        route = Route.objects.create(name=f'Route {offset}', distance=40 + offset)
        ride = Ride.objects.create(name='Ride', event=event, route=route)
        Registration.objects.create(
            first_name='Rider',
            last_name=f'{offset}',
            name=f'Rider {offset}',
            email=f'rider{offset}@example.com',
            event=event,
            ride=ride,
            speed_range_preference=self.speed_range,
            emergency_contact_name='Emergency Contact',
            emergency_contact_phone='123-456-7890',
            user=self.user,
            state=Registration.STATE_CONFIRMED
        )
        return event

    def _count_queries_for_upcoming(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as context:
            response = self.client.get(reverse('upcoming'))
        self.assertEqual(response.status_code, 200)
        return len(context.captured_queries)

    def test_query_count_does_not_grow_with_number_of_events(self):
        # Arrange
        for offset in range(3):
            self._create_event_with_activity(offset)
        self.client.get(reverse('upcoming'))
        queries_with_few_events = self._count_queries_for_upcoming()

        for offset in range(3, 10):
            self._create_event_with_activity(offset)

        # Act
        queries_with_many_events = self._count_queries_for_upcoming()

        # Assert
        self.assertEqual(queries_with_few_events, queries_with_many_events)

    def test_upcoming_shows_confirmed_registration_count(self):
        # Arrange
        event = self._create_event_with_activity(0)
        Registration.objects.create(
            first_name='Second',
            last_name='Rider',
            name='Second Rider',
            email='second@example.com',
            event=event,
            emergency_contact_name='Emergency Contact',
            emergency_contact_phone='123-456-7890',
            state=Registration.STATE_CONFIRMED
        )

        # Act
        response = self.client.get(reverse('upcoming'))

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '2 registered')
