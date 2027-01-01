from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEvent
from backoffice.models import Announcement, Program, Route, SpeedRange
from backoffice.services.shared_record_service import SharedRecordService
from web.tests.views.manage.base import BaseManageTestCase


class BaseSharedRecordTestCase(BaseManageTestCase):
    def _url(self, name, record=None):
        return reverse(f'manage:{name}', args=[record.pk] if record else [])

    def _local(self, moment):
        return timezone.localtime(moment).strftime('%Y-%m-%dT%H:%M')

    def _announcement_data(self, **changes):
        return {
            'title': 'Bridge closed', 'text': '<p>Use the <strong>other</strong> bridge</p>', 'type': 'w',
            'audience': 'e', 'begin_at': self._local(self.now - timedelta(days=1)),
            'end_at': self._local(self.now + timedelta(days=2)), **changes}


class SharedRecordTests(BaseSharedRecordTestCase):
    def test_each_kind_can_be_added_changed_and_listed(self):
        cases = [
            ('route', Route, {'name': 'Hills', 'distance': 80}, {'name': 'High Hills', 'distance': 80}, 'High Hills'),
            ('program', Program, {'name': 'Tours', 'article': 'a'}, {'name': 'Big Tours', 'article': 'a'}, 'Big Tours'),
            ('speed_range', SpeedRange, {'lower_limit': 30}, {'lower_limit': 30, 'upper_limit': 34}, '30-34 km/h'),
            ('announcement', Announcement, self._announcement_data(), self._announcement_data(title='Road closed'),
             'Road closed'),
        ]
        for kind, model, data, changed, label in cases:
            with self.subTest(kind=kind):
                # Act
                form_page = self.client.get(self._url(f'{kind}_create'))
                created = self.client.post(self._url(f'{kind}_create'), data, follow=True)
                record = model.objects.latest('id')
                edit_page = self.client.get(self._url(f'{kind}_edit', record))
                updated = self.client.post(self._url(f'{kind}_edit', record), changed, follow=True)

                # Assert
                self.assertContains(form_page, '<form method="post"')
                self.assertContains(created, 'is added.')
                self.assertContains(edit_page, str(record))
                self.assertRedirects(updated, self._url(f'{kind}_list'))
                self.assertContains(updated, f'{label} is saved.')
                actions = AuditEvent.objects.filter(target_object_id=record.pk).order_by('id')
                self.assertEqual([(entry.action, entry.actor) for entry in actions][-2:],
                                 [('created', self.volunteer), ('updated', self.volunteer)])

    def test_mistakes_are_explained(self):
        cases = [
            ('route', {'name': ''}, 'name'),
            ('route', {'name': 'A', 'url': 'javascript:alert(1)'}, 'url'),
            ('route', {'name': 'A', 'distance': -1}, 'distance'),
            ('route', {'name': 'A', 'url': 'https://example.com/routes/1'}, 'url'),
            ('route', {'name': 'A', 'url': 'https://ridewithgps.com/routes/1?privacy_code=x'}, 'url'),
            ('program', {'name': 'A', 'article': 'a', 'color': '#fff'}, 'color'),
            ('program', {'name': '', 'article': 'a'}, 'name'),
            ('program', {'name': 'A', 'article': 'a', 'color': 'red;background:url(x)'}, 'color'),
            ('speed_range', {'lower_limit': 20, 'upper_limit': 10}, 'upper_limit'),
            ('speed_range', {'lower_limit': 20, 'upper_limit': 24}, '__all__'),
            ('announcement', self._announcement_data(end_at=self._local(self.now - timedelta(days=2))), 'end_at'),
            ('announcement', self._announcement_data(end_at='9999-12-31T23:59'), 'end_at'),
            *[('announcement', self._announcement_data(text=text), 'text') for text in (
                '', '<p></p>', '<p>&nbsp;</p>', '<script>x()</script>', f'<p>{"x" * 6000}</p>')],
        ]
        for kind, data, field in cases:
            with self.subTest(kind=kind, field=field):
                # Act
                response = self.client.post(self._url(f'{kind}_create'), data)

                # Assert
                self.assertIn(field, response.context['form'].errors)
        self.assertFalse(AuditEvent.objects.exists())

    def test_edit_page_says_how_many_events_a_change_affects(self):
        # Arrange
        ride = self._create_ride(self._create_event())
        self._create_registration(ride.event, ride=ride, speed_range_preference=self.speed_range)

        for kind, record in (('program', self.program), ('route', self.route), ('speed_range', self.speed_range)):
            with self.subTest(kind=kind):
                # Act
                response = self.client.get(self._url(f'{kind}_edit', record))

                # Assert
                self.assertContains(response, '1 upcoming event</strong>')
                table = self.client.get(self._url(f'{kind}_list')).context['table']
                self.assertEqual([row.get_cell('upcoming_events') for row in table.rows], [1])
        self.assertContains(response, "1 registered rider chose it and won't be told.")

    def test_saving_without_changes_records_nothing(self):
        # Act
        response = self.client.post(
            self._url('route_edit', self.route), {'name': self.route.name, 'distance': 60}, follow=True)

        # Assert
        self.assertContains(response, 'There was nothing to change.')
        self.assertFalse(AuditEvent.objects.exists())

    def test_two_editors_keep_each_others_changes(self):
        # Arrange
        url = self._url('route_edit', self.route)
        first, second = self._open_form(url), self._open_form(url)

        # Act
        self.client.post(url, {**second, 'distance': 75})
        self.client.post(url, {**first, 'name': 'River Loop West'})
        conflict = self.client.post(url, {**first, 'distance': 80})

        # Assert
        route = Route.objects.get()
        self.assertEqual((route.name, route.distance), ('River Loop West', 75))
        self.assertEqual(list(conflict.context['form'].errors), ['distance'])

    def test_failing_to_add_keeps_the_form(self):
        for error, message in ((ValidationError('Already there'), 'Already there'),
                               (IntegrityError(), 'This route was not added.')):
            with self.subTest(error=error), patch.object(SharedRecordService, 'create', side_effect=error):
                # Act
                response = self.client.post(self._url('route_create'), {'name': 'My Route'})

                # Assert
                self.assertContains(response, message)
                self.assertContains(response, 'My Route')

    def test_old_values_do_not_stop_other_changes(self):
        # Arrange
        Route.objects.update(url='https://ridewithgps.com/routes/1?privacy_code=x')
        Program.objects.update(color='#fff')
        announcement = Announcement.objects.create(
            title='Old', text=f'<p>{"x" * 6000}</p>', begin_at=self.now, end_at=self.now + timedelta(days=1))
        cases = [('route', self.route, 'name'), ('program', self.program, 'name'),
                 ('announcement', announcement, 'title')]

        for kind, record, field in cases:
            with self.subTest(kind=kind):
                # Act
                url = self._url(f'{kind}_edit', record)
                self.client.post(url, {**self._open_form(url), field: 'New Name'})

                # Assert
                record.refresh_from_db()
                self.assertEqual(getattr(record, field), 'New Name')

    def test_untouched_link_follows_what_someone_else_saved(self):
        # Arrange
        Route.objects.update(url='https://ridewithgps.com/routes/1?privacy_code=x')
        url = self._url('route_edit', self.route)
        opened = self._open_form(url)
        Route.objects.update(url='https://ridewithgps.com/routes/1')

        # Act
        response = self.client.post(url, {**opened, 'name': 'New Name'})

        # Assert
        self.assertEqual(response.status_code, 302)
        route = Route.objects.get()
        self.assertEqual((route.name, route.url), ('New Name', 'https://ridewithgps.com/routes/1'))

    def test_preview_shows_what_someone_else_saved(self):
        # Arrange
        announcement = Announcement.objects.create(
            title='Roads', text='<p>All open</p>', begin_at=self.now, end_at=self.now + timedelta(days=1))
        url = self._url('announcement_edit', announcement)
        opened = self._open_form(url)
        Announcement.objects.update(text='<p>Road closed</p>')

        # Act
        response = self.client.post(url, {**opened, 'title': 'New Title', 'preview': 'yes'})

        # Assert
        self.assertEqual((response.context['preview'].title, response.context['preview'].text),
                         ('New Title', '<p>Road closed</p>'))

    def test_failing_to_save_a_change_shows_a_message(self):
        for error in (ValidationError('Same'), IntegrityError(), Route.DoesNotExist()):
            with self.subTest(error=error), patch.object(SharedRecordService, 'update', side_effect=error):
                # Act
                url = self._url('route_edit', self.route)
                response = self.client.post(url, {**self._open_form(url), 'name': 'New Name'}, follow=True)

                # Assert
                self.assertContains(response, 'Nothing was saved')

    def test_past_use_is_mentioned(self):
        # Arrange
        self._create_ride(self._create_event(days=-3))

        for kind, record in (('program', self.program), ('route', self.route), ('speed_range', self.speed_range)):
            with self.subTest(kind=kind):
                # Act & Assert
                self.assertContains(self.client.get(self._url(f'{kind}_edit', record)), 'No upcoming events use this')

    def test_all_fields_can_be_edited(self):
        cases = [
            ('route', {'name', 'url', 'distance', 'elevation_gain'}),
            ('program', {'name', 'article', 'emoji', 'color', 'description'}),
            ('speed_range', {'lower_limit', 'upper_limit'}),
            ('announcement', {'title', 'text', 'type', 'audience', 'begin_at', 'end_at'}),
        ]
        for kind, fields in cases:
            with self.subTest(kind=kind):
                # Act
                response = self.client.get(self._url(f'{kind}_create'))

                # Assert
                for field in fields:
                    self.assertContains(response, f'name="{field}"')
                self.assertEqual(set(response.context['form'].fields), fields)

    def test_losing_a_race_shows_a_message(self):
        for error in (ValidationError('Changed'), Route.DoesNotExist()):
            with self.subTest(error=error), patch.object(SharedRecordService, 'update', side_effect=error):
                # Act
                response = self.client.post(self._url('route_edit', self.route), {'name': 'New'}, follow=True)

                # Assert
                self.assertContains(response, 'Nothing was saved')

    def test_names_are_escaped(self):
        # Arrange
        script = '<script>alert(1)</script>'
        Route.objects.update(name=script)
        Program.objects.update(name=script, description=script)
        announcement = Announcement.objects.create(
            title=script, text='x', begin_at=self.now, end_at=self.now + timedelta(days=1))

        for name, record in (('route', self.route), ('program', self.program), ('announcement', announcement)):
            for page in (self._url(f'{name}_list'), self._url(f'{name}_edit', record)):
                with self.subTest(page=page):
                    # Act & Assert
                    self.assertNotContains(self.client.get(page), script)

    def test_list_queries_do_not_grow(self):
        for name in ('route', 'program', 'speed_range', 'announcement'):
            with self.subTest(name=name):
                # Arrange
                url = self._url(f'{name}_list')
                self.client.get(url)
                with self.assertNumQueries(9 if name == 'route' else 8) as single:
                    self.client.get(url)
                for number in range(4):
                    Route.objects.create(name=f'Route {number}')
                    Program.objects.create(name=f'Program {number}')
                    SpeedRange.objects.create(lower_limit=100 + number)
                    Announcement.objects.create(
                        title='Hi', text='x', begin_at=self.now, end_at=self.now + timedelta(days=1))

                # Act & Assert
                with self.assertNumQueries(len(single)):
                    self.client.get(url)


