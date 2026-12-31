from importlib import import_module

from django.apps import apps
from django.contrib.auth.models import User
from django.test import TestCase

from backoffice.models import UserProfile

migration = import_module('backoffice.migrations.0096_name_visibility_signed_in_default')


class NameVisibilityMigrationTestCase(TestCase):
    def _create_profile(self, username, name_visibility) -> UserProfile:
        user = User.objects.create_user(username=username)
        user.profile.name_visibility = name_visibility
        user.profile.save()
        return user.profile

    def test_public_profiles_become_visible_to_signed_in_users_only(self):
        # Arrange
        profile = self._create_profile('public', UserProfile.NameVisibility.PUBLIC)

        # Act
        migration.hide_public_names(apps, None)

        # Assert
        profile.refresh_from_db()
        self.assertEqual(profile.name_visibility, UserProfile.NameVisibility.ONLY_USERS)

    def test_stricter_choices_are_kept(self):
        # Arrange
        profile = self._create_profile('strict', UserProfile.NameVisibility.ONLY_REQUIRED_USERS)

        # Act
        migration.hide_public_names(apps, None)

        # Assert
        profile.refresh_from_db()
        self.assertEqual(profile.name_visibility, UserProfile.NameVisibility.ONLY_REQUIRED_USERS)
