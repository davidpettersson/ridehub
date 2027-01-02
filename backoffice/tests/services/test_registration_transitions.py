from dataclasses import dataclass, replace
from itertools import product

from django.test import SimpleTestCase

from backoffice.models import Event, Registration
from backoffice.services.registration_transitions import (
    EventState, RegistrationEmail, RegistrationResult, RegistrationState, StaffAddResult, Transition,
    VerificationResult, WithdrawalResult, add_by_staff, find_edit_refusal, follow_link, sign_up, withdraw,
    withdraw_by_staff,
)

SUBMITTED = RegistrationState.SUBMITTED
UNVERIFIED = RegistrationState.UNVERIFIED
CONFIRMED = RegistrationState.CONFIRMED
WITHDRAWN = RegistrationState.WITHDRAWN
STATES = [None, *RegistrationState]


@dataclass(frozen=True)
class EventStub:
    state: EventState = EventState.LIVE
    registration_enabled: bool = True
    registration_open: bool = True
    external_registration_url: str = ''
    has_capacity_available: bool = True
    has_started: bool = False


OPEN = EventStub()
FULL = replace(OPEN, has_capacity_available=False)
CLOSED = replace(OPEN, registration_open=False)


class StateTests(SimpleTestCase):
    def test_states_match_the_models(self):
        # Assert
        self.assertEqual(list(EventState), [state for state, _ in Event.STATE_CHOICES])
        self.assertCountEqual(RegistrationState, [state for state, _ in Registration.STATE_CHOICES])


class SignUpTests(SimpleTestCase):
    def test_open_event(self):
        create_pending = Transition(
            RegistrationResult.VERIFICATION_REQUIRED, UNVERIFIED, creates=True, email=RegistrationEmail.VERIFICATION)
        create_confirmed = Transition(
            RegistrationResult.CONFIRMED, CONFIRMED, creates=True, email=RegistrationEmail.CONFIRMATION)
        cases = [
            (None, False, create_pending),
            (None, True, create_confirmed),
            (WITHDRAWN, False, create_pending),
            (WITHDRAWN, True, create_confirmed),
            (UNVERIFIED, False, Transition(
                RegistrationResult.DUPLICATE, UNVERIFIED, replaces_answers=True,
                email=RegistrationEmail.VERIFICATION)),
            (UNVERIFIED, True, replace(create_confirmed, creates=False)),
            (SUBMITTED, False, Transition(
                RegistrationResult.DUPLICATE, SUBMITTED, email=RegistrationEmail.ALREADY_REGISTERED)),
            (SUBMITTED, True, Transition(RegistrationResult.DUPLICATE, SUBMITTED)),
            (CONFIRMED, False, Transition(
                RegistrationResult.DUPLICATE, CONFIRMED, email=RegistrationEmail.ALREADY_REGISTERED)),
            (CONFIRMED, True, Transition(RegistrationResult.DUPLICATE, CONFIRMED)),
        ]
        for state, is_own_account, expected in cases:
            with self.subTest(state=state, is_own_account=is_own_account):
                # Act
                transition = sign_up(OPEN, state, is_own_account)

                # Assert
                self.assertEqual(transition, expected)

    def test_events_that_refuse_sign_ups(self):
        cases = [
            (replace(OPEN, state=EventState.DRAFT), 'Event is draft.'),
            (replace(OPEN, state=EventState.ANNOUNCED), 'Event is announced.'),
            (replace(OPEN, state=EventState.CANCELLED), 'Event is cancelled.'),
            (replace(OPEN, state=EventState.ARCHIVED), 'Event is archived.'),
            (replace(OPEN, registration_enabled=False), 'Registration is not available for this event.'),
            (CLOSED, 'Registration is closed.'),
            (replace(OPEN, external_registration_url='https://example.com'), 'Event uses external registration.'),
            (FULL, 'Event has reached capacity.'),
        ]
        for (event, reason), state, is_own_account in product(cases, [None, UNVERIFIED, WITHDRAWN], [False, True]):
            with self.subTest(reason=reason, state=state, is_own_account=is_own_account):
                # Act
                transition = sign_up(event, state, is_own_account)

                # Assert
                self.assertEqual(transition, Transition(RegistrationResult.UNAVAILABLE, state, reason=reason))

    def test_registered_riders_are_told_so_even_when_sign_ups_are_refused(self):
        for event, state, is_own_account in product([FULL, CLOSED], [SUBMITTED, CONFIRMED], [False, True]):
            with self.subTest(event=event, state=state, is_own_account=is_own_account):
                # Act
                transition = sign_up(event, state, is_own_account)

                # Assert
                email = None if is_own_account else RegistrationEmail.ALREADY_REGISTERED
                self.assertEqual(transition, Transition(RegistrationResult.DUPLICATE, state, email=email))