class ArchiveRecordTests(BaseSharedRecordTestCase):
    def test_archived_programs_and_routes_cannot_be_chosen_for_new_events(self):
        # Arrange
        event = self._create_event()
        form_pages = {'program': self._url('event_create'), 'route': reverse('manage:ride_create', args=[event.id])}

        for kind, record in (('program', self.program), ('route', self.route)):
            for archived in ('yes', 'no'):
                with self.subTest(kind=kind, archived=archived):
                    # Act
                    response = self.client.post(
                        self._url(f'{kind}_archive', record), {'archived': archived}, follow=True)

                    # Assert
                    self.assertRedirects(response, self._url(f'{kind}_edit', record))
                    choices = self.client.get(form_pages[kind]).context['form'].fields[kind].queryset
                    self.assertEqual(record in choices, archived == 'no')

    def test_edit_page_offers_what_is_possible(self):
        cases = [
            ({}, True, 'value="yes"', None),
            ({'archived': True}, True, 'value="no"', None),
            ({'deleted': True, 'archived': True}, False, None, 'gone from Ride with GPS'),
            ({'last_imported_at': self.now}, True, 'value="yes"', 'imported from Ride with GPS'),
        ]
        for fields, has_button, button, notice in cases:
            with self.subTest(fields=fields):
                # Arrange
                route = Route.objects.create(name='Loop', **fields)

                # Act
                response = self.client.get(self._url('route_edit', route))

                # Assert
                self.assertEqual(self._url('route_archive', route) in response.content.decode(), has_button)
                for text in filter(None, (button, notice)):
                    self.assertContains(response, text)

    def test_lists_mark_archived_records_and_have_pages(self):
        # Arrange
        Route.objects.bulk_create(Route(name=f'Route {number:02}', archived=True) for number in range(51))
        Program.objects.create(name='Old Program', archived=True)

        # Act
        first = self.client.get(self._url('route_list'), {'show': 'archived'})
        second = self.client.get(self._url('route_list'), {'show': 'archived', 'page': 2})

        # Assert
        self.assertContains(first, '>Archived</span>', count=50)
        self.assertContains(first, 'page=2')
        self.assertContains(second, 'Route 50')
        self.assertContains(self.client.get(self._url('program_list')), '>Archived</span>', count=1)

    def test_opening_the_address_changes_nothing(self):
        # Act
        response = self.client.get(self._url('program_archive', self.program), {'archived': 'yes'})

        # Assert
        self.assertRedirects(response, self._url('program_edit', self.program))
        self.assertFalse(Program.objects.get().archived)

    def test_lists_sort_by_every_offered_column(self):
        # Arrange
        Route.objects.update(elevation_gain=100)
        Route.objects.create(name='Alpine Climb', distance=90, elevation_gain=800)
        Program.objects.create(name='Autumn Tours', emoji='🍂')
        SpeedRange.objects.create(lower_limit=10)
        for number in range(2):
            Announcement.objects.create(
                title=f'Notice {number}', text='x', begin_at=self.now, end_at=self.now + timedelta(days=number))

        for kind in ('route', 'announcement', 'program', 'speed_range'):
            url = self._url(f'{kind}_list')
            for column in [column.name for column in self.client.get(url).context['table'].columns if column.orderable]:
                with self.subTest(kind=kind, column=column):
                    # Act
                    ascending, descending = (
                        [row.record.pk for row in self.client.get(url, {'sort': sort}).context['table'].rows]
                        for sort in (column, f'-{column}'))

                    # Assert
                    self.assertEqual(len(ascending), 2)
                    self.assertEqual(ascending, descending[::-1])

    def test_missing_route_measurements_show_a_dash(self):
        # Arrange
        Route.objects.update(distance=None, elevation_gain=None)

        # Act
        row = self.client.get(self._url('route_list')).context['table'].rows[0]

        # Assert
        self.assertEqual((row.get_cell('distance'), row.get_cell('elevation_gain')), ('—', '—'))

    def test_routes_without_measurements_sort_last(self):
        # Arrange
        Route.objects.all().delete()
        for name, value in (('Unknown', None), ('Short', 20), ('Long', 90)):
            Route.objects.create(name=name, distance=value, elevation_gain=value)
        cases = [
            ('distance', ['Short', 'Long', 'Unknown']),
            ('-distance', ['Long', 'Short', 'Unknown']),
            ('elevation_gain', ['Short', 'Long', 'Unknown']),
            ('-elevation_gain', ['Long', 'Short', 'Unknown']),
        ]
        for sort, expected in cases:
            with self.subTest(sort=sort):
                # Act
                table = self.client.get(self._url('route_list'), {'sort': sort}).context['table']

                # Assert
                self.assertEqual([row.record.name for row in table.rows], expected)

    def test_lists_show_what_is_special_about_a_record(self):
        # Arrange
        Route.objects.create(name='Gone', deleted=True)
        Program.objects.update(description='Every Sunday', emoji='🚴')

        # Act
        routes = self.client.get(self._url('route_list'), {'show': 'archived'})
        programs = self.client.get(self._url('program_list'))

        # Assert
        self.assertContains(routes, '>Gone from Ride with GPS</span>')
        self.assertContains(programs, 'Every Sunday')
        self.assertContains(programs, '>🚴 Sunday Rides</a>')

    def test_empty_lists_say_so(self):
        # Act & Assert
        self.assertContains(self.client.get(self._url('announcement_list')), 'There are no announcements yet.')

    def test_routes_are_searched_and_archived_ones_hidden(self):
        # Arrange
        Route.objects.create(name='Old Loop', archived=True)
        url = self._url('route_list')

        # Act & Assert
        self.assertNotContains(self.client.get(url), 'Old Loop')
        self.assertContains(self.client.get(url, {'show': 'archived'}), 'Old Loop')
        self.assertContains(self.client.get(url, {'q': 'nothing'}), 'No routes match your filters.')
        self.assertContains(self.client.get(url, {'show': 'nonsense', 'page': 'x'}), 'River Loop')


