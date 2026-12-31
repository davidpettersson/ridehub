from django.contrib.auth.models import User
from django.core import mail
from django.urls import reverse

from audit.models import AuditEvent
from backoffice.models import Event, Registration, UserProfile
from backoffice.tests.access import allow_managing_registrations
from web.tests.views.manage.base import BaseManageTestCase

DENIED = "You don't have permission to view or edit registrations."


class RegistrationPermissionTests(BaseManageTestCase):
    def setUp(self):
        super().setUp()
        self.event = self._create_event()
        self.ride = self._create_ride(self.event)
        self.registration = self._create_registration(
            self.event, ride=self.ride, speed_range_preference=self.speed_range, user=self.member,
            first_name='Hidden', last_name='Surname', name='Hidden Surname', email='private@example.com',
            phone='+16135550188', emergency_contact_name='Secret Contact', emergency_contact_phone='6135550199')
        self.member.profile.name_visibility = UserProfile.NameVisibility.ONLY_REQUIRED_USERS
        self.member.profile.save()
        self.outsider = User.objects.create_user(
            username='newcomer', email='newcomer@example.com', first_name='New', is_staff=True)
        self.client.force_login(self.outsider)

    def _management_urls(self):
        return {
            'manage': reverse('event_registrations_manage', args=[self.event.id]),
            'add': reverse('staff_registration_add', args=[self.event.id]),
            'edit': reverse('staff_registration_edit', args=[self.event.id, self.registration.id]),
            'withdraw': reverse('staff_registration_withdraw', args=[self.event.id, self.registration.id]),
        }

    def _assert_no_rider_details(self, response):
        for secret in ('Surname', 'private@example.com', '555-0188', '5550188', 'Secret Contact', '5550199'):
            self.assertNotIn(secret, response.content.decode())

    def test_staff_without_permission_get_an_explanation(self):
        for name, url in self._management_urls().items():
            for method in (self.client.get, self.client.post):
                with self.subTest(page=name, method=method.__name__):
                    # Act
                    response = method(url)

                    # Assert
                    self.assertContains(response, DENIED, status_code=403)
                    self.assertContains(response, 'Ride Administrators group', status_code=403)
                    self._assert_no_rider_details(response)
        self.assertEqual(Registration.objects.get().state, Registration.STATE_CONFIRMED)
        self.assertFalse(AuditEvent.objects.exists())
        self.assertEqual(mail.outbox, [])

    def test_members_are_refused_without_the_explanation(self):
        # Arrange
        self.client.force_login(self.member)

        for name, url in self._management_urls().items():
            with self.subTest(page=name):
                # Act & Assert
                self.assertNotContains(self.client.get(url), DENIED, status_code=403)

    def test_visitors_are_asked_to_sign_in(self):
        # Arrange
        self.client.logout()

        for name, url in self._management_urls().items():
            with self.subTest(page=name):
                # Act & Assert
                self.assertRedirects(
                    self.client.get(url), f"{reverse('login_form')}?next={url}", fetch_redirect_response=False)

    def test_contact_pages_are_refused(self):
        for name in ('event_emergency_contacts', 'event_registrations_print', 'event_emails'):
            with self.subTest(page=name):
                # Act
                response = self.client.get(reverse(name, args=[self.event.id]), headers={'HX-Request': 'true'})

                # Assert
                self.assertEqual(response.status_code, 403)
                self._assert_no_rider_details(response)
        self.assertEqual(self.client.get('/helpers/changes_email_addresses').status_code, 403)

    def test_public_pages_show_what_any_member_sees(self):
        # Arrange
        self._create_registration(self.event, 2, first_name='Unverified', name='Unverified', state='unverified')
        member = User.objects.create_user(username='other', email='other@example.com', first_name='New')

        for name in ('riders_list', 'event_detail'):
            with self.subTest(page=name):
                # Act
                url = reverse(name, args=[self.event.id])
                response = self.client.get(url)
                self.client.force_login(member)
                as_member = self.client.get(url)
                self.client.force_login(self.outsider)

                # Assert
                self._assert_no_rider_details(response)
                self.assertNotContains(response, 'Unverified')
                self.assertNotContains(response, self._management_urls()['manage'])
                self.assertNotContains(response, reverse('event_registrations_print', args=[self.event.id]))
                if name == 'riders_list':
                    self.assertEqual(
                        [str(row.get_cell('name')) for row in response.context['table'].rows],
                        [str(row.get_cell('name')) for row in as_member.context['table'].rows])

    def test_riders_of_old_events_stay_hidden(self):
        # Arrange
        self._move_to_the_past()

        # Act
        response = self.client.get(reverse('riders_list', args=[self.event.id]))

        # Assert
        self.assertContains(response, 'no longer available')
        self._assert_no_rider_details(response)

    def _move_to_the_past(self):
        past = self.now - (self.event.starts_at - self.now) * 10
        Event.objects.update(starts_at=past, ends_at=past, registration_closes_at=past)

    def test_event_page_shows_the_count_and_the_explanation(self):
        # Act
        response = self.client.get(reverse('manage:event_detail', args=[self.event.id]))

        # Assert
        self.assertContains(response, DENIED)
        self.assertEqual(response.context['registration_counts'].confirmed, 1)
        self.assertNotContains(response, self._management_urls()['manage'])
        self._assert_no_rider_details(response)

    def test_permission_opens_the_pages(self):
        # Arrange
        allow_managing_registrations(self.outsider)

        # Act & Assert
        event_page = self.client.get(reverse('manage:event_detail', args=[self.event.id]))
        self.assertNotContains(event_page, DENIED)
        self.assertContains(event_page, self._management_urls()['manage'])
        self.assertContains(self.client.get(self._management_urls()['manage']), 'private@example.com')
        riders = self.client.get(reverse('riders_list', args=[self.event.id]))
        self.assertContains(riders, 'Hidden Surname')
        self.assertContains(riders, self._management_urls()['manage'])
        self.assertContains(
            self.client.get(reverse('event_detail', args=[self.event.id])), self._management_urls()['manage'])
        self.assertContains(self.client.get('/helpers/changes_email_addresses'), 'newcomer@example.com')

    def test_ride_leaders_without_the_permission_keep_their_access(self):
        # Arrange
        self._create_registration(
            self.event, 2, user=self.outsider, ride_leader_preference=Registration.RideLeaderPreference.YES)

        # Act
        response = self.client.get(reverse('event_registrations_print', args=[self.event.id]))

        # Assert
        self.assertContains(response, 'Secret Contact')
        self.assertEqual(AuditEvent.objects.get().details['roles'], ['ride_leader'])
