from django.urls import reverse

from audit.models import AuditEvent
from backoffice.models import Event, Registration
from backoffice.services.contact_access_service import ContactAccessService
from backoffice.services.registration_service import RegistrationService
from web.tests.views.test_registration_manage_views import BaseManageTestCase


class BaseContactsTestCase(BaseManageTestCase):
    def setUp(self):
        super().setUp()
        self.registration = self._create_confirmed_registration(self.regular_user, self.ride, self.speed_range)
        Registration.objects.filter(pk=self.registration.pk).update(
            emergency_contact_name='Eve Emergency', emergency_contact_phone='+16135550188')
        self.manage_url = reverse('event_registrations_manage', args=[self.event.id])
        self.history_url = reverse('staff_registration_history', args=[self.event.id, self.registration.id])
        self.client.force_login(self.staff_user)


class EmergencyContactsOnManagePageTests(BaseContactsTestCase):
    def test_contacts_are_hidden_when_the_page_opens(self):
        # Act
        response = self.client.get(self.manage_url)

        # Assert
        self.assertContains(response, 'Show emergency contacts')
        self.assertContains(response, '(hidden)', count=2)
        self.assertNotContains(response, 'Eve Emergency')
        self.assertNotContains(response, '555-0188')
        self.assertFalse(AuditEvent.objects.filter(action='emergency_contacts_revealed').exists())

    def test_showing_contacts_records_whose_were_shown(self):
        # Act
        response = self.client.post(self.manage_url)

        # Assert
        self.assertContains(response, 'Eve Emergency')
        self.assertContains(response, '555-0188')
        self.assertNotContains(response, 'Show emergency contacts')
        entry = AuditEvent.objects.get(action='emergency_contacts_revealed')
        self.assertEqual(entry.actor, self.staff_user)
        self.assertEqual(entry.target, self.event)
        self.assertEqual(entry.details, {
            'roles': ['staff'],
            'fields': ['emergency_contact_name', 'emergency_contact_phone'],
            'registration_ids': [self.registration.id],
        })

    def test_only_filtered_riders_are_shown_and_recorded(self):
        # Arrange
        other = self._create_confirmed_registration(self.staff_user, self.ride, self.speed_range)
        Registration.objects.filter(pk=other.pk).update(
            emergency_contact_name='Other Contact', emergency_contact_phone='+16135550177')

        # Act
        response = self.client.post(f'{self.manage_url}?search=regular')

        # Assert
        self.assertContains(response, 'Eve Emergency')
        self.assertNotContains(response, 'Other Contact')
        for action in ('emergency_contacts_revealed', 'registration_management_viewed'):
            entry = AuditEvent.objects.get(action=action)
            self.assertEqual(entry.details['registration_ids'], [self.registration.id])

    def test_opening_the_page_with_a_link_never_shows_contacts(self):
        # Act
        response = self.client.get(self.manage_url, {'emergency_contacts_shown': '1', 'sort': 'emergency_contact_name'})

        # Assert
        self.assertNotContains(response, 'Eve Emergency')
        self.assertFalse(response.context['table'].columns['emergency_contact_name'].orderable)
        self.assertFalse(response.context['table'].columns['emergency_contact_phone'].orderable)

    def test_shown_contacts_are_next_to_the_name_and_can_be_called(self):
        # Act
        response = self.client.post(self.manage_url)

        # Assert
        self.assertEqual(
            [column.name for column in response.context['table'].columns][:3],
            ['name', 'emergency_contact_name', 'emergency_contact_phone'])
        self.assertContains(response, 'href="tel:+16135550188"')
        self.assertContains(response, 'Emergency contacts are shown next to each name.')

    def test_a_contact_without_a_number_is_plain_text(self):
        # Arrange
        Registration.objects.update(emergency_contact_phone='n/a')

        # Act
        response = self.client.post(self.manage_url)

        # Assert
        self.assertContains(response, 'n/a')
        self.assertNotContains(response, 'href="tel:"')

    def test_phone_links_on_the_riders_page_use_a_dialable_number(self):
        # Arrange
        Registration.objects.update(emergency_contact_phone='(613) 555-0188')

        # Act
        response = self.client.get(reverse('event_registrations_print', args=[self.event.id]))

        # Assert
        self.assertContains(response, 'href="tel:+16135550188"')
        self.assertContains(response, 'href="tel:+16135550100"')

    def test_browsers_keep_no_copy_of_pages_with_contacts(self):
        # Arrange
        pages = [
            self.manage_url,
            reverse('staff_registration_edit', args=[self.event.id, self.registration.id]),
            reverse('riders_list', args=[self.event.id]),
            reverse('event_registrations_print', args=[self.event.id]),
        ]

        # Act & Assert
        for page in pages:
            with self.subTest(page):
                self.assertContains(self.client.get(page), 'hx-history="false"')
        self.assertContains(self.client.get(self.manage_url), '<form method="post" hx-boost="false">')

    def test_no_button_when_nobody_gave_a_contact(self):
        # Arrange
        Registration.objects.update(emergency_contact_name='', emergency_contact_phone='')

        # Act
        responses = [self.client.get(self.manage_url), self.client.post(self.manage_url)]

        # Assert
        for response in responses:
            self.assertNotContains(response, 'Show emergency contacts')
        self.assertFalse(AuditEvent.objects.filter(action='emergency_contacts_revealed').exists())

    def test_a_contact_with_only_a_phone_number_can_be_shown(self):
        # Arrange
        Registration.objects.update(emergency_contact_name='')

        # Act
        response = self.client.get(self.manage_url)

        # Assert
        self.assertContains(response, 'Show emergency contacts')

    def test_members_and_staff_without_the_permission_see_no_contacts(self):
        # Arrange
        self.staff_user.user_permissions.clear()

        for user in (self.regular_user, self.staff_user):
            with self.subTest(user.username):
                self.client.force_login(user)

                # Act
                response = self.client.post(self.manage_url)

                # Assert
                self.assertEqual(response.status_code, 403)
                self.assertNotIn('Eve Emergency', response.content.decode())
        self.assertFalse(AuditEvent.objects.exists())


