import re
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import caches
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from backoffice.models import Event, Program, Registration
from backoffice.services import rate_limit_service

RATE_LIMITED_CACHES = {
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'},
    'rate_limits': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'rate_limit_tests'},
}


@override_settings(CACHES=RATE_LIMITED_CACHES)
class BaseRateLimitTestCase(TestCase):
    def setUp(self):
        caches['rate_limits'].clear()
        self.addCleanup(caches['rate_limits'].clear)
        clock = patch.object(rate_limit_service.time, 'time', return_value=1_800_000_000)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def _post_many(self, url, payloads, forwarded_for='203.0.113.1'):
        return [self.client.post(url, payload, HTTP_X_FORWARDED_FOR=forwarded_for) for payload in payloads]


class LoginLinkRateLimitTests(BaseRateLimitTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('login_form')
        self.user = User.objects.create(username='rider@example.com', email='rider@example.com')

    def test_sixth_request_for_same_email_is_refused(self):
        # Act
        responses = self._post_many(self.url, [{'email': 'rider@example.com'}] * 6)

        # Assert
        self.assertEqual([response.status_code for response in responses], [200] * 5 + [429])
        self.assertEqual(len(mail.outbox), 5)
        self.assertContains(responses[-1], '15 minutes', status_code=429)
        self.assertEqual(responses[-1]['Retry-After'], '900')

    def test_email_limit_ignores_case_and_network_address(self):
        # Arrange
        self._post_many(self.url, [{'email': 'rider@example.com'}] * 5)

        # Act
        response = self._post_many(self.url, [{'email': 'RIDER@example.com'}], forwarded_for='203.0.113.2')[0]

        # Assert
        self.assertEqual(response.status_code, 429)

    def test_unknown_email_is_limited_the_same_way(self):
        # Act
        responses = self._post_many(self.url, [{'email': 'nobody@example.com'}] * 6)

        # Assert
        self.assertEqual([response.status_code for response in responses], [200] * 5 + [429])

    def test_requests_are_allowed_again_in_the_next_window(self):
        # Arrange
        self._post_many(self.url, [{'email': 'rider@example.com'}] * 6)
        self.clock.return_value += 15 * 60

        # Act
        response = self._post_many(self.url, [{'email': 'rider@example.com'}])[0]

        # Assert
        self.assertEqual(response.status_code, 200)

    def test_address_is_limited_across_many_emails(self):
        # Act
        responses = self._post_many(self.url, [{'email': f'rider{number}@example.com'} for number in range(51)])

        # Assert
        self.assertEqual([response.status_code for response in responses], [200] * 50 + [429])

    def test_address_limit_cannot_be_avoided_with_a_forged_header(self):
        # Arrange
        for number in range(50):
            self._post_many(self.url, [{'email': f'rider{number}@example.com'}],
                            forwarded_for=f'198.51.100.{number}, 203.0.113.1')

        # Act
        response = self._post_many(self.url, [{'email': 'another@example.com'}],
                                   forwarded_for='198.51.100.99, 203.0.113.1')[0]

        # Assert
        self.assertEqual(response.status_code, 429)

    def test_invalid_submissions_do_not_count(self):
        # Arrange
        self._post_many(self.url, [{'email': 'not-an-email'}] * 55)

        # Act
        response = self._post_many(self.url, [{'email': 'rider@example.com'}])[0]

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)


class RegistrationRateLimitTests(BaseRateLimitTestCase):
    def setUp(self):
        super().setUp()
        self.program = Program.objects.create(name='Rides')
        self.events = [self._create_event(number) for number in range(11)]

    def _create_event(self, number) -> Event:
        return Event.objects.create(
            name=f'Ride {number}',
            program=self.program,
            starts_at=timezone.now() + timezone.timedelta(days=7),
            registration_closes_at=timezone.now() + timezone.timedelta(days=6),
            requires_emergency_contact=False,
            ride_leaders_wanted=False,
            requires_membership=False,
        )

    def _register(self, event, email='rider@example.com'):
        return self.client.post(reverse('registration_create', args=[event.id]), {
            'first_name': 'Robin', 'last_name': 'Rider', 'email': email, 'phone': '+16135550100',
        }, HTTP_X_FORWARDED_FOR='203.0.113.1')

    def test_eleventh_registration_for_same_email_is_refused(self):
        # Act
        responses = [self._register(event) for event in self.events]

        # Assert
        self.assertEqual([response.status_code for response in responses], [302] * 10 + [429])
        self.assertEqual(Registration.objects.count(), 10)
        self.assertEqual(len(mail.outbox), 10)

    def test_address_is_limited_and_creates_no_account(self):
        # Arrange
        for number in range(100):
            self._register(self.events[0], email=f'rider{number}@example.com')

        # Act
        response = self._register(self.events[0], email='late@example.com')

        # Assert
        self.assertEqual(response.status_code, 429)
        self.assertFalse(User.objects.filter(email='late@example.com').exists())

    def test_signed_in_users_are_not_limited(self):
        # Arrange
        user = User.objects.create(username='rider@example.com', email='rider@example.com')
        self.client.force_login(user)

        # Act
        responses = [self._register(event) for event in self.events]

        # Assert
        self.assertEqual([response.status_code for response in responses], [302] * 11)


