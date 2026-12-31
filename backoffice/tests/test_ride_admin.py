from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from backoffice.models import Event, Program, Ride, Route


class RideAdminTests(TestCase):
    def setUp(self):
        starts_at = timezone.now() + timedelta(days=3)
        self.event = Event.objects.create(
            program=Program.objects.create(name='Sunday Rides'), name='Sunday Ride', starts_at=starts_at,
            registration_closes_at=starts_at, description='<p>Bring water</p>')
        self.ride = Ride.objects.create(event=self.event, name='A', route=Route.objects.create(name='River Loop'))
        self.client.force_login(User.objects.create_superuser('admin'))
        self.url = reverse('admin:backoffice_event_change', args=[self.event.id])

    def _submit(self, **changes):
        page = self.client.get(self.url)
        forms = [page.context['adminform'].form]
        for formset in page.context['inline_admin_formsets']:
            forms += [formset.formset.management_form, *formset.formset.forms]
        data = {}
        for form in forms:
            for field in form:
                value = field.value()
                widget = field.field.widget
                if hasattr(widget, 'decompress'):
                    for index, part in enumerate(widget.decompress(value)):
                        data[f'{field.html_name}_{index}'] = part or ''
                elif value is not None and value is not False:
                    data[field.html_name] = value
        return self.client.post(self.url, {**data, **changes})

    def test_old_rides_without_speed_ranges_do_not_stop_other_changes(self):
        # Act
        response = self._submit(**{'name': 'New Name', 'ride_set-0-ordering': 3})

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Event.objects.get().name, 'New Name')

    def test_changed_rides_need_a_speed_range(self):
        # Act
        response = self._submit(**{'ride_set-0-name': 'B'})

        # Assert
        self.assertContains(response, 'Choose at least one speed range.')
        self.assertEqual(Ride.objects.get().name, 'A')

    def test_old_rides_without_speed_ranges_can_be_marked_as_removed(self):
        # Act
        response = self._submit(**{'ride_set-0-deleted': 'on'})

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Ride.objects.get().deleted)
