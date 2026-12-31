from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from django.utils.html import escape

from backoffice.models import Event, Program, Registration, Ride, Route, SpeedRange
from backoffice.tests.access import allow_managing_registrations


class BaseManageTestCase(TestCase):
    def setUp(self):
        self.now = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        self.program = Program.objects.create(name='Sunday Rides')
        self.route = Route.objects.create(name='River Loop', distance=60)
        self.speed_range = SpeedRange.objects.create(lower_limit=20, upper_limit=24)
        self.member = User.objects.create_user(username='member', email='member@example.com')
        self.volunteer = User.objects.create_user(
            username='volunteer', email='volunteer@example.com', first_name='Vera', last_name='Volunteer',
            is_staff=True)
        allow_managing_registrations(self.volunteer)
        self.client.force_login(self.volunteer)

    def _create_event(self, name='Sunday Ride', days=3, **fields):
        starts_at = self.now + timedelta(days=days)
        return Event.objects.create(**{
            'program': self.program, 'name': name, 'starts_at': starts_at,
            'registration_closes_at': starts_at, 'description': '<p>Bring water</p>', **fields})

    def _create_ride(self, event, name='Long Ride', with_speed_range=True):
        ride = Ride.objects.create(event=event, name=name, route=self.route)
        if with_speed_range:
            ride.speed_ranges.add(self.speed_range)
        return ride

    def _create_registration(self, event, number=1, state=Registration.STATE_CONFIRMED, **fields):
        return Registration.objects.create(**{
            'event': event, 'name': f'Rider Number{number}', 'first_name': 'Rider', 'last_name': f'Number{number}',
            'email': f'rider{number}@example.com', 'state': state, **fields})

    def _open_form(self, url):
        return self._fields_shown_on(self.client.get(url))

    def _fields_shown_on(self, response):
        form = response.context['form']
        self.assertContains(response, f'name="shown_values" value="{escape(form.shown_values)}"', count=1)
        data = {'shown_values': form.shown_values}
        for field in form:
            value = field.field.widget.format_value(field.value()) if field.widget_type != 'checkbox' else field.value()
            if not field.field.disabled and value is not None and value is not False:
                data[field.name] = 'on' if value is True else value
        return data
