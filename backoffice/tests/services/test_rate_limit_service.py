from unittest.mock import patch

from django.conf import settings
from django.test import TestCase

from backoffice.services.rate_limit_service import LOGIN_LINK_PER_EMAIL, RateLimitService


class RateLimitServiceTests(TestCase):
    def setUp(self):
        self.service = RateLimitService()

    def test_requests_are_allowed_when_the_cache_fails(self):
        # Arrange
        with patch('backoffice.services.rate_limit_service.caches') as caches:
            caches.__getitem__.return_value.add.side_effect = ConnectionError

            # Act
            with self.assertLogs('backoffice.services.rate_limit_service', level='ERROR') as logs:
                seconds = self.service.seconds_until_allowed(LOGIN_LINK_PER_EMAIL, 'rider@example.com')

        # Assert
        self.assertEqual(seconds, 0)
        self.assertNotIn('rider@example.com', ''.join(logs.output))

    def test_identifier_is_not_stored_in_the_key(self):
        # Arrange
        with patch('backoffice.services.rate_limit_service.caches') as caches:
            cache = caches.__getitem__.return_value
            cache.incr.return_value = 1

            # Act
            self.service.seconds_until_allowed(LOGIN_LINK_PER_EMAIL, 'rider@example.com')

        # Assert
        self.assertNotIn('rider', cache.add.call_args.args[0])

    def test_missing_identifier_is_not_limited(self):
        # Act
        seconds = [self.service.seconds_until_allowed(LOGIN_LINK_PER_EMAIL, None) for _ in range(10)]

        # Assert
        self.assertEqual(set(seconds), {0})

    def test_ipv6_addresses_are_grouped_by_network(self):
        # Act
        groups = {self.service.group_address(address) for address in ('2001:db8:1:2::1', '2001:db8:1:2:ffff::9')}

        # Assert
        self.assertEqual(groups, {'2001:db8:1:2::/64'})

    def test_ipv4_addresses_are_kept_apart(self):
        # Act
        groups = [self.service.group_address(address) for address in ('203.0.113.1', '::ffff:203.0.113.1', '203.0.113.2')]

        # Assert
        self.assertEqual(groups, ['203.0.113.1', '203.0.113.1', '203.0.113.2'])

    def test_login_links_outlive_the_email_limit(self):
        # Assert
        self.assertLessEqual(LOGIN_LINK_PER_EMAIL.window_seconds, settings.SESAME_MAX_AGE)
