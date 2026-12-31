from django.contrib.auth.models import AnonymousUser, Group, Permission, User
from django.test import TestCase

from backoffice.services.management_access_service import ManagementAccessService
from backoffice.tests.access import allow_managing_registrations


class ManagementAccessServiceTests(TestCase):
    def setUp(self):
        self.service = ManagementAccessService()

    def _create_user(self, **fields):
        return User.objects.create_user(username=f'user{User.objects.count()}', **fields)

    def test_who_can_manage_registrations(self):
        # Arrange
        cases = [
            ('visitor', AnonymousUser(), False),
            ('member', self._create_user(), False),
            ('member with permission', allow_managing_registrations(self._create_user()), False),
            ('staff', self._create_user(is_staff=True), False),
            ('staff with permission', allow_managing_registrations(self._create_user(is_staff=True)), True),
            ('admin', self._create_user(is_staff=True, is_superuser=True), True),
            ('inactive admin', self._create_user(is_staff=True, is_superuser=True, is_active=False), False),
        ]
        for name, user, expected in cases:
            with self.subTest(user=name):
                # Act & Assert
                self.assertEqual(self.service.can_manage_registrations(user), expected)

    def test_ride_administrators_have_the_permission(self):
        # Arrange
        user = self._create_user(is_staff=True)
        user.groups.add(Group.objects.get(name='Ride Administrators'))

        # Act & Assert
        self.assertTrue(self.service.can_manage_registrations(user))
        self.assertEqual(Permission.objects.filter(codename='manage_registrations').count(), 1)

    def test_who_can_open_the_admin(self):
        # Arrange
        staff_with_rights = self._create_user(is_staff=True)
        staff_with_rights.user_permissions.add(Permission.objects.get(codename='change_event'))
        member_with_rights = self._create_user()
        member_with_rights.user_permissions.add(Permission.objects.get(codename='change_event'))
        cases = [
            ('visitor', AnonymousUser(), False),
            ('staff', self._create_user(is_staff=True), False),
            ('staff who manage registrations', allow_managing_registrations(self._create_user(is_staff=True)), False),
            ('staff with admin rights', staff_with_rights, True),
            ('member with admin rights', member_with_rights, False),
            ('admin', self._create_user(is_staff=True, is_superuser=True), True),
        ]
        for name, user, expected in cases:
            with self.subTest(user=name):
                # Act & Assert
                self.assertEqual(self.service.can_open_admin(user), expected)
