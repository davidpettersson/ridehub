from datetime import timedelta

from django.contrib.auth.models import AnonymousUser, User
from django.test import SimpleTestCase
from django.urls import reverse

from backoffice.models import Announcement, Program, Route, SpeedRange
from backoffice.services.management_access_service import ManagementAccessService
from web import manage_urls
from web.tests.views.manage.base import BaseManageTestCase


class ManagementAccessTests(BaseManageTestCase):
    def setUp(self):
        super().setUp()
        self.event = self._create_event()
        self.ride = self._create_ride(self.event)
        self.registration = self._create_registration(self.event, ride=self.ride)
        starts, ends = self.now, self.now + timedelta(days=1)
        self.records = {
            'routes': Route.objects.create(name='Hidden Route'),
            'programs': Program.objects.create(name='Hidden Program'),
            'speed_ranges': SpeedRange.objects.create(lower_limit=40),
            'announcements': Announcement.objects.create(
                title='Hidden Announcement', text='Soon', begin_at=starts, end_at=ends),
        }

    def _argument(self, name, pattern):
        if name == 'record_id':
            return self.records[pattern.default_args['section']].id
        return {'event_id': self.event.id, 'ride_id': self.ride.id}[name]

    def _all_urls(self):
        return [
            reverse(f'manage:{pattern.name}', kwargs={
                name: self._argument(name, pattern) for name in pattern.pattern.converters
            })
            for pattern in manage_urls.urlpatterns
        ]

    def _assert_everywhere(self, check):
        for url in self._all_urls():
            for method in ('get', 'post'):
                with self.subTest(url=url, method=method):
                    check(url, getattr(self.client, method)(url))

    def test_visitors_are_sent_to_the_login_page(self):
        # Arrange
        self.client.logout()

        # Act & Assert
        self._assert_everywhere(
            lambda url, response: self.assertRedirects(response, f'/login/?next={url}'))

    def test_members_are_refused(self):
        # Arrange
        self.client.force_login(self.member)

        # Act & Assert
        def check(url, response):
            self.assertContains(
                response, "You don't have access to the management pages", status_code=403)
            self.assertNotContains(response, self.event.name, status_code=403)
            self.assertNotContains(response, 'Hidden', status_code=403)

        self._assert_everywhere(check)

    def test_volunteers_are_let_in(self):
        # Act & Assert
        self._assert_everywhere(
            lambda url, response: self.assertNotIn(response.status_code, (401, 403, 404, 500)))

    def test_deactivated_volunteers_are_signed_out(self):
        # Arrange
        self.volunteer.is_active = False
        self.volunteer.save()

        # Act & Assert
        self._assert_everywhere(
            lambda url, response: self.assertRedirects(response, f'/login/?next={url}'))

    def test_access_ends_as_soon_as_staff_status_is_removed(self):
        # Arrange
        self.volunteer.is_staff = False
        self.volunteer.save()

        # Act & Assert
        self._assert_everywhere(lambda url, response: self.assertEqual(response.status_code, 403))

    def test_pages_are_not_cached(self):
        # Act & Assert
        self._assert_everywhere(
            lambda url, response: self.assertIn('no-store', response.headers.get('Cache-Control', '')))

    def test_every_management_url_is_checked(self):
        # Act & Assert
        self.assertTrue(manage_urls.urlpatterns)
        for pattern in manage_urls.urlpatterns:
            with self.subTest(pattern=pattern.name):
                self.assertLessEqual(set(pattern.pattern.converters), {'event_id', 'ride_id', 'record_id'})


class ManagementAccessServiceTests(SimpleTestCase):
    def test_who_can_manage(self):
        cases = [
            (AnonymousUser(), False),
            (User(), False),
            (User(is_staff=True), True),
            (User(is_staff=True, is_active=False), False),
            (User(is_superuser=True, is_staff=True), True),
        ]
        for user, expected in cases:
            with self.subTest(user=user, expected=expected):
                # Act & Assert
                self.assertEqual(ManagementAccessService().can_manage(user), expected)
