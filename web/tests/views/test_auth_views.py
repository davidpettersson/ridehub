from urllib.parse import urlencode

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, Client, override_settings
from django.urls import reverse

from web.utils import get_sesame_max_age_minutes, is_sesame_one_time


class LoginFormViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.url = reverse('login_form')

    def test_get_login_form(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/login/login_form.html')
        self.assertContains(response, 'Log in')
        self.assertContains(response, f'href="{self.url}"')

    def test_microsoft_sign_in_returns_to_the_requested_page(self):
        # Arrange
        requested = reverse('manage:event_list') + '?q=river&period=past'

        # Act
        response = self.client.get(requested, follow=True)

        # Assert
        url = f'{reverse("microsoft_login")}?{urlencode({"next": requested})}'
        self.assertContains(response, f'href="{url}"')

    def test_mistyped_address_keeps_the_requested_page(self):
        # Arrange
        requested = reverse('manage:event_list')

        # Act
        page = self.client.get(self.url, {'next': requested})
        response = self.client.post(self.url, {'email': 'mistyped', 'next': requested})

        # Assert
        self.assertContains(page, f'<input type="hidden" name="next" value="{requested}">', html=True)
        self.assertContains(response, f'href="{reverse("microsoft_login")}?{urlencode({"next": requested})}"')

    def test_microsoft_sign_in_ignores_other_sites(self):
        for target in ('https://example.com/manage', '//example.com', 'javascript:alert(1)', ''):
            with self.subTest(target=target):
                # Act
                response = self.client.get(self.url, {'next': target})

                # Assert
                self.assertContains(response, f'href="{reverse("microsoft_login")}"')


class LogoutViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='password123',
            first_name='Test'
        )
        self.logout_url = reverse('logout')
        self.profile_url = reverse('profile')
        self.login_form_url = reverse('login_form')

    def test_logout_redirects_to_event_list(self):
        self.client.login(username='testuser', password='password123')

        response = self.client.get(self.logout_url)

        self.assertRedirects(response, reverse('events'), fetch_redirect_response=False)

    def test_logout_clears_authentication(self):
        self.client.login(username='testuser', password='password123')

        self.client.get(self.logout_url)
        response = self.client.get(self.login_form_url)

        self.assertFalse(response.context['user'].is_authenticated)
        self.assertContains(response, 'Log in')
        self.assertContains(response, f'href="{self.login_form_url}"')
        self.assertNotContains(response, self.user.first_name)


class LoginEmailTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='password123'
        )
        self.login_form_url = reverse('login_form')
        self.base_url = 'http://example.com'

    def test_login_email_contains_validity_info(self):
        response = self.client.post(self.login_form_url, {'email': self.user.email})

        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]

        max_age_minutes = get_sesame_max_age_minutes()
        is_one_time = is_sesame_one_time()

        html_body = email.alternatives[0][0] if email.alternatives else None
        if html_body:
            if max_age_minutes:
                self.assertIn(f'{max_age_minutes} minute', html_body)
            if is_one_time:
                self.assertIn('only once', html_body)
            self.assertRegex(html_body, r'https?://[^/]+/profile')

        if max_age_minutes:
            self.assertIn(f'{max_age_minutes} minute', email.body)
        if is_one_time:
            self.assertIn('only once', email.body)
        self.assertRegex(email.body, r'https?://[^/]+/profile')

    def test_login_email_sent_page_shows_validity_info(self):
        response = self.client.post(self.login_form_url, {'email': self.user.email})

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/login/login_email_sent.html')

        max_age_minutes = get_sesame_max_age_minutes()
        if max_age_minutes:
            self.assertContains(response, f'{max_age_minutes} minute')

        if is_sesame_one_time():
            self.assertContains(response, 'can be used once')

        self.assertContains(response, 'Check your email')
        self.assertContains(response, "you'll be signed in right away")

    @override_settings(SESAME_MAX_AGE=None, SESAME_ONE_TIME=True)
    def test_login_email_sent_page_shows_one_time_note_without_max_age(self):
        # Act
        response = self.client.post(self.login_form_url, {'email': self.user.email})

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'can be used once')

    def test_expired_link_shows_friendly_error(self):
        login_url = reverse('login')
        invalid_token_url = login_url + '?sesame=invalid_token_here'

        response = self.client.get(invalid_token_url)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/login/login_expired.html')
        self.assertContains(response, 'This login link has expired')
        self.assertContains(response, 'Request new login link')
        self.assertContains(response, f'href="{self.login_form_url}"')
