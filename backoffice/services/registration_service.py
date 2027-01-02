import hashlib
import logging
import random
import string
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TypedDict, Unpack, assert_never

from django.contrib.auth.models import User
from django.core.signing import TimestampSigner, BadSignature, SignatureExpired
from django.db import models, transaction
from django.db.models import Q, QuerySet, Subquery, OuterRef, Count
from django.utils import timezone

from audit.services import AuditService
from backoffice.models import Event, Registration, RegistrationSnapshot, SpeedRange, Ride, UserProfile
from backoffice.services.email_service import EmailService
from backoffice.services.registration_transitions import (
    COMPLETED_STATES, RegistrationEmail, RegistrationResult, RegistrationState, StaffAddResult, Transition,
    VerificationResult, WithdrawalResult, add_by_staff, find_edit_refusal, find_sign_up_refusal,
    find_withdrawal_refusal, follow_link, sign_up, withdraw, withdraw_by_staff,
)
from backoffice.services.request_service import RequestDetail
from backoffice.services.user_service import UserService, UserDetail
from backoffice.utils import lower_email
from ridehub import settings

logger = logging.getLogger(__name__)

VERIFICATION_TOKEN_MAX_AGE = 86400
VERIFICATION_TOKEN_SALT = 'email-verification'


MASK_DOT = '·'
MASK_DOT_MIN = 3
MASK_DOT_MAX = 6


def _seeded_dot_count(name: str) -> int:
    digest = hashlib.sha256(name.strip().lower().encode('utf-8')).digest()
    return MASK_DOT_MIN + digest[0] % (MASK_DOT_MAX - MASK_DOT_MIN + 1)


def mask_name_with_initials(registration: 'Registration') -> tuple[str, str]:
    return f"{registration.first_name[:1].upper()}*", f"{registration.last_name[:1].upper()}*"


def mask_name_with_random_letters(registration: 'Registration') -> tuple[str, str]:
    return random.choice(string.ascii_uppercase), random.choice(string.ascii_uppercase)


def mask_name_with_dots(registration: 'Registration') -> tuple[str, str]:
    return (
        f"{registration.first_name[:1].upper()}{MASK_DOT * _seeded_dot_count(registration.first_name)}",
        f"{registration.last_name[:1].upper()}{MASK_DOT * _seeded_dot_count(registration.last_name)}",
    )


NAME_MASKING_STRATEGY = mask_name_with_dots


class EventClosedError(Exception):
    pass


class EventChangedError(Exception):
    pass


@dataclass
class RegistrationDetail:
    ride: Ride | None
    ride_leader_preference: str | None
    speed_range_preference: SpeedRange | None
    emergency_contact_name: str | None
    emergency_contact_phone: str | None
    first_time_attendee: str | None = None
    prospective_member: str | None = None


@dataclass
class EventRequirements:
    has_rides: bool
    requires_emergency_contact: bool
    requires_membership: bool
    ride_leaders_wanted: bool
    ask_first_time_attendee: bool
    ask_prospective_member: bool


@dataclass(frozen=True)
class StaffAddition:
    registration: Registration
    had_signed_up: bool
    replaced: RegistrationSnapshot | None


class StaffRegistrationChanges(TypedDict, total=False):
    first_name: str
    last_name: str
    email: str
    phone: str
    ride: Ride | None
    speed_range_preference: SpeedRange | None
    ride_leader_preference: str
    first_time_attendee: str
    prospective_member: str
    emergency_contact_name: str
    emergency_contact_phone: str


