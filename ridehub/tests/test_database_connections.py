from unittest.mock import Mock, patch

from django.db import connection
from django.test import TestCase

from ridehub.database_connections import release_database_connections, with_released_database_connections


class ReleaseDatabaseConnectionsTests(TestCase):
    def _create_connection(self, in_atomic_block=False):
        return Mock(in_atomic_block=in_atomic_block)

    def test_closes_connections_that_are_unusable_or_past_their_age(self):
        # Arrange
        database_connection = self._create_connection()

        # Act
        with patch('ridehub.database_connections.connections') as connections:
            connections.all.return_value = [database_connection]
            release_database_connections()

        # Assert
        connections.all.assert_called_once_with(initialized_only=True)
        database_connection.close_if_unusable_or_obsolete.assert_called_once_with()

    def test_leaves_connections_inside_a_transaction_open(self):
        # Arrange
        database_connection = self._create_connection(in_atomic_block=True)

        # Act
        with patch('ridehub.database_connections.connections') as connections:
            connections.all.return_value = [database_connection]
            release_database_connections()

        # Assert
        database_connection.close_if_unusable_or_obsolete.assert_not_called()


class WithReleasedDatabaseConnectionsTests(TestCase):
    def test_releases_connections_before_and_after_the_call(self):
        # Arrange
        calls = []
        function = with_released_database_connections(lambda: calls.append('call') or 'result')

        # Act
        with patch('ridehub.database_connections.release_database_connections', side_effect=lambda: calls.append('release')):
            result = function()

        # Assert
        self.assertEqual(result, 'result')
        self.assertEqual(calls, ['release', 'call', 'release'])

    def test_releases_connections_when_the_call_fails(self):
        # Arrange
        def failing_function():
            raise ValueError('boom')

        function = with_released_database_connections(failing_function)

        # Act
        with patch('ridehub.database_connections.release_database_connections') as release:
            with self.assertRaises(ValueError):
                function()

        # Assert
        self.assertEqual(release.call_count, 2)

    def test_keeps_the_test_transaction_usable(self):
        # Arrange
        function = with_released_database_connections(lambda: connection.cursor().execute('SELECT 1'))

        # Act
        function()

        # Assert
        self.assertTrue(connection.in_atomic_block)
        self.assertIsNotNone(connection.connection)
