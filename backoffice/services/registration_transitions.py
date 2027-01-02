from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import Protocol

from backoffice.models import Event, Registration


class EventState(StrEnum):
    DRAFT = Event.STATE_DRAFT
    ANNOUNCED = Event.STATE_ANNOUNCED
    LIVE = Event.STATE_LIVE
    CANCELLED = Event.STATE_CANCELLED
    ARCHIVED = Event.STATE_ARCHIVED


class RegistrationState(StrEnum):
    SUBMITTED = Registration.STATE_SUBMITTED
    UNVERIFIED = Registration.STATE_UNVERIFIED
    CONFIRMED = Registration.STATE_CONFIRMED
    WITHDRAWN = Registration.STATE_WITHDRAWN


COMPLETED_STATES = (RegistrationState.SUBMITTED, RegistrationState.CONFIRMED)


class RegistrationResult(StrEnum):
    CONFIRMED = 'confirmed'
    VERIFICATION_REQUIRED = 'verification_required'
    DUPLICATE = 'duplicate'
    UNAVAILABLE = 'unavailable'


class VerificationResult(StrEnum):
    CONFIRMED = 'confirmed'
    EXPIRED = 'expired'
    FULL = 'full'
    CANCELLED = 'cancelled'
    UNAVAILABLE = 'unavailable'
    NOT_FOUND = 'not_found'
    INVALID = 'invalid'


class StaffAddResult(StrEnum):
    CONFIRMED = 'confirmed'
    DUPLICATE = 'duplicate'
    UNAVAILABLE = 'unavailable'


class WithdrawalResult(StrEnum):
    WITHDRAWN = 'withdrawn'
    REFUSED = 'refused'


class RegistrationEmail(Enum):
    CONFIRMATION = 'confirmation'
    VERIFICATION = 'verification'
    ALREADY_REGISTERED = 'already_registered'
    WITHDRAWN_BY_RIDER = 'withdrawn_by_rider'
    WITHDRAWN_BY_STAFF = 'withdrawn_by_staff'


class EventFacts(Protocol):
    @property
    def state(self) -> str: ...

    @property
    def registration_enabled(self) -> bool: ...

    @property
    def registration_open(self) -> bool: ...

    @property
    def external_registration_url(self) -> str: ...

    @property
    def has_capacity_available(self) -> bool: ...

    @property
    def has_started(self) -> bool: ...


@dataclass(frozen=True)
class Transition[Result: StrEnum]:
    result: Result
    state: RegistrationState | None
    creates: bool = False
    replaces_answers: bool = False
    email: RegistrationEmail | None = None
    reason: str | None = None


def sign_up(event: EventFacts, state: RegistrationState | None, is_own_account: bool) -> Transition[RegistrationResult]:
    if event.state != EventState.LIVE:
        return Transition(RegistrationResult.UNAVAILABLE, state, reason=f'Event is {event.state}.')
    if state in COMPLETED_STATES:
        return Transition(
            RegistrationResult.DUPLICATE, state,
            email=None if is_own_account else RegistrationEmail.ALREADY_REGISTERED)

    refusal = find_sign_up_refusal(event)
    if refusal:
        return Transition(RegistrationResult.UNAVAILABLE, state, reason=refusal)

    is_pending = state == RegistrationState.UNVERIFIED
    if is_own_account:
        return _confirm(RegistrationResult.CONFIRMED, creates=not is_pending)
    if is_pending:
        return Transition(
            RegistrationResult.DUPLICATE, state, replaces_answers=True, email=RegistrationEmail.VERIFICATION)
    return Transition(
        RegistrationResult.VERIFICATION_REQUIRED, RegistrationState.UNVERIFIED, creates=True,
        email=RegistrationEmail.VERIFICATION)


def follow_link(event: EventFacts, state: RegistrationState | None, is_expired: bool) -> Transition[VerificationResult]:
    if state != RegistrationState.UNVERIFIED or event.state == EventState.ARCHIVED:
        return Transition(VerificationResult.NOT_FOUND, state)
    if event.state == EventState.CANCELLED:
        return Transition(VerificationResult.CANCELLED, state)
    if event.state != EventState.LIVE:
        return Transition(VerificationResult.UNAVAILABLE, state)
    if not event.has_capacity_available:
        return Transition(VerificationResult.FULL, state)
    if is_expired:
        return Transition(VerificationResult.EXPIRED, state, email=RegistrationEmail.VERIFICATION)
    return _confirm(VerificationResult.CONFIRMED)


def add_by_staff(event: EventFacts, state: RegistrationState | None) -> Transition[StaffAddResult]:
    if event.state in (EventState.CANCELLED, EventState.ARCHIVED):
        return Transition(StaffAddResult.UNAVAILABLE, state)
    if state in COMPLETED_STATES:
        return Transition(StaffAddResult.DUPLICATE, state)
    return _confirm(StaffAddResult.CONFIRMED, creates=state != RegistrationState.UNVERIFIED)


def withdraw(event: EventFacts, state: RegistrationState) -> Transition[WithdrawalResult]:
    refusal = find_withdrawal_refusal(event, state)
    if refusal:
        return Transition(WithdrawalResult.REFUSED, state, reason=refusal)
    return Transition(
        WithdrawalResult.WITHDRAWN, RegistrationState.WITHDRAWN, email=RegistrationEmail.WITHDRAWN_BY_RIDER)


def withdraw_by_staff(state: RegistrationState) -> Transition[WithdrawalResult]:
    if state not in (RegistrationState.CONFIRMED, RegistrationState.UNVERIFIED):
        return Transition(
            WithdrawalResult.REFUSED, state, reason=f"Cannot withdraw registration in state '{state}'")
    was_confirmed = state == RegistrationState.CONFIRMED
    return Transition(
        WithdrawalResult.WITHDRAWN, RegistrationState.WITHDRAWN,
        email=RegistrationEmail.WITHDRAWN_BY_STAFF if was_confirmed else None)


def find_sign_up_refusal(event: EventFacts) -> str | None:
    if not event.registration_enabled:
        return 'Registration is not available for this event.'
    if event.state == EventState.CANCELLED:
        return 'Event is cancelled.'
    if event.state == EventState.ARCHIVED:
        return 'Event is archived.'
    if not event.registration_open:
        return 'Registration is closed.'
    if event.external_registration_url:
        return 'Event uses external registration.'
    if not event.has_capacity_available:
        return 'Event has reached capacity.'
    return None


def find_withdrawal_refusal(event: EventFacts, state: RegistrationState) -> str | None:
    if state != RegistrationState.CONFIRMED:
        return 'Only confirmed registrations can be withdrawn.'
    return _find_change_refusal(event)


def find_edit_refusal(event: EventFacts, state: RegistrationState) -> str | None:
    if state != RegistrationState.CONFIRMED:
        return 'Only confirmed registrations can be edited.'
    return _find_change_refusal(event)


def _find_change_refusal(event: EventFacts) -> str | None:
    if event.state == EventState.CANCELLED:
        return 'Event is cancelled.'
    if event.state == EventState.ARCHIVED:
        return 'Event is archived.'
    if event.has_started:
        return 'Event has already started.'
    return None


def _confirm[Result: StrEnum](result: Result, creates: bool = False) -> Transition[Result]:
    return Transition(result, RegistrationState.CONFIRMED, creates=creates, email=RegistrationEmail.CONFIRMATION)
