from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse


class ExposedAccountPagesTests(TestCase):
    def test_unverified_account_pages_are_not_routed(self):
        # Arrange
        paths = [
            '/accounts/signup/',
            '/accounts/email/',
            '/accounts/password/reset/',
            '/accounts/password/set/',
            '/accounts/3rdparty/',
        ]

        # Act
        statuses = {path: self.client.post(path, {'email': 'x@example.com'}).status_code for path in paths}

        # Assert
        self.assertEqual(statuses, {path: 404 for path in paths})
        self.assertFalse(User.objects.exists())

    def test_microsoft_sign_in_redirects_to_microsoft(self):
        # Act
        response = self.client.get(reverse('microsoft_login'))

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith('https://login.microsoftonline.com/'))

    def test_incomplete_microsoft_profile_does_not_offer_signup(self):
        # Act
        response = self.client.get(reverse('socialaccount_signup'))

        # Assert
        self.assertTemplateUsed(response, 'socialaccount/authentication_error.html')


class MarkdownxAccessTests(TestCase):
    def setUp(self):
        self.paths = [reverse('markdownx_upload'), reverse('markdownx_markdownify')]

    def _statuses(self) -> list[int]:
        return [self.client.post(path, {'content': '**hi**'}).status_code for path in self.paths]

    def test_anonymous_visitors_are_turned_away(self):
        # Act
        statuses = self._statuses()

        # Assert
        self.assertEqual(statuses, [302, 302])

    def test_members_are_turned_away(self):
        # Arrange
        self.client.force_login(User.objects.create_user('member@example.com', 'member@example.com'))

        # Act
        statuses = self._statuses()

        # Assert
        self.assertEqual(statuses, [302, 302])

    def test_staff_can_preview_markdown(self):
        # Arrange
        self.client.force_login(User.objects.create_user('staff', 'staff@example.com', is_staff=True))

        # Act
        response = self.client.post(reverse('markdownx_markdownify'), {'content': '**hi**'})

        # Assert
        self.assertContains(response, '<strong>hi</strong>')
