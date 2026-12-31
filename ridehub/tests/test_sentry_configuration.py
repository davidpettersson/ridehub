from django.test import TestCase
from sentry_sdk.integrations.celery import CeleryIntegration

from ridehub.settings import _scrub_sentry_event, _scrub_sentry_log, _sentry_integrations, _sentry_options


class SentryIntegrationTests(TestCase):

    def _celery_integration(self):
        return next(i for i in _sentry_integrations() if isinstance(i, CeleryIntegration))

    def test_celery_integration_is_configured(self):
        # Act
        integration = self._celery_integration()

        # Assert
        self.assertIsNotNone(integration)

    def test_beat_tasks_are_monitored(self):
        # Act
        integration = self._celery_integration()

        # Assert
        self.assertTrue(integration.monitor_beat_tasks)

    def test_no_beat_tasks_are_excluded_from_monitoring(self):
        # Act
        integration = self._celery_integration()

        # Assert
        self.assertIsNone(integration.exclude_beat_tasks)


class SentryPrivacyTests(TestCase):

    def test_request_bodies_and_local_variables_are_not_collected(self):
        # Act
        options = _sentry_options()

        # Assert
        self.assertFalse(options['send_default_pii'])
        self.assertEqual(options['max_request_body_size'], 'never')
        self.assertFalse(options['include_local_variables'])

    def test_events_transactions_and_logs_are_scrubbed(self):
        # Act
        options = _sentry_options()

        # Assert
        self.assertIs(options['before_send'], _scrub_sentry_event)
        self.assertIs(options['before_send_transaction'], _scrub_sentry_event)
        self.assertIs(options['before_send_log'], _scrub_sentry_log)

    def test_email_addresses_are_removed_from_event(self):
        # Arrange
        event = {
            'exception': {'values': [{'value': 'Key (email)=(rider@example.com) already exists.'}]},
            'breadcrumbs': {'values': [{'message': 'Sent to rider@example.com'}]},
        }

        # Act
        scrubbed = _scrub_sentry_event(event, {})

        # Assert
        self.assertNotIn('rider@example.com', str(scrubbed))

    def test_email_addresses_are_removed_from_log_body_and_attributes(self):
        # Arrange
        log = {
            'body': 'User rider@example.com registered',
            'attributes': {'sentry.message.parameter.0': 'rider@example.com', 'code.line.number': 12},
        }

        # Act
        scrubbed = _scrub_sentry_log(log, {})

        # Assert
        self.assertEqual(scrubbed, {
            'body': 'User [email] registered',
            'attributes': {'sentry.message.parameter.0': '[email]', 'code.line.number': 12},
        })

    def test_login_token_is_removed_from_access_log(self):
        # Arrange
        log = {
            'body': '203.0.113.1:0 - "GET /login/auth/?sesame=secret HTTP/1.1" 302',
            'attributes': {'sentry.message.parameter.2': '/login/auth/?sesame=secret'},
        }

        # Act
        scrubbed = _scrub_sentry_log(log, {})

        # Assert
        self.assertNotIn('secret', str(scrubbed))
        self.assertIn('GET /login/auth/', scrubbed['body'])

    def test_registration_search_is_removed_from_request(self):
        # Arrange
        event = {'request': {
            'url': 'https://example.com/events/1/registrations/manage?search=Jane',
            'query_string': 'search=Jane',
        }}

        # Act
        scrubbed = _scrub_sentry_event(event, {})

        # Assert
        self.assertNotIn('Jane', str(scrubbed))

    def test_query_string_is_removed_from_referer(self):
        # Arrange
        event = {'request': {'headers': {
            'Host': 'example.com',
            'Referer': 'https://example.com/login/auth/?sesame=secret',
        }}}

        # Act
        scrubbed = _scrub_sentry_event(event, {})

        # Assert
        self.assertEqual(scrubbed['request']['headers'], {
            'Host': 'example.com',
            'Referer': 'https://example.com/login/auth/',
        })