class AdminLoginRateLimitTests(BaseRateLimitTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('admin:login')
        self.user = User.objects.create_superuser(username='root', email='root@example.com', password='correct')

    def test_correct_password_is_refused_after_too_many_tries(self):
        # Arrange
        self._post_many(self.url, [{'username': 'root', 'password': 'wrong'}] * 10)

        # Act
        response = self._post_many(self.url, [{'username': 'root', 'password': 'correct'}])[0]

        # Assert
        self.assertEqual(response.status_code, 429)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_correct_password_signs_in(self):
        # Act
        response = self._post_many(self.url, [{'username': 'root', 'password': 'correct', 'next': '/admin/'}])[0]

        # Assert
        self.assertRedirects(response, '/admin/')

    def _try_from_many_addresses(self, usernames):
        for number, username in enumerate(usernames):
            self._post_many(self.url, [{'username': username, 'password': 'wrong'}],
                            forwarded_for=f'198.51.100.{number}')

    def test_account_is_limited_across_network_addresses(self):
        # Arrange
        self._try_from_many_addresses(['root'] * 50)

        # Act
        response = self._post_many(self.url, [{'username': 'root', 'password': 'correct'}])[0]

        # Assert
        self.assertEqual(response.status_code, 429)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_different_spellings_count_against_the_same_account(self):
        # Arrange
        spellings = ['root', ' root ', '\uff52oot', 'root@example.com', 'ROOT@example.com']
        self._try_from_many_addresses(spellings * 10)

        # Act
        responses = self._post_many(self.url, [
            {'username': spelling, 'password': 'correct'} for spelling in spellings
        ])

        # Assert
        self.assertEqual({response.status_code for response in responses}, {429})

    def test_other_accounts_are_not_affected(self):
        # Arrange
        User.objects.create_superuser(username='second', email='second@example.com', password='correct')
        self._try_from_many_addresses(['root'] * 51)

        # Act
        response = self._post_many(self.url, [{'username': 'second', 'password': 'correct', 'next': '/admin/'}])[0]

        # Assert
        self.assertRedirects(response, '/admin/')

    def test_unknown_username_is_limited_the_same_way(self):
        # Arrange
        self._try_from_many_addresses(['nobody'] * 50)

        # Act
        response = self._post_many(self.url, [{'username': 'nobody', 'password': 'wrong'}])[0]

        # Assert
        self.assertEqual(response.status_code, 429)

    def test_invalid_username_shows_the_form_again(self):
        # Act
        responses = self._post_many(self.url, [
            {'username': 'ro\x00ot', 'password': 'wrong'}, {'username': '', 'password': 'wrong'}, {},
        ])

        # Assert
        self.assertEqual([response.status_code for response in responses], [200] * 3)

    def test_locked_out_admin_can_sign_in_with_a_login_link(self):
        # Arrange
        self._try_from_many_addresses(['root'] * 51)
        self._post_many(reverse('login_form'), [{'email': 'root@example.com'}])
        link = re.search(r'/login/auth/\S+', mail.outbox[0].body).group()

        # Act
        self.client.get(link)

        # Assert
        self.assertEqual(self.client.get('/admin/').status_code, 200)

    def test_viewing_the_page_does_not_count(self):
        # Act
        responses = [self.client.get(self.url) for _ in range(15)]

        # Assert
        self.assertEqual({response.status_code for response in responses}, {200})