class RegistrationService:
    def __init__(self) -> None:
        self.user_service = UserService()
        self.email_service = EmailService()
        self.audit_service = AuditService()

    def _assign_registration_fields(self, registration: Registration, event: Event, user: User,
                                    user_detail: UserDetail,
                                    registration_detail: RegistrationDetail,
                                    request_detail: RequestDetail | None = None) -> None:
        registration.event = event
        registration.user = user

        registration.name = f"{user_detail.first_name} {user_detail.last_name}"
        registration.first_name = user_detail.first_name
        registration.last_name = user_detail.last_name
        registration.email = user.email
        registration.phone = user_detail.phone

        if event.has_rides:
            self._refuse_unavailable_choices(
                event, registration_detail.ride, registration_detail.speed_range_preference)
            registration.ride = registration_detail.ride
            registration.speed_range_preference = registration_detail.speed_range_preference
        else:
            registration.ride = None
            registration.speed_range_preference = None

        if event.ride_leaders_wanted:
            registration.ride_leader_preference = self._require_answer(
                'ride_leader_preference', registration_detail.ride_leader_preference)

        if event.requires_emergency_contact:
            registration.emergency_contact_name = self._require_answer(
                'emergency_contact_name', registration_detail.emergency_contact_name)
            registration.emergency_contact_phone = self._require_answer(
                'emergency_contact_phone', registration_detail.emergency_contact_phone)

        if event.ask_first_time_attendee:
            registration.first_time_attendee = self._require_answer(
                'first_time_attendee', registration_detail.first_time_attendee)

        if event.ask_prospective_member:
            registration.prospective_member = self._require_answer(
                'prospective_member', registration_detail.prospective_member)

        if request_detail:
            registration.ip_address = request_detail.ip_address
            registration.user_agent = request_detail.user_agent
            registration.authenticated = request_detail.authenticated

    @staticmethod
    def _require_answer(name: str, answer: str | None) -> str:
        if answer is None:
            raise ValueError(f'{name} must be provided because the event asks for it')
        return answer

    def _save_details(self, registration: Registration, event: Event, user: User, user_detail: UserDetail,
                      registration_detail: RegistrationDetail, request_detail: RequestDetail | None,
                      actor: User | None, transition: Transition[StrEnum]) -> RegistrationSnapshot | None:
        self._assign_registration_fields(
            registration, event, user, user_detail, registration_detail, request_detail
        )
        registration.full_clean(exclude=['state'])
        replaced = None
        if transition.creates:
            registration.save()
        else:
            replaced = self.record_unsaved_changes(registration, actor)
        if transition.replaces_answers:
            registration.save()
        else:
            self._apply_transition(registration, transition)
        return replaced

    @staticmethod
    def _apply_transition(registration: Registration, transition: Transition[StrEnum]) -> None:
        match transition.state:
            case RegistrationState.UNVERIFIED:
                registration.hold_for_verification()
            case RegistrationState.CONFIRMED:
                registration.confirm()
            case RegistrationState.WITHDRAWN:
                registration.withdraw()
            case None | RegistrationState.SUBMITTED:
                raise ValueError(f'A registration cannot change to {transition.state}.')
            case _:
                assert_never(transition.state)
        registration.save()

    def _send_email(self, registration: Registration, email: RegistrationEmail | None) -> None:
        match email:
            case RegistrationEmail.CONFIRMATION:
                self._send_confirmation_email(registration)
            case RegistrationEmail.VERIFICATION:
                self._send_verification_email(registration)
            case RegistrationEmail.ALREADY_REGISTERED:
                self._send_already_registered_email(registration)
            case RegistrationEmail.WITHDRAWN_BY_RIDER:
                self._send_withdrawal_email(registration, withdrawn_by_organizer=False)
            case RegistrationEmail.WITHDRAWN_BY_STAFF:
                self._send_withdrawal_email(registration)
            case None:
                pass
            case _:
                assert_never(email)

    def _send_confirmation_email(self, registration: Registration) -> None:
        self._send_email_about_saved_change(
            registration, 'confirmation', f"Confirmed for {registration.event.name}")

    def _send_email_about_saved_change(self, registration: Registration, template_name: str, subject: str,
                                       **context: object) -> None:
        try:
            self.email_service.send_email(
                template_name=template_name,
                context={
                    'base_url': f"https://{settings.WEB_HOST}",
                    'registration': registration,
                    **context,
                },
                subject=subject,
                recipient_list=[registration.email],
            )
        except Exception as error:
            logger.error(
                "Could not send the %s email for registration %d (%s)",
                template_name, registration.id, type(error).__name__,
            )

    @staticmethod
    def _mark_email_verified(user: User) -> None:
        if not user.profile.email_verified:
            user.profile.email_verified = True
            user.profile.save(update_fields=['email_verified'])

    def _send_verification_email(self, registration: Registration) -> None:
        user = registration.user
        if user is None:
            raise ValueError(f'Registration {registration.id} has no account to verify.')

        signer = TimestampSigner(salt=VERIFICATION_TOKEN_SALT)
        token = signer.sign(str(registration.id))

        context = {
            'base_url': f"https://{settings.WEB_HOST}",
            'registration': registration,
            'verification_url': f"https://{settings.WEB_HOST}/registrations/verify?token={token}",
        }

        self.email_service.send_email(
            template_name='verification',
            context=context,
            subject=f"Verify your email for {registration.event.name}",
            recipient_list=[user.email],
        )

    def _send_already_registered_email(self, registration: Registration) -> None:
        user = registration.user
        if user is None:
            raise ValueError(f'Registration {registration.id} has no account to write to.')

        self.email_service.send_email(
            template_name='already_registered',
            context={
                'base_url': f"https://{settings.WEB_HOST}",
                'registration': registration,
            },
            subject=f"You are already registered for {registration.event.name}",
            recipient_list=[user.email],
        )

    def _read_verification_token(self, token: str) -> tuple[int | None, bool]:
        signer = TimestampSigner(salt=VERIFICATION_TOKEN_SALT)
        try:
            return int(signer.unsign(token, max_age=VERIFICATION_TOKEN_MAX_AGE)), False
        except SignatureExpired:
            return int(signer.unsign(token)), True
        except BadSignature:
            return None, False

    def verify_registration(self, token: str) -> tuple[Registration | None, VerificationResult | None]:
        registration_id, is_expired = self._read_verification_token(token)
        if registration_id is None:
            logger.warning("Verification link rejected as invalid")
            return None, VerificationResult.INVALID

        with transaction.atomic():
            event = Event.objects.select_for_update().filter(registration=registration_id).first()
            registration = Registration.objects.select_related('user', 'user__profile').filter(
                id=registration_id, event=event).first()
            if event is None or registration is None or registration.user is None:
                logger.warning("Verification link for registration %s matched no registration", registration_id)
                return None, VerificationResult.NOT_FOUND

            registration.event = event
            transition = follow_link(event, RegistrationState(registration.state), is_expired)
            if transition.result == VerificationResult.CONFIRMED:
                self._apply_transition(registration, transition)
                self._mark_email_verified(registration.user)

        logger.log(
            logging.WARNING if transition.result == VerificationResult.NOT_FOUND else logging.INFO,
            "Verification link for registration %d (event %s, id=%d): %s",
            registration.id, event.name, event.id, transition.result,
        )
        self._send_email(registration, transition.email)

        if transition.result == VerificationResult.CONFIRMED:
            return registration, None
        if transition.result == VerificationResult.FULL:
            return registration, transition.result
        return None, transition.result

    def email_matches_account(self, registration: Registration) -> bool:
        return registration.user is not None and lower_email(registration.email) == lower_email(registration.user.email)

    def has_completed_registration(self, user: User, event: Event) -> bool:
        return Registration.objects.filter(
            user=user, event=event,
            state__in=COMPLETED_STATES,
        ).exists()

    @staticmethod
    def _find_active_registration(user: User, event: Event) -> Registration | None:
        active = list(Registration.objects.filter(user=user, event=event).exclude(
            state=Registration.STATE_WITHDRAWN).order_by('-pk'))
        return min(active, key=lambda registration: registration.state not in COMPLETED_STATES, default=None)

    @staticmethod
    def _choose_registration(active: Registration | None, transition: Transition[StrEnum]) -> Registration:
        return Registration() if active is None or transition.creates else active

    @staticmethod
    def _read_state(registration: Registration | None) -> RegistrationState | None:
        return RegistrationState(registration.state) if registration is not None else None

    def register(self, user_detail: UserDetail, registration_detail: RegistrationDetail, event: Event,
                 request_detail: RequestDetail | None = None,
                 acting_user: User | None = None) -> RegistrationResult:
        registers_own_account = (
            acting_user is not None
            and acting_user.is_authenticated
            and lower_email(acting_user.email) == lower_email(user_detail.email)
        )
        user = self.user_service.find_by_email_or_create(
            user_detail, own_account=acting_user if registers_own_account else None)

        with transaction.atomic():
            current = Event.objects.select_for_update().get(pk=event.pk)
            if current.state == Event.STATE_LIVE:
                self._refuse_changed_requirements(event, current, asks_membership=True)
            active = self._find_active_registration(user, current)
            owns_account = acting_user is not None and acting_user.is_authenticated and acting_user.pk == user.pk
            transition = sign_up(current, self._read_state(active), owns_account)
            registration = self._choose_registration(active, transition)
            if transition.replaces_answers or transition.result in (
                    RegistrationResult.CONFIRMED, RegistrationResult.VERIFICATION_REQUIRED):
                self._save_details(
                    registration, current, user, user_detail, registration_detail, request_detail, acting_user,
                    transition)
            if transition.result == RegistrationResult.CONFIRMED:
                self._mark_email_verified(user)

        logger.info(
            "Sign-up by user %d for event %s (id=%d): %s%s",
            user.id, current.name, current.id, transition.result,
            f' ({transition.reason})' if transition.reason else '',
        )
        self._send_email(registration, transition.email)
        return transition.result

    def _refuse_changed_requirements(self, event: Event, current: Event, asks_membership: bool = False) -> None:
        before, after = self.get_event_requirements(event), self.get_event_requirements(current)
        if not asks_membership:
            before = replace(before, requires_membership=after.requires_membership)
        if before != after:
            raise EventChangedError(f'Event {event.id} asks for different details now.')

    def _refuse_unavailable_choices(self, event: Event, ride: Ride | None, speed_range: SpeedRange | None,
                                    registration: Registration | None = None) -> None:
        if ride is not None:
            ride = self.get_rides_for_event(event, registration).filter(pk=ride.pk).first()
        if self.validate_registration_selections(event, ride, speed_range):
            raise EventChangedError(f'Event {event.id} no longer offers the chosen ride and speed range.')

    @staticmethod
    def _lock_registration(registration: Registration) -> Registration:
        event = Event.objects.select_for_update().get(pk=registration.event_id)
        current = Registration.objects.select_for_update().get(pk=registration.pk)
        current.event = event
        return current

    def _name_visible_to_viewer(self, registration: Registration, viewer_is_authenticated: bool,
                                viewer_is_privileged: bool) -> bool:
        if viewer_is_privileged:
            return True

        if registration.user_id is None:
            return False

        profile = getattr(registration.user, 'profile', None)
        if profile is None:
            return False

        match profile.name_visibility:
            case UserProfile.NameVisibility.ONLY_USERS:
                return viewer_is_authenticated
            case UserProfile.NameVisibility.ONLY_REQUIRED_USERS:
                return False
            case _:
                return True

    def mask_hidden_names(self, registrations: list[Registration], viewer_is_authenticated: bool,
                          viewer_is_privileged: bool) -> list[Registration]:
        for registration in registrations:
            if not self._name_visible_to_viewer(registration, viewer_is_authenticated, viewer_is_privileged):
                registration.first_name, registration.last_name = NAME_MASKING_STRATEGY(registration)
                registration.name = f"{registration.first_name} {registration.last_name}"
        return registrations

    def _confirmed_registrations(self, event: Event, ride_leaders_only: bool) -> QuerySet[Registration]:
        registrations = Registration.objects.filter(
            event=event,
            state=Registration.STATE_CONFIRMED,
        )
        if ride_leaders_only:
            registrations = registrations.filter(
                ride_leader_preference=Registration.RideLeaderPreference.YES
            )
        return registrations

    def fetch_confirmed_emails(self, event: Event, ride_leaders_only: bool = False) -> list[str]:
        registrations = self._confirmed_registrations(event, ride_leaders_only)
        return sorted({
            email for email in registrations.values_list('email', flat=True) if email
        })

    def fetch_confirmed_registration_ids(self, event: Event, ride_leaders_only: bool = False) -> list[int]:
        return list(self._confirmed_registrations(event, ride_leaders_only).values_list('id', flat=True))

    def fetch_ride_counts(self, user_ids: list[int]) -> dict[int, int]:
        rows = (
            Registration.objects.filter(
                user_id__in=user_ids,
                state=Registration.STATE_CONFIRMED,
            )
            .exclude(event__state__in=[Event.STATE_CANCELLED, Event.STATE_ARCHIVED])
            .values('user_id')
            .annotate(count=Count('event', distinct=True))
        )
        return {row['user_id']: row['count'] for row in rows}

    def fetch_confirmed_event_ids(self, user: User, event_ids: list[int]) -> set[int]:
        return set(
            Registration.objects.filter(
                user=user,
                event_id__in=event_ids,
                state=Registration.STATE_CONFIRMED
            ).values_list('event_id', flat=True)
        )

    def fetch_current_registrations(self, user: User) -> QuerySet[Registration]:
        today = timezone.localdate()

        # Subquery to find the PK of the most recent registration for each event
        # for the given user. We assume 'pk' (auto-incrementing) indicates recency.
        latest_pk_subquery = Registration.objects.filter(
            user=user,
            event_id=OuterRef('event_id')  # Correlate with the outer query's event
        ).order_by('-pk').values('pk')[:1]

        return Registration.objects.filter(
            user=user,
            event__starts_at__date__gte=today,
            event__state__in=[Event.STATE_LIVE, Event.STATE_CANCELLED],
            state__in=[Registration.STATE_SUBMITTED, Registration.STATE_CONFIRMED],
            pk=Subquery(latest_pk_subquery)
        ).select_related('event', 'ride', 'speed_range_preference').order_by('event__starts_at')

    def fetch_past_registrations(self, user: User) -> QuerySet[Registration]:
        today = timezone.localdate()

        latest_pk_subquery = Registration.objects.filter(
            user=user,
            event_id=OuterRef('event_id'),
            state__in=[Registration.STATE_SUBMITTED, Registration.STATE_CONFIRMED],
        ).order_by('-pk').values('pk')[:1]

        return Registration.objects.filter(
            user=user,
            event__ends_at__date__lt=today,
            pk=Subquery(latest_pk_subquery)
        ).exclude(event__state=Event.STATE_ARCHIVED).order_by('-event__starts_at')

    def fetch_user_statistics(self, user: User) -> dict[str, int]:
        today = timezone.localdate()

        total_events_attended = Registration.objects.filter(
            user=user,
            event__ends_at__date__lt=today,
            state=Registration.STATE_CONFIRMED
        ).exclude(event__state=Event.STATE_ARCHIVED).values('event').distinct().count()

        times_as_ride_leader = Registration.objects.filter(
            user=user,
            event__ends_at__date__lt=today,
            state=Registration.STATE_CONFIRMED,
            ride_leader_preference=Registration.RideLeaderPreference.YES
        ).exclude(event__state=Event.STATE_ARCHIVED).count()

        return {
            'total_events_attended': total_events_attended,
            'times_as_ride_leader': times_as_ride_leader,
        }

    def get_rides_for_event(self, event: Event, registration: Registration | None = None) -> QuerySet[Ride]:
        kept_ride_id = registration.ride_id if registration else None
        return event.ride_set.filter(Q(deleted=False) | Q(pk=kept_ride_id))

    def get_speed_ranges_for_ride(self, ride: Ride | None) -> QuerySet[SpeedRange]:
        if ride is None:
            return SpeedRange.objects.none()
        return ride.speed_ranges.all()

    def get_event_requirements(self, event: Event) -> EventRequirements:
        return EventRequirements(
            has_rides=event.has_rides,
            requires_emergency_contact=event.requires_emergency_contact,
            requires_membership=event.requires_membership,
            ride_leaders_wanted=event.ride_leaders_wanted,
            ask_first_time_attendee=event.ask_first_time_attendee,
            ask_prospective_member=event.ask_prospective_member,
        )

    def validate_registration_selections(self, event: Event, ride: Ride | None,
                                         speed_range: SpeedRange | None) -> dict[str, str]:
        errors = {}

        if ride is not None and ride.event_id != event.id:
            errors['ride'] = 'Selected ride does not belong to this event.'

        if speed_range is not None and ride is not None:
            if not ride.speed_ranges.filter(id=speed_range.id).exists():
                errors['speed_range_preference'] = 'Selected speed range is not available for this ride.'

        if event.has_rides and ride is None:
            errors['ride'] = 'A ride selection is required for this event.'

        if ride is not None and ride.speed_ranges.exists() and speed_range is None:
            errors['speed_range_preference'] = 'A speed range selection is required for this ride.'

        return errors

    def withdraw_registration(self, registration: Registration, user: User) -> None:
        with transaction.atomic():
            registration = self._lock_registration(registration)
            transition = withdraw(registration.event, RegistrationState(registration.state))
            if transition.result == WithdrawalResult.REFUSED:
                raise ValueError(transition.reason)
            self._apply_transition(registration, transition)

        logger.info(
            "User %d withdrew registration %d from event %s (id=%d)",
            user.id, registration.id,
            registration.event.name, registration.event.id,
        )

        self.audit_service.log(user, 'registration_withdrawn', target=registration)

        self._send_email(registration, transition.email)

    def staff_withdraw(self, registration: Registration, staff_user: User) -> None:
        with transaction.atomic():
            registration = self._lock_registration(registration)
            transition = withdraw_by_staff(RegistrationState(registration.state))
            if transition.result == WithdrawalResult.REFUSED:
                raise ValueError(transition.reason)
            self._apply_transition(registration, transition)

        logger.info(
            "Staff user %d withdrew registration %d from event %s (id=%d)",
            staff_user.id, registration.id,
            registration.event.name, registration.event.id,
        )

        self.audit_service.log(staff_user, 'staff_withdrew', target=registration)

        self._send_email(registration, transition.email)

    def staff_register(self, user_detail: UserDetail, registration_detail: RegistrationDetail,
                       event: Event, staff_user: User) -> StaffAddition | None:
        user = self.user_service.find_by_email_or_create(user_detail)

        with transaction.atomic():
            current = Event.objects.select_for_update().get(pk=event.pk)
            active = self._find_active_registration(user, current)
            transition = add_by_staff(current, self._read_state(active))
            if transition.result == StaffAddResult.UNAVAILABLE:
                raise EventClosedError('Riders cannot be added to a cancelled or archived event.')
            self._refuse_changed_requirements(event, current)
            event = current

            if transition.result == StaffAddResult.DUPLICATE:
                logger.info(
                    "Staff user %d attempted to register user %d for event %s (id=%d) but active registration exists",
                    staff_user.id, user.id, event.name, event.id,
                )
                return None

            registration = self._choose_registration(active, transition)
            replaced = self._save_details(
                registration, event, user, user_detail, registration_detail, None, staff_user, transition)
            self.user_service.update_from_staff(user, user_detail)

        logger.info(
            "Staff user %d registered user %d for event %s (id=%d)",
            staff_user.id, user.id, event.name, event.id,
        )

        self.audit_service.log(
            staff_user, 'staff_registered' if transition.creates else 'staff_confirmed', target=registration)

        self._send_email(registration, transition.email)
        return StaffAddition(registration, had_signed_up=not transition.creates, replaced=replaced)

    def _field_has_changed(self, registration: Registration, field_name: str, value: object) -> bool:
        current: object = getattr(registration, field_name)

        if isinstance(current, models.Model) or isinstance(value, models.Model):
            return current != value

        return str(current or '') != str(value or '')

    def _create_snapshot(self, registration: Registration, actor: User | None,
                          changed_fields: list[str]) -> RegistrationSnapshot:
        snapshot = RegistrationSnapshot(
            registration=registration,
            actor=actor,
            changed_fields=changed_fields,
        )

        for field_name in RegistrationSnapshot.SNAPSHOT_FIELDS:
            setattr(snapshot, field_name, getattr(registration, field_name))

        snapshot.full_clean(exclude=RegistrationSnapshot.SNAPSHOT_FIELDS)
        snapshot.save()
        return snapshot

    def record_unsaved_changes(self, registration: Registration, actor: User | None) -> RegistrationSnapshot | None:
        saved = Registration.objects.get(pk=registration.pk)
        changed_fields = [
            field_name for field_name in RegistrationSnapshot.SNAPSHOT_FIELDS
            if self._field_has_changed(saved, field_name, getattr(registration, field_name))
        ]
        return self._create_snapshot(saved, actor, changed_fields) if changed_fields else None

    def _apply_registration_changes(self, registration: Registration, actor: User,
                                    action: str, fields: Mapping[str, object]) -> list[str]:
        changed_fields = [
            field_name for field_name, value in fields.items()
            if self._field_has_changed(registration, field_name, value)
        ]

        if not changed_fields:
            return []

        self._create_snapshot(registration, actor, changed_fields)

        for field_name, value in fields.items():
            setattr(registration, field_name, value)

        if 'first_name' in changed_fields or 'last_name' in changed_fields:
            registration.name = f"{registration.first_name} {registration.last_name}"

        registration.full_clean(exclude=['state'])
        registration.save()

        self.audit_service.log(actor, action, target=registration)

        return changed_fields

    def staff_update_registration(self, registration: Registration, staff_user: User,
                                  **fields: Unpack[StaffRegistrationChanges]) -> list[str]:
        with transaction.atomic():
            current = self._lock_registration(registration)
            self._refuse_changed_requirements(registration.event, current.event)
            if current.event.has_rides:
                self._refuse_unavailable_choices(
                    current.event, fields.get('ride', current.ride),
                    fields.get('speed_range_preference', current.speed_range_preference), current)
            changed_fields = self._apply_registration_changes(current, staff_user, 'staff_edited', fields)

        if changed_fields:
            logger.info(
                "Staff changed %s on registration %d (event %s, id=%d)",
                changed_fields, registration.id,
                registration.event.name, registration.event.id,
            )

        return changed_fields

    def has_editable_fields(self, event: Event) -> bool:
        return any([
            event.has_rides,
            event.ride_leaders_wanted,
            event.ask_first_time_attendee,
            event.requires_emergency_contact,
        ])

    def is_registration_editable(self, registration: Registration) -> tuple[bool, str | None]:
        refusal = find_edit_refusal(registration.event, RegistrationState(registration.state))
        if refusal is None and not self.has_editable_fields(registration.event):
            refusal = 'This event has no editable registration details.'
        return refusal is None, refusal

    def mark_editable(self, registrations: list[Registration]) -> list[Registration]:
        for registration in registrations:
            registration.editable = self.is_registration_editable(registration)[0]
        return registrations

    def is_registration_withdrawable(self, registration: Registration) -> tuple[bool, str | None]:
        refusal = find_withdrawal_refusal(registration.event, RegistrationState(registration.state))
        return refusal is None, refusal

    def mark_withdrawable(self, registrations: list[Registration]) -> list[Registration]:
        for registration in registrations:
            registration.withdrawable = self.is_registration_withdrawable(registration)[0]
        return registrations

    def is_membership_answer_missing(self, registration: Registration) -> bool:
        return (
            registration.event.ask_prospective_member
            and registration.prospective_member == Registration.ProspectiveMember.NOT_APPLICABLE
        )

    def _editable_fields(self, registration: Registration,
                         registration_detail: RegistrationDetail) -> dict[str, object]:
        event = registration.event
        fields: dict[str, object] = {}

        if event.has_rides:
            fields['ride'] = registration_detail.ride
            fields['speed_range_preference'] = registration_detail.speed_range_preference

        if event.ride_leaders_wanted:
            fields['ride_leader_preference'] = registration_detail.ride_leader_preference

        if event.ask_first_time_attendee:
            fields['first_time_attendee'] = registration_detail.first_time_attendee

        if self.is_membership_answer_missing(registration):
            fields['prospective_member'] = registration_detail.prospective_member

        if event.requires_emergency_contact:
            fields['emergency_contact_name'] = registration_detail.emergency_contact_name
            fields['emergency_contact_phone'] = registration_detail.emergency_contact_phone

        return fields

    def edit_registration(self, registration: Registration, user: User,
                          registration_detail: RegistrationDetail) -> list[str]:
        with transaction.atomic():
            current = self._lock_registration(registration)
            allowed, reason = self.is_registration_editable(current)

            if not allowed:
                raise ValueError(reason)

            self._refuse_changed_requirements(registration.event, current.event)
            if current.event.has_rides:
                self._refuse_unavailable_choices(
                    current.event, registration_detail.ride, registration_detail.speed_range_preference, current)

            fields = self._editable_fields(current, registration_detail)
            changed_fields = self._apply_registration_changes(current, user, 'registration_edited', fields)

        if changed_fields:
            logger.info(
                "User %d changed %s on registration %d for event %s (id=%d)",
                user.id, changed_fields, registration.id,
                registration.event.name, registration.event.id,
            )

        return changed_fields

    def _send_withdrawal_email(self, registration: Registration,
                               withdrawn_by_organizer: bool = True) -> None:
        self._send_email_about_saved_change(
            registration, 'withdrawal', f"Registration withdrawn for {registration.event.name}",
            withdrawn_by_organizer=withdrawn_by_organizer)

    def is_registration_allowed(self, event: Event) -> tuple[bool, str | None]:
        refusal = find_sign_up_refusal(event)
        return refusal is None, refusal
