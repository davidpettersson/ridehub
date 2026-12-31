from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEvent
from backoffice.models import Event, Program, Registration
from backoffice.services.event_service import EventService
from web.manage_forms import EventForm
from web.tests.views.manage.base import BaseManageTestCase


class BaseEventFormTestCase(BaseManageTestCase):
    def _local(self, moment):
        return timezone.localtime(moment).strftime('%Y-%m-%dT%H:%M')

    def _data(self, **changes):
        starts_at = self.now + timedelta(days=5)
        data = {
            'program': self.program.id, 'name': 'Hill Repeats', 'description': '<p>Bring water</p>',
            'starts_at': self._local(starts_at), 'ends_at': self._local(starts_at + timedelta(hours=2)),
            'registration_closes_at': self._local(starts_at - timedelta(hours=1)), 'registration_enabled': 'on',
            'ride_leaders_wanted': 'on', 'location': 'Park',
        }
        return {name: value for name, value in {**data, **changes}.items() if value is not None}

    def _data_for(self, event, **changes):
        form = EventForm(instance=event)
        data = {}
        for field in form:
            value = field.initial
            if field.name in ('starts_at', 'ends_at', 'registration_closes_at'):
                value = self._local(value) if value else ''
            if value is not False and value is not None:
                data[field.name] = value
        return {name: value for name, value in {**data, **changes}.items() if value is not None}


class EventCreateViewTests(BaseEventFormTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('manage:event_create')

    def test_form_loads_the_editor_and_leaves_out_archived_programs(self):
        # Arrange
        Program.objects.create(name='Old Program', archived=True)

        # Act
        response = self.client.get(self.url)

        # Assert
        self.assertContains(response, 'importmap')
        self.assertContains(response, 'web/manage.js')
        self.assertContains(response, 'Day before at 9 pm')
        self.assertNotContains(response, 'Old Program')

    def test_event_is_created_as_a_draft(self):
        # Act
        response = self.client.post(self.url, self._data(state='live'))

        # Assert
        event = Event.objects.get()
        self.assertRedirects(response, reverse('manage:event_detail', args=[event.id]))
        self.assertEqual((event.name, event.state, event.location), ('Hill Repeats', Event.STATE_DRAFT, 'Park'))
        self.assertTrue(event.ride_leaders_wanted)
        self.assertFalse(event.requires_membership)
        entry = AuditEvent.objects.get(action='created')
        self.assertEqual((entry.actor, entry.target_object_id), (self.volunteer, event.id))

    def test_times_are_local(self):
        # Act
        self.client.post(self.url, self._data(
            starts_at='2027-07-04T09:00', ends_at='2027-07-04T12:00', registration_closes_at='2027-07-03T21:00'))

        # Assert
        self.assertEqual(Event.objects.get().starts_at.isoformat(), '2027-07-04T13:00:00+00:00')

    def test_descriptions_are_cleaned(self):
        # Act
        self.client.post(self.url, self._data(
            description='<p onclick="x()">Hi</p><script>alert(1)</script><a href="javascript:x()">Go</a>'))

        # Assert
        description = Event.objects.get().description
        for unsafe in ('<script', 'onclick', 'javascript:'):
            with self.subTest(unsafe=unsafe):
                self.assertNotIn(unsafe, description)

    def test_mistakes_are_explained_and_input_is_kept(self):
        cases = [
            ('name', ''), ('program', ''), ('starts_at', ''), ('starts_at', 'soon'), ('description', ''),
            ('ends_at', '2020-01-01T10:00'), ('registration_closes_at', ''),
            ('registration_closes_at', '2090-01-01T10:00'), ('starts_at', '9999-12-31T23:59'),
            ('ends_at', '9999-12-31T23:59'), ('location_url', 'javascript:alert(1)'),
            ('external_registration_url', 'nope'), ('registration_limit', '-1'), ('organizer_email', 'nope'),
        ]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                # Act
                response = self.client.post(self.url, self._data(**{'location': 'Kept Place', field: value}))

                # Assert
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context['form'].errors)
                self.assertContains(response, 'saved yet')
                self.assertContains(response, 'Kept Place')
        self.assertFalse(Event.objects.exists())

    def test_all_day_events_need_an_end(self):
        # Act
        response = self.client.post(self.url, self._data(all_day='on', ends_at=''))

        # Assert
        self.assertIn('ends_at', response.context['form'].errors)

    def test_closing_time_is_optional_with_external_registration(self):
        # Act
        self.client.post(self.url, self._data(
            registration_closes_at='', external_registration_url='https://example.com/register'))

        # Assert
        self.assertIsNone(Event.objects.get().registration_closes_at)

    def test_new_event_can_be_published_from_its_page(self):
        # Act
        self.client.post(self.url, self._data())
        event = Event.objects.get()
        self.client.post(reverse('manage:event_state', args=[event.id]), {'state': 'live'})

        # Assert
        self.client.logout()
        self.assertContains(self.client.get(reverse('event_detail', args=[event.id])), 'Hill Repeats')


