from collections import deque
from dataclasses import dataclass, replace
from enum import StrEnum

from django.test import SimpleTestCase

from backoffice.models import Registration
from backoffice.services.registration_transitions import (
    EventState, RegistrationEmail, RegistrationResult, RegistrationState, StaffAddResult, Transition,
    VerificationResult, WithdrawalResult, add_by_staff, follow_link, sign_up, withdraw, withdraw_by_staff,
)

RIDERS = range(3)
LIMITS = [0, 1, 2, None]
MOST_SIGN_UPS = 2
UNVERIFIED = RegistrationState.UNVERIFIED
CONFIRMED = RegistrationState.CONFIRMED
WITHDRAWN = RegistrationState.WITHDRAWN
PHASES = ['open', 'closed', 'started']


@dataclass(frozen=True)
class World:
    event_state: EventState = EventState.LIVE
    phase: str = 'open'
    limit: int | None = 1
    riders: tuple[tuple[RegistrationState, ...], ...] = ((),) * len(RIDERS)

    registration_enabled = True
    external_registration_url = ''

    @property
    def state(self) -> EventState:
        return self.event_state

    @property
    def registration_open(self) -> bool:
        return self.event_state == EventState.LIVE and self.phase == 'open'

    @property
    def has_started(self) -> bool:
        return self.phase == 'started'

    @property
    def confirmed(self) -> int:
        return sum(registrations.count(CONFIRMED) for registrations in self.riders)

    @property
    def has_capacity_available(self) -> bool:
        return self.limit is None or self.confirmed < self.limit


@dataclass(frozen=True)
class Step:
    action: str
    before: World
    after: World
    previous_state: RegistrationState | None
    transition: Transition[StrEnum]


def _find_active(registrations: tuple[RegistrationState, ...]) -> int | None:
    active = [number for number, state in enumerate(registrations) if state != WITHDRAWN]
    return active[-1] if active else None


def _apply(world: World, action: str, rider: int, number: int | None, transition: Transition[StrEnum]) -> Step:
    registrations = list(world.riders[rider])
    previous_state = registrations[number] if number is not None else None
    if transition.state is not None:
        if transition.creates:
            registrations.append(transition.state)
        elif number is not None:
            registrations[number] = transition.state
    riders = list(world.riders)
    riders[rider] = tuple(registrations)
    return Step(action, world, replace(world, riders=tuple(riders)), previous_state, transition)


def _list_rider_steps(world: World, rider: int) -> list[Step]:
    registrations = world.riders[rider]
    active = _find_active(registrations)
    state = registrations[active] if active is not None else None
    steps = []
    if active is not None or len(registrations) < MOST_SIGN_UPS:
        steps += [
            _apply(world, 'sign up', rider, active, sign_up(world, state, is_own_account=False)),
            _apply(world, 'sign up signed in', rider, active, sign_up(world, state, is_own_account=True)),
            _apply(world, 'add by staff', rider, active, add_by_staff(world, state)),
        ]
    for number, registration_state in enumerate(registrations):
        steps += [
            _apply(world, 'follow link', rider, number, follow_link(world, registration_state, is_expired=False)),
            _apply(
                world, 'follow expired link', rider, number,
                follow_link(world, registration_state, is_expired=True)),
            _apply(world, 'withdraw', rider, number, withdraw(world, registration_state)),
            _apply(world, 'withdraw by staff', rider, number, withdraw_by_staff(registration_state)),
        ]
    return steps


def _list_event_changes(world: World) -> list[World]:
    worlds = [replace(world, limit=limit) for limit in LIMITS]
    worlds += [replace(world, phase=phase) for phase in PHASES]
    if world.event_state == EventState.LIVE:
        worlds.append(replace(world, event_state=EventState.CANCELLED))
    if world.event_state == EventState.CANCELLED or (
            world.event_state != EventState.ARCHIVED and not world.confirmed):
        worlds.append(replace(world, event_state=EventState.ARCHIVED))
    if world.event_state in (EventState.DRAFT, EventState.ANNOUNCED):
        worlds.append(replace(world, event_state=EventState.LIVE))
    if world.event_state in (EventState.DRAFT, EventState.ANNOUNCED, EventState.LIVE) and not world.confirmed:
        worlds += [replace(world, event_state=state) for state in (EventState.DRAFT, EventState.ANNOUNCED)]
    return worlds


def _explore() -> tuple[set[World], list[Step]]:
    start = World()
    worlds, queue = {start}, deque([start])
    steps: list[Step] = []
    while queue:
        world = queue.popleft()
        found = [step for rider in RIDERS for step in _list_rider_steps(world, rider)]
        steps += found
        for reached in [*_list_event_changes(world), *(step.after for step in found)]:
            canonical = replace(reached, riders=tuple(sorted(reached.riders)))
            if canonical not in worlds:
                worlds.add(canonical)
                if all(len(registrations) <= MOST_SIGN_UPS for registrations in canonical.riders):
                    queue.append(canonical)
    return worlds, steps


