import threading
from datetime import timedelta

from django.contrib.auth.models import User
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.signing import TimestampSigner
from django.db import connections
from django.test import TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone
from django_fsm import TransitionNotAllowed

from backoffice.models import Event, EventNotification, Program, Registration, Ride, Route, SpeedRange
from backoffice.services.event_service import EventService
from backoffice.services.registration_service import (
    VERIFICATION_TOKEN_SALT, RegistrationDetail, RegistrationResult, RegistrationService,
)
from backoffice.services.ride_service import RideService
from backoffice.services.shared_record_service import SharedRecordService
from backoffice.services.user_service import UserDetail

ROUNDS = 5


@skipUnlessDBFeature('has_select_for_update')
class SimultaneousChangesTests(TransactionTestCase):
    def setUp(self):
        self.program = Program.objects.create(name='Sunday Rides')
        self.staff = User.objects.create_user(username='staff', is_staff=True)
        self.riders = [
            User.objects.create_user(username=f'rider{number}', email=f'rider{number}@example.com')
            for number in range(4)
        ]
        self.service = RegistrationService()

    def _create_event(self, **fields):
        starts_at = timezone.now() + timedelta(days=9)
        return Event.objects.create(**{
            'program': self.program, 'name': 'Sunday Ride', 'starts_at': starts_at,
            'registration_closes_at': starts_at, 'ride_leaders_wanted': True,
            'requires_emergency_contact': False, 'requires_membership': False, **fields})

    def _create_registration(self, event, rider, state=Registration.STATE_CONFIRMED):
        registration = Registration.objects.create(
            event=event, user=rider, name='Rider Example', first_name='Rider', last_name='Example',
            email=rider.email, phone='+16135550100', state=state)
        return registration

    def _detail(self, ride_leader_preference='n', ride=None, speed_range=None):
        return RegistrationDetail(
            ride=ride, ride_leader_preference=ride_leader_preference, speed_range_preference=speed_range,
            emergency_contact_name='', emergency_contact_phone='')

    def _register(self, event, rider, **detail):
        user_detail = UserDetail(
            first_name='Rider', last_name='Example', email=rider.email, phone='+16135550100')
        return self.service.register(user_detail, self._detail(**detail), event, acting_user=rider)

    def _run_together(self, *actions):
        barrier = threading.Barrier(len(actions), timeout=20)
        results = [None] * len(actions)

        def run(index, action):
            try:
                barrier.wait()
                results[index] = action()
            except Exception as error:
                results[index] = error
            finally:
                connections.close_all()

        threads = [threading.Thread(target=run, args=item) for item in enumerate(actions)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        return results

    def test_an_event_takes_no_more_riders_than_its_limit(self):
        for number in range(ROUNDS):
            with self.subTest(round=number):
                # Arrange
                event = self._create_event(registration_limit=2)

                # Act
                results = self._run_together(*[
                    lambda rider=rider: self._register(event, rider) for rider in self.riders])

                # Assert
                self.assertCountEqual(
                    results, [RegistrationResult.CONFIRMED] * 2 + [RegistrationResult.UNAVAILABLE] * 2)
                self.assertEqual(event.registration_count, 2)

    def test_submitting_twice_registers_once(self):
        for number in range(ROUNDS):
            with self.subTest(round=number):
                # Arrange
                event = self._create_event()

                # Act
                results = self._run_together(*[lambda: self._register(event, self.riders[0])] * 3)

                # Assert
                self.assertCountEqual(
                    results, [RegistrationResult.CONFIRMED] + [RegistrationResult.DUPLICATE] * 2)
                self.assertEqual(event.registration_set.count(), 1)

    def test_a_new_rider_who_submits_twice_gets_one_account(self):
        for number in range(ROUNDS):
            with self.subTest(round=number):
                # Arrange
                event = self._create_event()
                user_detail = UserDetail(
                    first_name='New', last_name='Rider', email=f'new{number}@example.com', phone='+16135550100')

                # Act
                results = self._run_together(*[
                    lambda: RegistrationService().register(user_detail, self._detail(), event)] * 3)

                # Assert
                self.assertCountEqual(
                    results, [RegistrationResult.VERIFICATION_REQUIRED] + [RegistrationResult.DUPLICATE] * 2)
                self.assertEqual(User.objects.filter(email=user_detail.email).count(), 1)
                self.assertEqual(event.registration_set.count(), 1)

    def test_links_followed_together_do_not_exceed_the_limit(self):
        for number in range(ROUNDS):
            with self.subTest(round=number):
                # Arrange
                event = self._create_event(registration_limit=2)
                signer = TimestampSigner(salt=VERIFICATION_TOKEN_SALT)
                tokens = [
                    signer.sign(str(self._create_registration(event, rider, Registration.STATE_UNVERIFIED).id))
                    for rider in self.riders]

                # Act
                results = self._run_together(*[
                    lambda token=token: RegistrationService().verify_registration(token)[1] for token in tokens])

                # Assert
                self.assertCountEqual(results, [None, None, 'full', 'full'])
                self.assertEqual(event.registration_count, 2)

    def test_a_link_followed_while_staff_add_the_rider_confirms_once(self):
        for number in range(ROUNDS):
            with self.subTest(round=number):
                # Arrange
                mail.outbox.clear()
                event = self._create_event()
                rider = self.riders[0]
                pending = self._create_registration(event, rider, Registration.STATE_UNVERIFIED)
                token = TimestampSigner(salt=VERIFICATION_TOKEN_SALT).sign(str(pending.id))
                user_detail = UserDetail(
                    first_name='Rider', last_name='Example', email=rider.email, phone='+16135550100')

                # Act
                added, (_, error) = self._run_together(
                    lambda: RegistrationService().staff_register(user_detail, self._detail(), event, self.staff),
                    lambda: RegistrationService().verify_registration(token))

                # Assert
                self.assertEqual(added is None, error is None)
                self.assertEqual(
                    list(event.registration_set.values_list('id', 'state')),
                    [(pending.id, Registration.STATE_CONFIRMED)])
                self.assertEqual(len(mail.outbox), 1)

    def test_a_withdrawal_wins_from_a_simultaneous_edit(self):
        for number in range(ROUNDS):
            with self.subTest(round=number):
                # Arrange
                mail.outbox.clear()
                registration = self._create_registration(self._create_event(), self.riders[0])
                copies = [Registration.objects.select_related('event').get(pk=registration.pk) for _ in range(3)]

                # Act
                self._run_together(
                    lambda: self.service.withdraw_registration(copies[0], self.riders[0]),
                    lambda: self.service.staff_withdraw(copies[1], self.staff),
                    lambda: self.service.edit_registration(copies[2], self.riders[0], self._detail('y')),
                )

                # Assert
                self.assertEqual(
                    Registration.objects.get(pk=registration.pk).state, Registration.STATE_WITHDRAWN)
                self.assertEqual(len(mail.outbox), 1)

    def test_everyone_registered_hears_about_a_simultaneous_cancellation(self):
        for number in range(ROUNDS):
            with self.subTest(round=number):
                # Arrange
                event = self._create_event()

                # Act
                results = self._run_together(
                    lambda: EventService().cancel_event(Event.objects.get(pk=event.pk), 'Storm', self.staff),
                    lambda: EventService().cancel_event(Event.objects.get(pk=event.pk), 'Storm', self.staff),
                    *[lambda rider=rider: self._register(event, rider) for rider in self.riders])

                # Assert
                self.assertEqual(sum(isinstance(result, TransitionNotAllowed) for result in results), 1)
                self.assertEqual(
                    set(EventNotification.objects.filter(registration__event=event).values_list(
                        'registration_id', flat=True)),
                    set(event.registration_set.values_list('id', flat=True)))

    def test_nobody_registers_for_a_ride_that_is_removed(self):
        for number in range(ROUNDS):
            with self.subTest(round=number):
                # Arrange
                event = self._create_event()
                speed_range = SpeedRange.objects.first() or SpeedRange.objects.create(lower_limit=20)
                route = Route.objects.create(name='River Loop')
                ride, _ = (Ride.objects.create(event=event, name=name, route=route) for name in 'AB')
                ride.speed_ranges.add(speed_range)

                # Act
                _, result = self._run_together(
                    lambda: RideService().remove_ride(Ride.objects.get(pk=ride.pk), self.staff),
                    lambda: self._register(event, self.riders[0], ride=ride, speed_range=speed_range))

                # Assert
                registered = event.registration_set.filter(ride=ride).exists()
                self.assertEqual(registered, result == RegistrationResult.CONFIRMED)
                self.assertEqual(Ride.objects.filter(pk=ride.pk, deleted=True).exists(), registered)

    def test_the_same_speed_range_is_added_once(self):
        # Arrange
        SpeedRange.objects.create(lower_limit=1)

        for lower_limit in range(20, 20 + ROUNDS):
            with self.subTest(lower_limit=lower_limit):
                # Act
                results = self._run_together(*[
                    lambda: SharedRecordService().create(SpeedRange(lower_limit=lower_limit), self.staff)] * 3)

                # Assert
                self.assertEqual(sum(isinstance(result, ValidationError) for result in results), 2)
                self.assertEqual(SpeedRange.objects.filter(lower_limit=lower_limit).count(), 1)