class ContactAuditTests(BaseContactsTestCase):
    def test_opening_the_page_records_the_riders_listed(self):
        # Act
        self.client.get(self.manage_url)

        # Assert
        entry = AuditEvent.objects.get()
        self.assertEqual(entry.action, 'registration_management_viewed')
        self.assertEqual(entry.details['fields'], ['email', 'phone'])
        self.assertEqual(entry.details['registration_ids'], [self.registration.id])

    def test_opening_a_registration_for_editing_is_recorded(self):
        # Act
        response = self.client.get(
            reverse('staff_registration_edit', args=[self.event.id, self.registration.id]))

        # Assert
        self.assertEqual(response.status_code, 200)
        entry = AuditEvent.objects.get()
        self.assertEqual(entry.action, 'registration_opened')
        self.assertEqual(
            entry.details['fields'], ['email', 'phone', 'emergency_contact_name', 'emergency_contact_phone'])
        self.assertEqual(entry.details['registration_ids'], [self.registration.id])

    def test_staff_who_lead_a_ride_are_recorded_in_both_roles(self):
        # Arrange
        leader = self._create_confirmed_registration(self.staff_user, self.ride, self.speed_range)
        Registration.objects.filter(pk=leader.pk).update(
            ride_leader_preference=Registration.RideLeaderPreference.YES)

        # Act
        self.client.get(self.manage_url)

        # Assert
        self.assertTrue(ContactAccessService().is_ride_leader(self.event.id, self.staff_user))
        self.assertEqual(AuditEvent.objects.get().details['roles'], ['ride_leader', 'staff'])

    def test_only_confirmed_ride_leaders_of_the_event_count_as_ride_leaders(self):
        # Arrange
        Registration.objects.filter(pk=self.registration.pk).update(
            ride_leader_preference=Registration.RideLeaderPreference.YES)
        service = ContactAccessService()
        riders_url = reverse('event_registrations_print', args=[self.event.id])
        self.client.force_login(self.regular_user)
        allowed_while_confirmed = service.is_ride_leader(self.event.id, self.regular_user)

        for state in (Registration.STATE_WITHDRAWN, Registration.STATE_UNVERIFIED, Registration.STATE_SUBMITTED):
            with self.subTest(state):
                Registration.objects.filter(pk=self.registration.pk).update(state=state)

                # Act
                response = self.client.get(riders_url)

                # Assert
                self.assertTrue(allowed_while_confirmed)
                self.assertFalse(service.is_ride_leader(self.event.id, self.regular_user))
                self.assertEqual(response.status_code, 403)
        self.assertFalse(service.is_ride_leader(self.event.id + 1, self.regular_user))


