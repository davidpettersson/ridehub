from django.contrib.admin.sites import site
from django.contrib.auth.models import User
from django.core import mail
from django.core.signing import TimestampSigner
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from backoffice.models import Event, Program, Registration, Ride, Route
from backoffice.services.registration_alert_service import RegistrationAlertService
from backoffice.services.registration_service import VERIFICATION_TOKEN_SALT, RegistrationService
from backoffice.services.reviews_service import ReviewsService
from backoffice.tests.access import allow_managing_registrations

EVENT_PAGES = (
    'event_detail', 'riders_list', 'event_emergency_contacts', 'event_registrations_print', 'event_emails',
    'event_forecasts', 'registration_create', 'registration_submitted', 'membership_number_capture',
    'event_registrations_manage', 'staff_registration_add',
)
MISSING_ID = 999999


class ArchivedEventTestCase(TestCase):
    def setUp(self):
        self.program = Program.objects.create(name='Rides')
        self.event = self._create_event(timezone.now() + timezone.timedelta(hours=5))
        self.leader = User.objects.create(username='leader@example.com', email='leader@example.com')
        self.member = User.objects.create(username='member@example.com', email='member@example.com')
        self.staff = User.objects.create(username='staff@example.com', email='staff@example.com', is_staff=True)
        allow_managing_registrations(self.staff)
        self.registration = self._create_registration(self.event, self.leader)

    def _create_event(self, starts_at) -> Event:
        event = Event.objects.create(
            name='Hidden Ride',
            program=self.program,
            starts_at=starts_at,
            ends_at=starts_at + timezone.timedelta(hours=2),
            registration_closes_at=starts_at,
            requires_membership=False,
        )
        self.ride = Ride.objects.create(event=event, route=Route.objects.create(name='Loop'), ordering=1)
        return event

    def _create_registration(self, event, user, confirmed=True) -> Registration:
        registration = Registration.objects.create(
            event=event, user=user, name='Lee Leader', first_name='Lee', last_name='Leader', email=user.email,
            ride_leader_preference=Registration.RideLeaderPreference.YES,
        )
        registration.confirm() if confirmed else registration.hold_for_verification()
        registration.save()
        return registration

    def _archive(self, event):
        event.cancel()
        event.archive()
        event.save()

    def test_every_event_page_answers_as_if_the_event_never_existed(self):
        # Arrange
        self._archive(self.event)

        for user in (None, self.member, self.leader, self.staff):
            self.client.logout()
            if user:
                self.client.force_login(user)

            for page in EVENT_PAGES:
                with self.subTest(user=user, page=page):
                    # Act
                    archived = self.client.get(reverse(page, args=[self.event.id]), HTTP_HX_REQUEST='true')
                    missing = self.client.get(reverse(page, args=[MISSING_ID]), HTTP_HX_REQUEST='true')

                    # Assert
                    self.assertIn(archived.status_code, (302, 403, 404))
                    self.assertEqual(archived.status_code, missing.status_code)
                    self.assertNotIn('Hidden Ride', archived.content.decode())
                    self.assertNotIn('leader@example.com', archived.content.decode())

    def test_ride_leaders_and_staff_get_not_found_for_rider_data(self):
        # Arrange
        self._archive(self.event)

        for user in (self.leader, self.staff):
            self.client.force_login(user)
            for page in ('riders_list', 'event_emergency_contacts', 'event_registrations_print', 'event_emails'):
                with self.subTest(user=user, page=page):
                    # Act
                    response = self.client.get(reverse(page, args=[self.event.id]), HTTP_HX_REQUEST='true')

                    # Assert
                    self.assertEqual(response.status_code, 404)

    def test_staff_registration_pages_are_not_found(self):
        # Arrange
        self._archive(self.event)
        self.client.force_login(self.staff)

        for page in ('staff_registration_edit', 'staff_registration_withdraw'):
            with self.subTest(page=page):
                # Act
                response = self.client.post(reverse(page, args=[self.event.id, self.registration.id]))

                # Assert
                self.assertEqual(response.status_code, 404)

    def test_members_registration_and_ride_options_are_not_found(self):
        # Arrange
        self._archive(self.event)
        self.client.force_login(self.leader)
        urls = [
            reverse('registration_edit', args=[self.registration.id]),
            reverse('registration_withdraw', args=[self.registration.id]),
            reverse('get_speed_ranges', args=[self.ride.id]),
        ]

        for url in urls:
            with self.subTest(url=url):
                # Act
                response = self.client.get(url)

                # Assert
                self.assertEqual(response.status_code, 404)

    def test_verification_link_neither_confirms_nor_resends(self):
        # Arrange
        registration = self._create_registration(self.event, self.member, confirmed=False)
        self._archive(self.event)
        token = TimestampSigner(salt=VERIFICATION_TOKEN_SALT).sign(str(registration.id))
        mail.outbox = []

        # Act
        response = self.client.get(reverse('registration_verify'), {'token': token})

        # Assert
        self.assertEqual(Registration.objects.get(pk=registration.pk).state, Registration.STATE_UNVERIFIED)
        self.assertEqual(mail.outbox, [])
        self.assertNotContains(response, 'Hidden Ride')
        self.assertNotIn('_auth_user_id', self.client.session)

    @override_settings(REGISTRATION_ALERT_EMAILS=['staff@example.com'])
    def test_unconfirmed_registrations_do_not_trigger_an_alert(self):
        # Arrange
        registration = self._create_registration(self.event, self.member, confirmed=False)
        Registration.objects.filter(pk=registration.pk).update(
            submitted_at=timezone.now() - timezone.timedelta(hours=2))
        before = RegistrationAlertService().alert_unconfirmed_registrations()
        self._archive(self.event)

        # Act
        after = RegistrationAlertService().alert_unconfirmed_registrations()

        # Assert
        self.assertEqual((before, after), (1, 0))

    def test_past_event_leaves_history_and_counts(self):
        # Arrange
        past_event = self._create_event(timezone.now() - timezone.timedelta(days=3))
        self._create_registration(past_event, self.member)
        service = RegistrationService()
        before = service.fetch_past_registrations(self.member).count()
        self._archive(past_event)

        # Act
        after = service.fetch_past_registrations(self.member).count()

        # Assert
        self.assertEqual((before, after), (1, 0))
        self.assertEqual(service.fetch_ride_counts([self.member.id]), {})
        self.assertEqual(service.fetch_user_statistics(self.member), {
            'total_events_attended': 0,
            'times_as_ride_leader': 0,
        })

    def test_yearly_review_excludes_registrations(self):
        # Arrange
        event = self._create_event(timezone.datetime(2025, 6, 1, 14, tzinfo=timezone.get_current_timezone()))
        self._create_registration(event, self.member)
        before = ReviewsService().fetch_2025_statistics()['total_registrations']
        self._archive(event)

        # Act
        after = ReviewsService().fetch_2025_statistics()['total_registrations']

        # Assert
        self.assertEqual((before, after), (1, 0))

    def test_admin_keeps_the_event_without_public_links(self):
        # Arrange
        self._archive(self.event)

        # Act
        links = site.get_model_admin(Event).links(self.event)

        # Assert
        self.assertTrue(Event.objects.filter(pk=self.event.pk).exists())
        self.assertNotIn('href', links)