class DeleteRecordTests(BaseSharedRecordTestCase):
    def test_delete_is_offered_for_unused_records(self):
        # Arrange
        announcement = Announcement.objects.create(
            title='Hi', text='x', begin_at=self.now, end_at=self.now + timedelta(days=1))

        for kind, record in (('speed_range', self.speed_range), ('announcement', announcement)):
            with self.subTest(kind=kind):
                # Act & Assert
                self.assertContains(
                    self.client.get(self._url(f'{kind}_edit', record)), self._url(f'{kind}_delete', record))

    def test_unused_speed_range_is_deleted_after_confirming(self):
        # Act
        page = self.client.get(self._url('speed_range_delete', self.speed_range))
        still_there = SpeedRange.objects.exists()
        response = self.client.post(self._url('speed_range_delete', self.speed_range), follow=True)

        # Assert
        self.assertContains(page, "can't be undone")
        self.assertTrue(still_there)
        self.assertContains(response, '20-24 km/h is deleted.')
        self.assertFalse(SpeedRange.objects.exists())
        self.assertEqual(AuditEvent.objects.get().details, {'name': '20-24 km/h'})

    def test_speed_range_in_use_stays(self):
        # Arrange
        self._create_ride(self._create_event())

        # Act
        edit_page = self.client.get(self._url('speed_range_edit', self.speed_range))
        page = self.client.get(self._url('speed_range_delete', self.speed_range))
        response = self.client.post(self._url('speed_range_delete', self.speed_range), follow=True)

        # Assert
        self.assertNotContains(edit_page, self._url('speed_range_delete', self.speed_range))
        self.assertEqual(page.status_code, 404)
        self.assertContains(response, 'in use')
        self.assertTrue(SpeedRange.objects.exists())