class WithdrawnRidersTests(BaseContactsTestCase):
    def test_withdrawn_riders_are_listed_without_contact_details(self):
        # Arrange
        RegistrationService().staff_withdraw(self.registration, self.staff_user)

        # Act
        response = self.client.get(self.manage_url)

        # Assert
        self.assertContains(response, 'Withdrawn (1)')
        self.assertContains(response, 'Regular User')
        self.assertContains(response, self.history_url)
        self.assertNotContains(response, 'regular@example.com')

    def test_only_this_event_is_listed_with_the_latest_first(self):
        # Arrange
        self._create_confirmed_registration(self.staff_user, self.ride, self.speed_range)
        service = RegistrationService()
        for registration in Registration.objects.order_by('id'):
            service.staff_withdraw(registration, self.staff_user)
        other_event = Event.objects.create(
            name='Other', program=self.program, starts_at=self.event.starts_at,
            registration_closes_at=self.event.registration_closes_at)
        Registration.objects.create(
            event=other_event, name='Elsewhere', first_name='Else', last_name='Where', email='else@example.com',
            state=Registration.STATE_WITHDRAWN)

        # Act
        response = self.client.get(self.manage_url)

        # Assert
        self.assertEqual(
            [registration.name for registration in response.context['withdrawn']], ['Staff User', 'Regular User'])

    def test_each_rider_in_the_list_links_to_their_history(self):
        # Act
        response = self.client.get(self.manage_url)

        # Assert
        self.assertContains(response, f'href="{self.history_url}"', count=1)

    def test_no_section_when_nobody_withdrew(self):
        # Act
        response = self.client.get(self.manage_url)

        # Assert
        self.assertNotContains(response, 'Withdrawn (')


class RegistrationHistoryPageTests(BaseContactsTestCase):
    def test_history_shows_who_changed_what_without_contact_details(self):
        # Arrange
        RegistrationService().staff_update_registration(
            self.registration, self.staff_user, phone='+16135550199')

        # Act
        response = self.client.get(self.history_url)

        # Assert
        self.assertContains(response, 'Changed phone')
        self.assertContains(response, 'Staff User')
        self.assertContains(response, 'This registration is confirmed.')
        for hidden in ('555-0199', '555-0100', 'regular@example.com', 'staff@example.com', 'Eve Emergency'):
            self.assertNotContains(response, hidden)

    def test_names_are_escaped(self):
        # Arrange
        Registration.objects.filter(pk=self.registration.pk).update(name='<b>Rae</b>')

        # Act
        response = self.client.get(self.history_url)

        # Assert
        self.assertNotContains(response, '<b>Rae</b>')
        self.assertContains(response, '&lt;b&gt;Rae&lt;/b&gt;')

    def test_only_people_who_manage_registrations_can_open_it(self):
        # Arrange
        self.staff_user.user_permissions.clear()

        # Act & Assert
        for user in (self.regular_user, self.staff_user):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.history_url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.history_url).status_code, 302)

    def test_a_registration_from_another_event_is_not_found(self):
        # Arrange
        self.event.pk = None
        self.event.save()

        # Act
        response = self.client.get(
            reverse('staff_registration_history', args=[self.event.id, self.registration.id]))

        # Assert
        self.assertEqual(response.status_code, 404)

    def test_an_archived_event_is_not_found(self):
        # Arrange
        type(self.event).objects.filter(pk=self.event.pk).update(state=self.event.STATE_ARCHIVED)

        # Act
        response = self.client.get(self.history_url)

        # Assert
        self.assertEqual(response.status_code, 404)

    def test_events_with_registration_elsewhere_go_to_the_event_page(self):
        # Arrange
        type(self.event).objects.filter(pk=self.event.pk).update(external_registration_url='https://example.com')

        # Act
        response = self.client.get(self.history_url)

        # Assert
        self.assertRedirects(response, reverse('event_detail', args=[self.event.id]))