class FollowLinkTests(SimpleTestCase):
    def test_every_outcome(self):
        confirmed = Transition(VerificationResult.CONFIRMED, CONFIRMED, email=RegistrationEmail.CONFIRMATION)
        expired = Transition(VerificationResult.EXPIRED, UNVERIFIED, email=RegistrationEmail.VERIFICATION)
        unavailable = Transition(VerificationResult.UNAVAILABLE, UNVERIFIED)
        full = Transition(VerificationResult.FULL, UNVERIFIED)
        cancelled = Transition(VerificationResult.CANCELLED, UNVERIFIED)
        not_found = Transition(VerificationResult.NOT_FOUND, UNVERIFIED)
        cases = [
            (OPEN, confirmed, expired),
            (CLOSED, confirmed, expired),
            (FULL, full, full),
            (replace(OPEN, state=EventState.DRAFT), unavailable, unavailable),
            (replace(OPEN, state=EventState.ANNOUNCED), unavailable, unavailable),
            (replace(FULL, state=EventState.CANCELLED), cancelled, cancelled),
            (replace(OPEN, state=EventState.ARCHIVED), not_found, not_found),
        ]
        for event, fresh_outcome, expired_outcome in cases:
            with self.subTest(event=event):
                # Act
                fresh_link = follow_link(event, UNVERIFIED, is_expired=False)
                expired_link = follow_link(event, UNVERIFIED, is_expired=True)

                # Assert
                self.assertEqual((fresh_link, expired_link), (fresh_outcome, expired_outcome))

    def test_links_only_work_while_waiting_for_confirmation(self):
        for state, event, is_expired in product([None, SUBMITTED, CONFIRMED, WITHDRAWN], [OPEN, FULL], [False, True]):
            with self.subTest(state=state, event=event, is_expired=is_expired):
                # Act
                transition = follow_link(event, state, is_expired)

                # Assert
                self.assertEqual(transition, Transition(VerificationResult.NOT_FOUND, state))


class AddByStaffTests(SimpleTestCase):
    def test_every_outcome(self):
        refused = {EventState.CANCELLED, EventState.ARCHIVED}
        for event_state, state, is_full in product(EventState, STATES, [False, True]):
            with self.subTest(event_state=event_state, state=state, is_full=is_full):
                # Arrange
                event = replace(CLOSED, state=event_state, has_capacity_available=not is_full)

                # Act
                transition = add_by_staff(event, state)

                # Assert
                if event_state in refused:
                    expected = Transition(StaffAddResult.UNAVAILABLE, state)
                elif state in (SUBMITTED, CONFIRMED):
                    expected = Transition(StaffAddResult.DUPLICATE, state)
                else:
                    expected = Transition(
                        StaffAddResult.CONFIRMED, CONFIRMED, creates=state != UNVERIFIED,
                        email=RegistrationEmail.CONFIRMATION)
                self.assertEqual(transition, expected)


class WithdrawTests(SimpleTestCase):
    def test_rider(self):
        withdrawn = Transition(
            WithdrawalResult.WITHDRAWN, WITHDRAWN, email=RegistrationEmail.WITHDRAWN_BY_RIDER)
        cases = [
            (OPEN, CONFIRMED, withdrawn),
            (FULL, CONFIRMED, withdrawn),
            (CLOSED, CONFIRMED, withdrawn),
            (replace(OPEN, state=EventState.CANCELLED), CONFIRMED, 'Event is cancelled.'),
            (replace(OPEN, state=EventState.ARCHIVED), CONFIRMED, 'Event is archived.'),
            (replace(OPEN, has_started=True), CONFIRMED, 'Event has already started.'),
            (OPEN, SUBMITTED, 'Only confirmed registrations can be withdrawn.'),
            (OPEN, UNVERIFIED, 'Only confirmed registrations can be withdrawn.'),
            (OPEN, WITHDRAWN, 'Only confirmed registrations can be withdrawn.'),
        ]
        for event, state, expected in cases:
            with self.subTest(event=event, state=state):
                # Act
                transition = withdraw(event, state)

                # Assert
                if isinstance(expected, str):
                    expected = Transition(WithdrawalResult.REFUSED, state, reason=expected)
                self.assertEqual(transition, expected)

    def test_staff(self):
        cases = [
            (CONFIRMED, WithdrawalResult.WITHDRAWN, WITHDRAWN, RegistrationEmail.WITHDRAWN_BY_STAFF),
            (UNVERIFIED, WithdrawalResult.WITHDRAWN, WITHDRAWN, None),
            (SUBMITTED, WithdrawalResult.REFUSED, SUBMITTED, None),
            (WITHDRAWN, WithdrawalResult.REFUSED, WITHDRAWN, None),
        ]
        for state, result, new_state, email in cases:
            with self.subTest(state=state):
                # Act
                transition = withdraw_by_staff(state)

                # Assert
                self.assertEqual((transition.result, transition.state, transition.email), (result, new_state, email))


class EditTests(SimpleTestCase):
    def test_every_refusal(self):
        cases = [
            (OPEN, CONFIRMED, None),
            (FULL, CONFIRMED, None),
            (OPEN, UNVERIFIED, 'Only confirmed registrations can be edited.'),
            (OPEN, WITHDRAWN, 'Only confirmed registrations can be edited.'),
            (replace(OPEN, state=EventState.CANCELLED), CONFIRMED, 'Event is cancelled.'),
            (replace(OPEN, state=EventState.ARCHIVED), CONFIRMED, 'Event is archived.'),
            (replace(OPEN, has_started=True), CONFIRMED, 'Event has already started.'),
        ]
        for event, state, expected in cases:
            with self.subTest(event=event, state=state):
                # Act
                refusal = find_edit_refusal(event, state)

                # Assert
                self.assertEqual(refusal, expected)