class RegistrationModelTests(SimpleTestCase):
    worlds: set[World]
    steps: list[Step]

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.worlds, cls.steps = _explore()

    def _assert_always(self, holds, steps=None):
        broken = next((step for step in (self.steps if steps is None else steps) if not holds(step)), None)
        self.assertIsNone(broken)

    def test_every_kind_of_event_and_outcome_is_reached(self):
        # Assert
        self.assertEqual({world.event_state for world in self.worlds}, set(EventState))
        for outcomes in (RegistrationResult, VerificationResult, StaffAddResult, WithdrawalResult):
            reached = {step.transition.result for step in self.steps if isinstance(step.transition.result, outcomes)}
            self.assertEqual(reached, set(outcomes) - {VerificationResult.INVALID})
        self.assertEqual(
            {step.transition.email for step in self.steps}, {None, *RegistrationEmail})

    def test_only_staff_exceed_the_limit(self):
        # Assert
        self._assert_always(
            lambda step: step.action == 'add by staff' or step.after.confirmed <= step.before.confirmed
            or step.before.limit is None or step.after.confirmed <= step.before.limit)

    def test_riders_only_get_in_while_the_event_is_live(self):
        # Assert
        self._assert_always(
            lambda step: step.after.confirmed <= step.before.confirmed
            or step.before.event_state == EventState.LIVE
            or (step.action == 'add by staff'
                and step.before.event_state in (EventState.DRAFT, EventState.ANNOUNCED)))

    def test_riders_never_have_two_active_registrations(self):
        # Assert
        for world in self.worlds:
            for registrations in world.riders:
                self.assertLessEqual(len(registrations) - registrations.count(WITHDRAWN), 1, world)

    def test_withdrawn_registrations_never_come_back(self):
        # Assert
        self._assert_always(
            lambda step: step.transition.state == WITHDRAWN or step.transition.creates,
            [step for step in self.steps if step.previous_state == WITHDRAWN])

    def test_riders_only_withdraw_before_the_event_starts(self):
        # Assert
        self._assert_always(
            lambda step: step.before == step.after
            or (not step.before.has_started
                and step.before.event_state not in (EventState.CANCELLED, EventState.ARCHIVED)),
            [step for step in self.steps if step.action == 'withdraw'])

    def test_an_email_is_sent_exactly_when_a_rider_gets_in(self):
        # Assert
        self._assert_always(
            lambda step: (step.transition.email == RegistrationEmail.CONFIRMATION)
            == (step.after.confirmed > step.before.confirmed))

    def test_answers_are_replaced_exactly_when_a_signed_out_rider_signs_up_again_before_confirming(self):
        # Assert
        self._assert_always(
            lambda step: step.transition.replaces_answers == (
                step.action == 'sign up' and step.previous_state == UNVERIFIED
                and step.transition.email == RegistrationEmail.VERIFICATION))

    def test_only_signed_out_riders_who_already_got_in_are_told_so(self):
        # Assert
        self._assert_always(
            lambda step: (step.transition.email == RegistrationEmail.ALREADY_REGISTERED)
            == (step.action == 'sign up' and step.previous_state == CONFIRMED
                and step.before.event_state == EventState.LIVE))

    def test_a_confirmed_rider_who_is_withdrawn_is_told(self):
        # Assert
        self._assert_always(
            lambda step: (step.transition.email in (
                RegistrationEmail.WITHDRAWN_BY_RIDER, RegistrationEmail.WITHDRAWN_BY_STAFF))
            == (step.after.confirmed < step.before.confirmed))

    def test_refusals_change_nothing(self):
        # Arrange
        changes = {
            RegistrationResult.CONFIRMED, RegistrationResult.VERIFICATION_REQUIRED, WithdrawalResult.WITHDRAWN}

        # Assert
        self._assert_always(
            lambda step: (step.transition.result in changes) == (step.before != step.after))

    def test_every_change_is_allowed_by_the_registration_model(self):
        # Arrange
        allowed = {
            (transition.source, transition.target)
            for transition in getattr(Registration(), 'get_all_state_transitions')()}

        # Assert
        self._assert_always(
            lambda step: step.before == step.after
            or (RegistrationState.SUBMITTED if step.transition.creates else step.previous_state,
                step.transition.state) in allowed)

    def test_a_declined_rider_gets_in_once_there_is_room(self):
        # Assert
        declined = [step for step in self.steps if step.transition.result == VerificationResult.FULL]
        self.assertTrue(declined)
        for step in declined:
            transition = follow_link(replace(step.before, limit=None), step.previous_state, is_expired=False)
            self.assertEqual(transition.result, VerificationResult.CONFIRMED, step)