class AnnouncementTests(BaseSharedRecordTestCase):
    def test_preview_shows_the_result_without_saving(self):
        # Act
        response = self.client.post(self._url('announcement_create'), self._announcement_data(
            text='<p>Use the <strong>other</strong> bridge</p><script>alert(1)</script>', preview='yes'))

        # Assert
        self.assertContains(response, "It isn't saved yet.")
        self.assertContains(response, 'announcement-warning')
        self.assertContains(response, '<strong>other</strong> bridge')
        self.assertNotContains(response, '<script>alert(1)')
        self.assertFalse(Announcement.objects.exists())

    def test_mistakes_are_shown_instead_of_a_preview(self):
        # Act
        response = self.client.post(self._url('announcement_create'), self._announcement_data(title='', preview='yes'))

        # Assert
        self.assertIn('title', response.context['form'].errors)
        self.assertNotContains(response, "It isn't saved yet.")

    def test_preview_of_a_change_keeps_the_saved_version(self):
        # Arrange
        self.client.post(self._url('announcement_create'), self._announcement_data())
        announcement = Announcement.objects.get()

        # Act
        response = self.client.post(
            self._url('announcement_edit', announcement), self._announcement_data(title='Changed', preview='yes'))

        # Assert
        self.assertContains(response, 'Changed')
        self.assertEqual(Announcement.objects.get().title, 'Bridge closed')

    def test_saved_announcement_is_shown_to_riders_without_scripts(self):
        # Arrange
        self.client.post(self._url('announcement_create'), self._announcement_data(
            text='<p>Mind the gap</p><script>alert(1)</script>'))
        self.client.logout()

        # Act
        response = self.client.get(reverse('active_announcements'))

        # Assert
        self.assertContains(response, 'Mind the gap')
        self.assertNotContains(response, '<script')

    def test_list_says_which_ones_are_showing(self):
        # Arrange
        for title, begin, end in (('Now', -1, 1), ('Later', 1, 2), ('Earlier', -3, -2)):
            Announcement.objects.create(
                title=title, text='x', begin_at=self.now + timedelta(days=begin), end_at=self.now + timedelta(days=end))

        # Act
        response = self.client.get(self._url('announcement_list'))

        # Assert
        for label in ('Showing now', 'Planned', 'Over'):
            with self.subTest(label=label):
                self.assertContains(response, f'>{label}</span>', count=1)
        self.assertEqual([row.record.title for row in response.context['table'].rows], ['Later', 'Now', 'Earlier'])

    def test_announcement_is_deleted(self):
        # Arrange
        self.client.post(self._url('announcement_create'), self._announcement_data())

        # Act
        self.client.post(self._url('announcement_delete', Announcement.objects.get()))

        # Assert
        self.assertFalse(Announcement.objects.exists())

    def test_public_page_escapes_titles_and_separates_announcements(self):
        # Arrange
        for title in ('<b>First</b>', 'Second'):
            Announcement.objects.create(
                title=title, text='x', begin_at=self.now - timedelta(days=1), end_at=self.now + timedelta(days=1))
        self.client.logout()

        # Act
        response = self.client.get(reverse('active_announcements'))

        # Assert
        self.assertContains(response, '&lt;b&gt;First&lt;/b&gt;')
        self.assertContains(response, 'announcement-info mb-3"', count=1)
        self.assertContains(response, 'announcement-info"', count=1)
