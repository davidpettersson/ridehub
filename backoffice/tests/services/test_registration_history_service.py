from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.services import AuditService
from backoffice.models import Event, Program, Registration, Ride, Route, SpeedRange
from backoffice.services.registration_history_service import RegistrationHistoryService
from backoffice.services.registration_service import RegistrationDetail, RegistrationResult, RegistrationService
from backoffice.services.user_service import UserDetail


class RegistrationHistoryServiceTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.event = Event.objects.create(
            name='Sunday Ride', program=Program.objects.create(name='Program'),
            starts_at=now + timedelta(days=7), registration_closes_at=now + timedelta(days=6),
            requires_emergency_contact=False, requires_membership=False, ride_leaders_wanted=True,
        )
        route = Route.objects.create(name='Route')
        self.ride = Ride.objects.create(event=self.event, route=route, name='Long', ordering=1)
        self.other_ride = Ride.objects.create(event=self.event, route=route, name='Short', ordering=2)
        self.speed_range = SpeedRange.objects.create(lower_limit=25, upper_limit=30)
        for ride in (self.ride, self.other_ride):
            ride.speed_ranges.add(self.speed_range)
        self.rider = User.objects.create_user('rider', 'rider@example.com', first_name='Rae', last_name='Rider')
        self.staff = User.objects.create_user('staff', 'staff@example.com', first_name='Sam', last_name='Staff',
                                              is_staff=True)
        self.registration = Registration.objects.create(
            event=self.event, user=self.rider, name='Rae Rider', first_name='Rae', last_name='Rider',
            email='rider@example.com', phone='+16135550100', ride=self.ride,
            speed_range_preference=self.speed_range,
            ride_leader_preference=Registration.RideLeaderPreference.NO,
        )
        self.registration.confirm()
        self.registration.save()

    def _history(self):
        registration = Registration.objects.get(pk=self.registration.pk)
        return [(entry.description, entry.actor)
                for entry in RegistrationHistoryService().fetch_history(registration)]

    def test_a_new_registration_shows_signing_up_and_confirming(self):
        # Act
        history = self._history()

        # Assert
        self.assertEqual(history, [('Confirmed', None), ('Signed up', None)])

    def test_an_unverified_registration_is_not_shown_as_confirmed(self):
        # Arrange
        Registration.objects.filter(pk=self.registration.pk).update(confirmed_at=None)

        # Act
        history = self._history()

        # Assert
        self.assertEqual(history, [('Signed up', None)])

    def test_a_registration_added_by_staff_names_the_staff_member(self):
        # Arrange
        AuditService().log(self.staff, 'staff_registered', target=self.registration)

        # Act
        history = self._history()

        # Assert
        self.assertEqual(history, [('Added by staff', self.staff)])

    def test_changes_show_the_old_and_new_choice_and_who_made_them(self):
        # Arrange
        service = RegistrationService()
        service.staff_update_registration(self.registration, self.staff, ride=self.other_ride)
        service.staff_update_registration(
            Registration.objects.get(pk=self.registration.pk), self.staff,
            ride=self.ride, ride_leader_preference=Registration.RideLeaderPreference.YES)

        # Act
        history = self._history()

        # Assert
        self.assertEqual(history[:2], [
            ('Changed ride from “Short” to “Long”, ride leader from no to yes', self.staff),
            ('Changed ride from “Long” to “Short”', self.staff),
        ])

    def test_contact_details_are_named_without_their_values(self):
        # Arrange
        RegistrationService().staff_update_registration(
            self.registration, self.staff, email='new@example.com', phone='+16135550199',
            emergency_contact_name='Eve Emergency', emergency_contact_phone='+16135550188')

        # Act
        description, actor = self._history()[0]

        # Assert
        self.assertEqual(description, 'Changed email, phone, emergency contact name, emergency contact phone')
        self.assertEqual(actor, self.staff)

    def test_a_cleared_choice_is_shown_as_none(self):
        # Arrange
        RegistrationService()._create_snapshot(self.registration, None, ['speed_range_preference'])
        Registration.objects.filter(pk=self.registration.pk).update(speed_range_preference=None)

        # Act
        description, actor = self._history()[0]

        # Assert
        self.assertEqual(description, f'Changed speed range from “{self.speed_range}” to none')
        self.assertIsNone(actor)

    def test_withdrawing_says_whether_the_rider_or_staff_did_it(self):
        for action, expected in (('registration_withdrawn', 'Withdrew'), ('staff_withdrew', 'Withdrawn by staff')):
            with self.subTest(action):
                # Arrange
                event = AuditService().log(self.staff, action, target=self.registration)

                # Act
                history = self._history()

                # Assert
                self.assertEqual(history[0], (expected, self.staff))
                event.delete()

    def test_an_old_withdrawal_without_an_audit_entry_is_still_shown(self):
        # Arrange
        self.registration.withdraw()
        self.registration.save()

        # Act
        history = self._history()

        # Assert
        self.assertEqual(history[0], ('Withdrawn', None))

    def test_other_registrations_are_left_out(self):
        # Arrange
        other = Registration.objects.create(
            event=self.event, name='Other', first_name='Other', last_name='Rider', email='other@example.com')
        AuditService().log(self.staff, 'staff_withdrew', target=other)
        AuditService().log(self.staff, 'staff_withdrew', target=self.event)

        # Act
        history = self._history()

        # Assert
        self.assertEqual(len(history), 2)

    def test_an_imported_registration_shows_when_the_rider_signed_up(self):
        # Arrange
        signed_up_at = timezone.now() - timedelta(days=900)
        Registration.objects.filter(pk=self.registration.pk).update(legacy=True, confirmed_at=signed_up_at)

        # Act
        entries = RegistrationHistoryService().fetch_history(Registration.objects.get(pk=self.registration.pk))

        # Assert
        self.assertEqual([(entry.description, entry.happened_at) for entry in entries], [('Signed up', signed_up_at)])

    def test_a_change_in_the_admin_is_credited_to_whoever_made_it(self):
        # Arrange
        RegistrationService().staff_update_registration(self.registration, self.staff, ride=self.other_ride)
        admin = User.objects.create_superuser('admin', 'admin@example.com', first_name='Ada', last_name='Admin')
        self.client.force_login(admin)

        # Act
        response = self.client.post(
            reverse('admin:backoffice_registration_change', args=[self.registration.pk]), {
                'user': self.rider.pk, 'event': self.event.pk, 'ride': self.ride.pk,
                'speed_range_preference': self.speed_range.pk, 'ride_leader_preference': 'n',
                'first_time_attendee': 'na', 'first_name': 'Raewyn', 'last_name': 'Rider',
                'email': 'rider@example.com', 'phone': '+16135550100',
            })

        # Assert
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._history()[:2], [
            ('Changed first name, ride from “Short” to “Long”', admin),
            ('Changed ride from “Long” to “Short”', self.staff),
        ])
        self.assertEqual(Registration.objects.get(pk=self.registration.pk).name, 'Raewyn Rider')

    def test_old_details_that_would_be_refused_today_can_be_corrected(self):
        # Arrange
        Registration.objects.filter(pk=self.registration.pk).update(first_name='', phone='12')

        # Act
        RegistrationService().staff_update_registration(
            Registration.objects.get(pk=self.registration.pk), self.staff,
            first_name='Rae', phone='+16135550100')

        # Assert
        self.assertEqual(self._history()[0], ('Changed first name, phone', self.staff))

    def test_a_pending_rider_who_signs_up_again_is_credited_for_the_change(self):
        # Arrange
        Registration.objects.filter(pk=self.registration.pk).update(
            state=Registration.STATE_UNVERIFIED, confirmed_at=None)
        RegistrationService().staff_update_registration(
            Registration.objects.get(pk=self.registration.pk), self.staff, ride=self.other_ride)

        # Act
        result = RegistrationService().register(
            UserDetail(first_name='Rae', last_name='Rider', email='rider@example.com', phone='+16135550100'),
            RegistrationDetail(ride=self.ride, ride_leader_preference='n', speed_range_preference=self.speed_range,
                               emergency_contact_name='', emergency_contact_phone=''),
            self.event, acting_user=self.rider)

        # Assert
        self.assertEqual(result, RegistrationResult.CONFIRMED)
        self.assertCountEqual(self._history(), [
            ('Confirmed', None),
            ('Changed ride from “Short” to “Long”', self.rider),
            ('Changed ride from “Long” to “Short”', self.staff),
            ('Signed up', None),
        ])

    def test_signing_in_to_confirm_the_same_answers_adds_no_change(self):
        # Arrange
        Registration.objects.filter(pk=self.registration.pk).update(state=Registration.STATE_UNVERIFIED)

        # Act
        RegistrationService().register(
            UserDetail(first_name='Rae', last_name='Rider', email='rider@example.com', phone='+16135550100'),
            RegistrationDetail(ride=self.ride, ride_leader_preference='n', speed_range_preference=self.speed_range,
                               emergency_contact_name='', emergency_contact_phone=''),
            self.event, acting_user=self.rider)

        # Assert
        self.assertFalse(self.registration.snapshots.exists())
