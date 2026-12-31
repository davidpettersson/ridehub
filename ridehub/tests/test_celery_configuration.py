from celery import current_app
from django.conf import settings
from django.test import SimpleTestCase

import backoffice.tasks


class CeleryConfigurationTests(SimpleTestCase):
    def test_every_scheduled_task_exists(self):
        # Act & Assert
        for name, entry in settings.CELERY_BEAT_SCHEDULE.items():
            with self.subTest(entry=name):
                self.assertIn(entry['task'], current_app.tasks)

    def test_unsent_notifications_are_picked_up_every_five_minutes(self):
        # Act
        schedules = [
            entry['schedule'] for entry in settings.CELERY_BEAT_SCHEDULE.values()
            if entry['task'] == backoffice.tasks.deliver_event_notifications.name
        ]

        # Assert
        self.assertEqual(len(schedules), 1)
        self.assertEqual(schedules[0].minute, set(range(0, 60, 5)))
        self.assertEqual(schedules[0].hour, set(range(24)))

    def test_queueing_notifications_does_not_wait_for_a_result_store(self):
        # Act & Assert
        self.assertTrue(backoffice.tasks.deliver_event_notifications.ignore_result)

    def test_a_hanging_mail_server_is_given_up_on(self):
        # Act & Assert
        self.assertLessEqual(settings.EMAIL_TIMEOUT, 30)
