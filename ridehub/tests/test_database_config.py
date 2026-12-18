import os
from unittest.mock import patch

from django.test import TestCase

from ridehub.database_config import heroku_database

DATABASE_URL = 'postgres://user:secret@db.example.com:5432/ridehub'


class HerokuDatabaseTests(TestCase):

    def test_persistent_connections_are_disabled(self):
        # Act
        with patch.dict(os.environ, {'DATABASE_URL': DATABASE_URL}, clear=True):
            database = heroku_database()

        # Assert
        self.assertEqual(database['CONN_MAX_AGE'], 0)

    def test_connections_are_health_checked(self):
        # Act
        with patch.dict(os.environ, {'DATABASE_URL': DATABASE_URL}, clear=True):
            database = heroku_database()

        # Assert
        self.assertTrue(database['CONN_HEALTH_CHECKS'])

    def test_ssl_is_required(self):
        # Act
        with patch.dict(os.environ, {'DATABASE_URL': DATABASE_URL}, clear=True):
            database = heroku_database()

        # Assert
        self.assertEqual(database['OPTIONS']['sslmode'], 'require')

    def test_no_pool_without_a_pool_size(self):
        # Act
        with patch.dict(os.environ, {'DATABASE_URL': DATABASE_URL}, clear=True):
            database = heroku_database()

        # Assert
        self.assertNotIn('pool', database['OPTIONS'])

    def test_pool_is_sized_from_the_environment(self):
        # Arrange
        environment = {'DATABASE_URL': DATABASE_URL, 'DATABASE_POOL_MAX_SIZE': '4'}

        # Act
        with patch.dict(os.environ, environment, clear=True):
            database = heroku_database()

        # Assert
        self.assertEqual(database['OPTIONS']['pool']['max_size'], 4)
        self.assertEqual(database['OPTIONS']['pool']['min_size'], 1)

    def test_pool_keeps_ssl_required(self):
        # Arrange
        environment = {'DATABASE_URL': DATABASE_URL, 'DATABASE_POOL_MAX_SIZE': '4'}

        # Act
        with patch.dict(os.environ, environment, clear=True):
            database = heroku_database()

        # Assert
        self.assertEqual(database['OPTIONS']['sslmode'], 'require')

    def test_a_zero_pool_size_disables_the_pool(self):
        # Arrange
        environment = {'DATABASE_URL': DATABASE_URL, 'DATABASE_POOL_MAX_SIZE': '0'}

        # Act
        with patch.dict(os.environ, environment, clear=True):
            database = heroku_database()

        # Assert
        self.assertNotIn('pool', database['OPTIONS'])
