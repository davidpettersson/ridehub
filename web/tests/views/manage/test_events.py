from datetime import datetime, timedelta

from django.urls import reverse
from django.utils import timezone

from audit.services import AuditService
from backoffice.models import Event, Program, Registration
from web.tests.views.manage.base import BaseManageTestCase


class ManageEventListTests(BaseManageTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('manage:event_list')

    def _names(self, **params):
        return [row.record.name for row in self.client.get(self.url, params).context['table'].paginated_rows]

    def _get_cells(self, column):
        table = self.client.get(self.url).context['table']
        return [row.get_cell(column) for row in table.paginated_rows]

    def test_index_leads_to_the_event_list(self):
        # Act & Assert
        self.assertRedirects(self.client.get(reverse('manage:index')), self.url)

    def test_shows_upcoming_events_in_every_visible_state(self):
        # Arrange
        for state in (Event.STATE_DRAFT, Event.STATE_ANNOUNCED, Event.STATE_LIVE, Event.STATE_CANCELLED):
            self._create_event(name=f'{state} ride', state=state)
        self._create_event(name='Last week', days=-7)
        self._create_event(name='Gone', state=Event.STATE_ARCHIVED)

        # Act
        names = self._names()

        # Assert
        self.assertCountEqual(names, ['draft ride', 'announced ride', 'live ride', 'cancelled ride'])

    def test_upcoming_events_come_soonest_first(self):
        # Arrange
        for days in (5, 2, 9):
            self._create_event(name=f'In {days} days', days=days)

        # Act & Assert
        self.assertEqual(self._names(), ['In 2 days', 'In 5 days', 'In 9 days'])

    def test_explains_how_riders_register(self):
        # Arrange
        cases = [
            ({}, 0, '0'),
            ({'registration_limit': 12}, 2, '2 of 12'),
            ({'registration_enabled': False}, 0, 'Off'),
            ({'registration_enabled': False}, 2, '2 · Off'),
            ({'external_registration_url': 'https://example.com/r'}, 0, 'External'),
            ({'external_registration_url': 'https://example.com/r'}, 2, '2 · External'),
        ]
        for fields, riders, expected in cases:
            with self.subTest(fields=fields, riders=riders):
                Registration.objects.all().delete()
                Event.objects.all().delete()
                event = self._create_event(**fields)
                for number in range(riders):
                    self._create_registration(event, number)

                # Act
                cells = self._get_cells('registered')

                # Assert
                self.assertEqual(cells, [expected])

    def test_says_when_there_is_nothing_to_show(self):
        # Act & Assert
        self.assertContains(self.client.get(self.url), 'There are no events here.')
        filtered = self.client.get(self.url, {'q': 'nothing'})
        self.assertContains(filtered, 'No events match your filters.')
        self.assertContains(filtered, '>Clear</a>')

    def test_past_events_come_newest_first(self):
        # Arrange
        self._create_event(name='Older', days=-9)
        self._create_event(name='Newer', days=-2)
        self._create_event(name='Upcoming')

        # Act & Assert
        self.assertEqual(self._names(period='past'), ['Newer', 'Older'])

    def test_filters_combine(self):
        # Arrange
        other_program = Program.objects.create(name='Tuesday Rides')
        self._create_event(name='Coffee ride', state=Event.STATE_DRAFT)
        self._create_event(name='Coffee ride live')
        self._create_event(name='Coffee elsewhere', state=Event.STATE_DRAFT, program=other_program)

        # Act
        names = self._names(q='coffee', state='draft', program=self.program.id)

        # Assert
        self.assertEqual(names, ['Coffee ride'])

    def test_search_matches_the_program_name(self):
        # Arrange
        self._create_event(name='Coffee ride')

        # Act & Assert
        self.assertEqual(self._names(q='sunday'), ['Coffee ride'])

    def test_unusable_filter_values_are_ignored(self):
        # Arrange
        self._create_event()

        # Act & Assert
        self.assertEqual(
            self._names(period='x', state='archived', program='999999', page='zzz'), ['Sunday Ride'])

    def test_counts_only_confirmed_riders(self):
        # Arrange
        event = self._create_event(registration_limit=12)
        self._create_ride(event)
        self._create_ride(event, name='Short Ride')
        self._create_registration(event, 1)
        self._create_registration(event, 2)
        self._create_registration(event, 3, state=Registration.STATE_WITHDRAWN)

        # Act
        registered, rides = self._get_cells('registered'), self._get_cells('rides')

        # Assert
        self.assertEqual(registered, ['2 of 12'])
        self.assertEqual(rides, [2])

    def test_every_column_sorts_both_ways(self):
        # Arrange
        other_program = Program.objects.create(name='Autumn Tours')
        first = self._create_event(name='A', days=5, program=other_program, state=Event.STATE_DRAFT)
        second = self._create_event(name='B', days=9)
        self._create_ride(second)
        self._create_registration(second)
        for column in ('name', 'starts_at', 'program', 'registered', 'rides', 'state'):
            with self.subTest(column=column):
                # Act
                ascending, descending = self._names(sort=column), self._names(sort=f'-{column}')

                # Assert
                self.assertEqual(ascending, [first.name, second.name])
                self.assertEqual(descending, [second.name, first.name])

    def test_sorting_starts_at_the_first_page_and_keeps_the_filters(self):
        # Arrange
        for number in range(30):
            self._create_event(name=f'Ride {number:02}', days=number + 1)

        # Act
        response = self.client.get(self.url, {'q': 'ride', 'sort': '-name', 'page': 2})

        # Assert
        self.assertEqual(
            [row.record.name for row in response.context['table'].paginated_rows],
            [f'Ride {number:02}' for number in range(4, -1, -1)])
        self.assertContains(response, 'href="?q=ride&amp;sort=name"')
        self.assertContains(response, '?q=ride&amp;sort=-name&amp;page=1">Previous</a>')
        self.assertContains(response, 'aria-sort=', count=1)
        self.assertRegex(response.content.decode(), r'<th class="[^"]*\bdesc\b[^"]*" scope="col" aria-sort="descending">')

    def test_filtering_keeps_the_sorting(self):
        # Arrange
        self._create_event()

        # Act & Assert
        self.assertContains(
            self.client.get(self.url, {'sort': '-name'}), '<input type="hidden" name="sort" value="-name">', html=True)
        self.assertNotContains(self.client.get(self.url), 'name="sort"')

    def test_page_size_cannot_be_changed(self):
        # Arrange
        for number in range(30):
            self._create_event(name=f'Ride {number:02}', days=number + 1)

        # Act & Assert
        for per_page in ('-5', '0', '1000000', 'x'):
            with self.subTest(per_page=per_page):
                self.assertEqual(len(self._names(per_page=per_page)), 25)

    def test_events_that_sort_the_same_appear_once_across_pages(self):
        # Arrange
        starts_at = self.now + timedelta(days=3)
        for number in range(30):
            self._create_event(name=f'Ride {number:02}')
        Event.objects.update(starts_at=starts_at)

        # Act & Assert
        for sort in ('program', '-program', 'state', '-registered'):
            with self.subTest(sort=sort):
                names = self._names(sort=sort) + self._names(sort=sort, page=2)
                self.assertEqual(sorted(names), [f'Ride {number:02}' for number in range(30)])

    def test_program_is_shown_with_its_emoji(self):
        # Arrange
        Program.objects.update(emoji='🚴')
        self._create_event()

        # Act & Assert
        self.assertEqual(self._get_cells('program'), ['🚴 Sunday Rides'])

    def test_unknown_sort_is_ignored(self):
        # Arrange
        self._create_event(name='Later', days=9)
        self._create_event(name='Sooner', days=2)

        # Act & Assert
        for sort in ('nonsense', 'program__id', '-', ''):
            with self.subTest(sort=sort):
                self.assertEqual(self._names(sort=sort), ['Sooner', 'Later'])

    def test_pages_keep_the_filters(self):
        # Arrange
        for number in range(30):
            self._create_event(name=f'Ride {number}', days=number + 1)

        # Act
        first = self.client.get(self.url, {'q': 'ride'})
        second = self.client.get(self.url, {'q': 'ride', 'page': 2})

        # Assert
        self.assertEqual(len(first.context['table'].paginated_rows), 25)
        self.assertContains(first, '?q=ride&amp;page=2')
        self.assertEqual(len(second.context['table'].paginated_rows), 5)
        self.assertContains(second, '?q=ride&amp;page=1">Previous</a>')
        self.assertNotContains(second, '>Next</a>')
        self.assertContains(first, 'aria-label="Pages"', count=1)
        self.assertNotContains(first, 'Table navigation')

    def test_number_of_queries_does_not_grow_with_events(self):
        # Arrange
        self._create_event()
        self.client.get(self.url)
        with self.assertNumQueries(10) as single:
            self.client.get(self.url)
        for number in range(10):
            event = self._create_event(name=f'Ride {number}')
            self._create_ride(event)
            self._create_registration(event, number)

        # Act & Assert
        with self.assertNumQueries(len(single)):
            self.client.get(self.url)

    def test_only_the_manage_link_is_highlighted(self):
        # Arrange
        event = self._create_event()

        # Act & Assert
        for url in (self.url, reverse('manage:event_detail', args=[event.id])):
            response = self.client.get(url)
            self.assertContains(response, 'nav-link-obc active">Manage')
            self.assertContains(response, 'nav-link-obc active', count=1)
        public_page = self.client.get(reverse('event_detail', args=[event.id]))
        self.assertContains(public_page, 'nav-link-obc active">Events')
        self.assertNotContains(public_page, 'nav-link-obc active">Manage')

    def test_only_volunteers_see_the_manage_link(self):
        # Arrange
        self.client.force_login(self.member)

        # Act & Assert
        self.assertNotContains(self.client.get(reverse('upcoming')), self.url.rsplit('/', 1)[0] + '/')

    def test_event_names_are_escaped(self):
        # Arrange
        self._create_event(name='<script>alert(1)</script>')

        # Act & Assert
        self.assertNotContains(self.client.get(self.url), '<script>alert(1)')


class ManageEventDetailTests(BaseManageTestCase):
    def _get(self, event):
        return self.client.get(reverse('manage:event_detail', args=[event.id]))

    def test_shows_the_event_with_its_rides(self):
        # Arrange
        event = self._create_event(registration_limit=20)
        self._create_ride(event)
        self._create_registration(event)

        # Act
        response = self._get(event)

        # Assert
        self.assertContains(response, 'Sunday Ride')
        self.assertContains(response, 'River Loop · 60 km')
        self.assertContains(response, '20-24 km/h')
        self.assertContains(response, '1 of 20')
        self.assertContains(response, reverse('event_registrations_manage', args=[event.id]))

    def test_does_not_show_who_registered(self):
        # Arrange
        event = self._create_event()
        self._create_registration(event)

        # Act
        response = self._get(event)

        # Assert
        self.assertNotContains(response, 'Number1')
        self.assertNotContains(response, 'rider1@example.com')

    def test_warns_about_rides_nobody_can_register_for(self):
        # Arrange
        event = self._create_event()
        self._create_ride(event, with_speed_range=False)

        # Act & Assert
        self.assertContains(self._get(event), 'No speed ranges')

    def test_shows_why_an_event_was_cancelled(self):
        # Arrange
        event = self._create_event(cancellation_reason='Freezing rain')
        event.cancel()
        event.save()

        # Act & Assert
        self.assertContains(self._get(event), 'Freezing rain')

    def test_external_registration_has_no_registrations_to_manage(self):
        # Arrange
        event = self._create_event(external_registration_url='https://example.com/register')

        # Act
        response = self._get(event)

        # Assert
        self.assertContains(response, 'Riders register on another website.')
        self.assertNotContains(response, 'Manage registrations')

    def test_archived_and_unknown_events_are_not_found(self):
        # Arrange
        archived = self._create_event(state=Event.STATE_ARCHIVED)

        # Act & Assert
        self.assertEqual(self._get(archived).status_code, 404)
        self.assertEqual(self.client.get(reverse('manage:event_detail', args=[999999])).status_code, 404)

    def test_shows_who_changed_what(self):
        # Arrange
        event = self._create_event()
        ride = self._create_ride(event)
        AuditService().log(self.volunteer, 'updated', target=event)
        AuditService().log(self.volunteer, 'created', target=ride)

        # Act
        response = self._get(event)

        # Assert
        self.assertContains(response, 'Vera Volunteer')
        self.assertContains(response, 'Created ride “Long Ride”')

    def test_multi_day_events_show_both_dates(self):
        # Arrange
        starts_at = timezone.make_aware(datetime(2031, 7, 5, 0, 0))
        event = self._create_event(all_day=True, starts_at=starts_at, ends_at=starts_at + timedelta(days=2))

        # Act & Assert
        self.assertContains(self._get(event), 'Sat, Jul 5, 2031 – Mon, Jul 7, 2031 · All day')

    def test_shows_registrations_after_registration_is_switched_off(self):
        # Arrange
        for fields, message, manageable in (
            ({'registration_enabled': False}, 'Registration is switched off.', True),
            ({'external_registration_url': 'https://example.com/r'}, 'Riders register on another website.', False),
        ):
            with self.subTest(fields=fields):
                event = self._create_event(**fields)
                empty = self._get(event)
                self._create_registration(event)

                # Act
                response = self._get(event)

                # Assert
                self.assertContains(empty, message)
                self.assertNotContains(empty, 'Manage registrations')
                self.assertContains(response, message)
                self.assertContains(response, '<dd>1</dd>')
                self.assertContains(response, 'Manage registrations', count=int(manageable))

    def test_riders_who_are_not_registered_are_counted_too(self):
        for state in (Registration.STATE_UNVERIFIED, Registration.STATE_WITHDRAWN):
            with self.subTest(state=state):
                # Arrange
                event = self._create_event(registration_enabled=False)
                self._create_registration(event, state=state)

                # Act & Assert
                self.assertContains(self._get(event), '<dd>1</dd>')

    def test_shows_registrations_by_state_and_closing_time(self):
        # Arrange
        event = self._create_event(registration_closes_at=None, external_registration_url='')
        for number, state in enumerate(['confirmed', 'unverified', 'unverified', *['withdrawn'] * 3]):
            self._create_registration(event, number, state=state)

        # Act
        response = self._get(event)

        # Assert
        for count in (1, 2, 3):
            self.assertContains(response, f'<dd>{count}</dd>')
        self.assertContains(response, 'When the event starts')

    def test_shows_the_schedule_before_and_reason_for_a_move(self):
        # Arrange
        event = self._create_event(
            rescheduled_at=self.now, reschedule_reason='Flooded path',
            previous_starts_at=timezone.make_aware(datetime(2031, 7, 5, 9, 30)))

        # Act
        response = self._get(event)

        # Assert
        self.assertContains(response, 'Was Sat, Jul 5, 2031 at 9:30 AM. Flooded path')

    def test_everything_people_type_is_escaped(self):
        # Arrange
        script = '<script>alert(1)</script>'
        self.program.name = self.route.name = script
        self.program.save()
        self.route.save()
        self.volunteer.first_name = script
        self.volunteer.save()
        event = self._create_event(
            name=script, location=script, state=Event.STATE_CANCELLED, cancellation_reason=script,
            cancelled_at=self.now, rescheduled_at=self.now, previous_starts_at=self.now, reschedule_reason=script)
        ride = self._create_ride(event, name=script)
        AuditService().log(self.volunteer, 'created', target=ride)

        # Act
        response = self._get(event)

        # Assert
        self.assertNotContains(response, script)
        self.assertContains(response, '&lt;script&gt;alert(1)&lt;/script&gt;')

    def test_number_of_queries_does_not_grow_with_rides_and_changes(self):
        # Arrange
        event = self._create_event()
        self._create_ride(event)
        AuditService().log(self.volunteer, 'created', target=event)
        self._get(event)
        with self.assertNumQueries(17) as single:
            self._get(event)
        for number in range(5):
            ride = self._create_ride(event, name=f'Ride {number}')
            AuditService().log(self.volunteer, 'created', target=ride)

        # Act & Assert
        with self.assertNumQueries(len(single)):
            self._get(event)