class EventEditViewTests(BaseEventFormTestCase):
    def setUp(self):
        super().setUp()
        self.event = self._create_event(location='Park', registration_limit=20)
        self.url = reverse('manage:event_edit', args=[self.event.id])

    def _post(self, **changes):
        return self.client.post(self.url, self._data_for(self.event, **changes))

    def _saved(self):
        return Event.objects.get(pk=self.event.pk)

    def test_event_is_changed_and_recorded(self):
        # Act
        response = self._post(name='New Name', registration_limit=None)

        # Assert
        self.assertRedirects(response, reverse('manage:event_detail', args=[self.event.id]))
        self.assertEqual((self._saved().name, self._saved().registration_limit), ('New Name', None))
        entry = AuditEvent.objects.get()
        self.assertEqual((entry.action, entry.actor), ('updated', self.volunteer))
        self.assertLessEqual({'name', 'registration_limit'}, set(entry.details['fields']))
        self.assertContains(self.client.get(response.url), 'Edited: ')

    def test_status_cannot_be_changed_here(self):
        # Act
        self._post(name='New Name', state='archived')

        # Assert
        self.assertEqual(self._saved().state, Event.STATE_LIVE)

    def test_start_and_program_are_locked_once_riders_register(self):
        # Arrange
        other = Program.objects.create(name='Other')
        self._create_registration(self.event)

        # Act
        page = self.client.get(self.url)
        self._post(name='New Name', program=other.id, all_day='on',
                   starts_at=self._local(self.now + timedelta(days=20)))

        # Assert
        saved = self._saved()
        self.assertContains(page, 'reschedule it')
        self.assertEqual(saved.name, 'New Name')
        self.assertEqual((saved.program, saved.starts_at, saved.all_day),
                         (self.program, self.event.starts_at, False))

    def test_withdrawn_riders_do_not_lock_anything(self):
        # Arrange
        self._create_registration(self.event, state=Registration.STATE_WITHDRAWN)
        other = Program.objects.create(name='Other')

        # Act
        page = self.client.get(self.url)
        self._post(program=other.id)

        # Assert
        self.assertNotContains(page, 'Riders have registered')
        self.assertEqual(self._saved().program, other)

    def test_archived_program_of_the_event_stays_selected(self):
        # Arrange
        Program.objects.update(archived=True)

        # Act
        self._post(name='New Name')

        # Assert
        self.assertEqual((self._saved().name, self._saved().program), ('New Name', self.program))

    def test_rider_registering_meanwhile_stops_a_date_change(self):
        # Arrange
        real = EventService.has_registrations
        answers = [False]

        def has_registrations(service, event):
            return answers.pop() if answers else real(service, event)

        self._create_registration(self.event)

        # Act
        with patch.object(EventService, 'has_registrations', has_registrations):
            response = self._post(starts_at=self._local(self.now + timedelta(days=20)), registration_closes_at='',
                                  external_registration_url='https://example.com/register')

        # Assert
        self.assertRedirects(response, self.url)
        self.assertEqual(self._saved().starts_at, self.event.starts_at)

    def test_changes_made_by_someone_else_are_kept(self):
        # Arrange
        outdated = Event.objects.get(pk=self.event.pk)
        Event.objects.update(state=Event.STATE_CANCELLED, location='New Place')

        # Act
        EventService().update_event(outdated, {'name': 'New Name'}, self.volunteer)

        # Assert
        saved = self._saved()
        self.assertEqual((saved.name, saved.location, saved.state),
                         ('New Name', 'New Place', Event.STATE_CANCELLED))

    def test_two_editors_keep_each_others_changes(self):
        # Arrange
        first, second = self._open_form(self.url), self._open_form(self.url)

        # Act
        self.client.post(self.url, {**second, 'location': 'New Place', 'registration_limit': 15})
        response = self.client.post(self.url, {**first, 'name': 'New Name'}, follow=True)

        # Assert
        self.assertContains(response, 'The event is saved.')
        saved = self._saved()
        self.assertEqual((saved.name, saved.location, saved.registration_limit), ('New Name', 'New Place', 15))
        self.assertEqual(AuditEvent.objects.latest('id').details['fields'], ['name'])

    def test_two_editors_changing_the_same_thing_have_to_decide(self):
        # Arrange
        first, second = self._open_form(self.url), self._open_form(self.url)
        self.client.post(self.url, {**second, 'location': 'Their Place', 'registration_limit': 15})

        # Act
        mine = {**first, 'location': 'My Place', 'name': 'New Name'}
        refused = self.client.post(self.url, mine)
        unchanged = self._saved()
        accepted = self.client.post(self.url, self._fields_shown_on(refused))

        # Assert
        self.assertEqual(list(refused.context['form'].errors), ['location'])
        self.assertContains(refused, 'Someone else changed this')
        self.assertContains(refused, 'My Place')
        self.assertEqual((unchanged.name, unchanged.location), ('Sunday Ride', 'Their Place'))
        self.assertEqual(accepted.status_code, 302)
        saved = self._saved()
        self.assertEqual((saved.name, saved.location, saved.registration_limit), ('New Name', 'My Place', 15))

    def test_same_change_by_two_editors_is_fine(self):
        # Arrange
        first, second = self._open_form(self.url), self._open_form(self.url)

        # Act
        for data in (first, second):
            response = self.client.post(self.url, {**data, 'location': 'New Place'})

            # Assert
            self.assertEqual(response.status_code, 302)

    def test_rider_registering_while_the_page_is_open_stops_a_date_change(self):
        for changes in ({'starts_at': self._local(self.now + timedelta(days=20))}, {'all_day': 'on'}):
            with self.subTest(changes=changes):
                # Arrange
                Registration.objects.all().delete()
                opened = self._open_form(self.url)
                self._create_registration(self.event)
                data = {**opened, **changes, 'location': 'New Place',
                        'ends_at': self._local(self.now + timedelta(days=21))}

                # Act
                refused = self.client.post(self.url, data)

                # Assert
                self.assertEqual(list(refused.context['form'].errors), list(changes))
                self.assertContains(refused, 'Riders registered while you were editing')
                saved = self._saved()
                self.assertEqual((saved.starts_at, saved.all_day, saved.location), (self.event.starts_at, False, 'Park'))

    def test_saving_again_after_a_refused_date_change_keeps_the_event_whole(self):
        # Arrange
        opened = self._open_form(self.url)
        registration = self._create_registration(self.event)
        moved = self.now + timedelta(days=20)
        data = {
            **opened, 'location': 'New Place', 'starts_at': self._local(moved),
            'ends_at': self._local(moved + timedelta(hours=2)), 'registration_closes_at': self._local(moved)}

        # Act
        refused = self.client.post(self.url, data)
        self.client.post(self.url, self._fields_shown_on(refused))

        # Assert
        saved = self._saved()
        self.assertEqual((saved.starts_at, saved.ends_at, saved.registration_closes_at, saved.location), (
            self.event.starts_at, self.event.ends_at, self.event.registration_closes_at, 'New Place'))
        self.assertEqual(self._saved().registration_set.get(), registration)

    def test_fields_that_unlock_keep_their_values_until_shown(self):
        # Arrange
        Event.objects.update(all_day=True, ends_at=self.now + timedelta(days=4))
        registration = self._create_registration(self.event)
        opened = self._open_form(self.url)
        registration.delete()
        starts_at = self._local(self.now + timedelta(days=2))

        # Act
        first = self.client.post(self.url, {**opened, 'location': 'New Place'})
        after_first = self._saved()
        second = self.client.post(self.url, {**opened, 'name': '', 'starts_at': starts_at})
        form = second.context['form']
        self.client.post(self.url, {
            **self._fields_shown_on(second), 'name': 'Newer Name', 'starts_at': starts_at,
            'registration_closes_at': starts_at})

        # Assert
        self.assertNotIn('starts_at', opened)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(
            (after_first.location, after_first.starts_at, after_first.program, after_first.all_day),
            ('New Place', self.event.starts_at, self.program, True))
        self.assertEqual(list(form.errors), ['name'])
        self.assertEqual(form['starts_at'].value(), self._local(self.event.starts_at))
        saved = self._saved()
        self.assertEqual((saved.name, self._local(saved.starts_at)), ('Newer Name', starts_at))

    def test_untouched_fields_follow_what_someone_else_saved(self):
        earlier, later = self.now + timedelta(days=1), self.now + timedelta(days=30)
        new_program = Program.objects.create(name='New Program')
        cases = {
            'moved earlier': {'starts_at': earlier, 'registration_closes_at': earlier, 'ends_at': None},
            'moved later': {'starts_at': later, 'registration_closes_at': later, 'ends_at': None},
            'other program': {'program': new_program},
            'registration here': {'external_registration_url': ''},
        }
        for name, changes in cases.items():
            with self.subTest(name=name):
                # Arrange
                Registration.objects.all().delete()
                Program.objects.update(archived=False)
                Event.objects.update(
                    name='Sunday Ride', program=self.program, starts_at=self.event.starts_at,
                    ends_at=self.event.starts_at + timedelta(hours=2),
                    registration_closes_at=self.event.starts_at, external_registration_url='https://example.com')
                opened = self._open_form(self.url)
                Event.objects.update(**changes)
                Program.objects.filter(pk=self.program.pk).update(archived=name == 'other program')
                self._create_registration(self.event)

                # Act
                response = self.client.post(self.url, {**opened, 'name': 'New Name'})

                # Assert
                self.assertEqual(response.status_code, 302)
                saved = self._saved()
                self.assertEqual(saved.name, 'New Name')
                for field, value in changes.items():
                    self.assertEqual(getattr(saved, field), value)

    def test_input_is_kept_when_it_no_longer_fits_what_someone_else_saved(self):
        # Arrange
        opened = self._open_form(self.url)
        earlier = self.now + timedelta(days=1)
        Event.objects.update(starts_at=earlier, registration_closes_at=earlier)

        # Act
        response = self.client.post(self.url, {
            **opened, 'name': 'New Name', 'registration_closes_at': self._local(self.now + timedelta(days=2))})

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'New Name')
        self.assertIn('registration_closes_at', response.context['form'].errors)
        self.assertEqual(self._saved().starts_at, earlier)

    def test_spacing_and_line_endings_are_not_changes(self):
        # Arrange
        Event.objects.update(description='<p>a</p>\n<p>b</p>\n', location=' Park ')
        opened = self._open_form(self.url)

        # Act
        response = self.client.post(self.url, {
            **opened, 'description': '<p>a</p>\r\n<p>b</p>\r\n', 'location': 'Park'}, follow=True)

        # Assert
        self.assertContains(response, 'There was nothing to change.')

    def test_cleaning_an_untouched_description_is_not_a_change(self):
        # Arrange
        Event.objects.update(description='<p onclick="x()">Bring water</p>')

        # Act
        self.client.post(self.url, {**self._open_form(self.url), 'name': 'New Name'})

        # Assert
        self.assertEqual(AuditEvent.objects.get().details['fields'], ['name'])

    def test_existing_external_address_can_stay_when_riders_registered(self):
        # Arrange
        Event.objects.update(external_registration_url='https://example.com/a')
        self._create_registration(self.event)

        # Act
        response = self.client.post(
            self.url, {**self._open_form(self.url), 'external_registration_url': 'https://example.com/b'})

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._saved().external_registration_url, 'https://example.com/b')

    def test_registering_riders_do_not_stop_other_changes(self):
        # Arrange
        opened = self._open_form(self.url)
        self._create_registration(self.event)

        # Act
        response = self.client.post(self.url, {**opened, 'location': 'New Place'})

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertEqual((self._saved().location, self._saved().starts_at), ('New Place', self.event.starts_at))

    def test_strange_shown_values_do_no_harm(self):
        for shown in ('', 'x', '[]', '{}', '{"name": 5}', '{"state": "x", "id": 1}', 'null', '[' * 100000):
            with self.subTest(shown=shown):
                # Act
                response = self.client.post(self.url, {**self._open_form(self.url), 'shown_values': shown})

                # Assert
                self.assertIn(response.status_code, (200, 302))
                self.assertEqual((self._saved().name, self._saved().state), ('Sunday Ride', Event.STATE_LIVE))

    def test_registration_cannot_move_elsewhere_once_riders_register(self):
        # Arrange
        self._create_registration(self.event)

        # Act
        response = self.client.post(
            self.url, {**self._open_form(self.url), 'external_registration_url': 'https://example.com'})

        # Assert
        self.assertContains(response, 'Riders have already registered here')
        self.assertEqual(self._saved().external_registration_url, '')

    def test_archived_events_are_gone(self):
        # Arrange
        Event.objects.update(state=Event.STATE_ARCHIVED)

        # Act & Assert
        self.assertEqual(self.client.get(self.url).status_code, 404)
        with self.assertRaises(ValueError):
            EventService().update_event(self.event, {'name': 'New Name'}, self.volunteer)

    def test_saving_without_changes_records_nothing(self):
        # Arrange
        starts_at = self.now.replace(second=30) + timedelta(days=3)
        Event.objects.update(starts_at=starts_at, registration_closes_at=starts_at - timedelta(minutes=5))

        # Act
        response = self.client.post(self.url, self._open_form(self.url), follow=True)

        # Assert
        self.assertContains(response, 'There was nothing to change.')
        self.assertFalse(AuditEvent.objects.exists())
        self.assertEqual(self._saved().starts_at, starts_at)

    def test_times_around_clock_changes(self):
        cases = [
            ('2027-11-07T01:30', '2027-11-07T05:30:00+00:00'),
            (' 2027-11-07T01:30', '2027-11-07T05:30:00+00:00'),
            ('2027-03-14T02:30', None),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                # Act
                response = self.client.post(
                    reverse('manage:event_create'),
                    self._data(starts_at=value, ends_at='', registration_closes_at='2027-01-01T10:00'))

                # Assert
                if expected:
                    self.assertEqual(Event.objects.latest('id').starts_at.isoformat(), expected)
                else:
                    self.assertContains(response, 'the clocks go forward')

    def test_invalid_updates_are_refused_by_the_service(self):
        # Act & Assert
        with self.assertRaises(ValidationError):
            EventService().update_event(self.event, {'registration_limit': -1}, self.volunteer)
        self.assertEqual(self._saved().registration_limit, 20)
