import logging

from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.http import HttpResponse, HttpRequest, HttpResponseRedirect, HttpResponseBadRequest, QueryDict
from django.shortcuts import render, get_object_or_404, redirect
from waffle import flag_is_active

from backoffice.models import Event, Registration
from backoffice.services.membership_service import MembershipService
from backoffice.services.rate_limit_service import REGISTRATION_PER_ADDRESS, REGISTRATION_PER_EMAIL
from backoffice.services.registration_service import (
    EventChangedError, RegistrationService, RegistrationDetail, RegistrationResult,
)
from backoffice.services.request_service import RequestService
from backoffice.services.user_service import UserDetail, UserService
from backoffice.utils import lower_email
from web.forms import EVENT_CHANGED_MESSAGE, RegistrationForm, RegistrationEditForm, MembershipNumberForm, bool_to_yes_no
from web.rate_limiting import limit_requests
from web.utils import safe_redirect_target

logger = logging.getLogger(__name__)


def registration_submitted(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_object_or_404(Event.objects.not_archived(), id=event_id)

    return render(request, 'web/registrations/submitted.html', {
        'event': event,
    })


def registration_verification_sent(request: HttpRequest) -> HttpResponse:
    return render(request, 'web/registrations/verification_sent.html')


def registration_verify(request: HttpRequest) -> HttpResponse:
    token = request.GET.get('token')
    if not token:
        return render(request, 'web/registrations/verification_failed.html', {'reason': 'invalid'})

    service = RegistrationService()
    registration, error = service.verify_registration(token)

    if error:
        return render(request, 'web/registrations/verification_failed.html', {'reason': error})

    if service.email_matches_account(registration):
        login(request, registration.user, backend='django.contrib.auth.backends.ModelBackend')
    return render(request, 'web/registrations/verification_success.html', {
        'registration': registration,
    })


CONTACT_FIELDS = ('first_name', 'last_name', 'email', 'phone')
EMERGENCY_CONTACT_FIELDS = ('emergency_contact_name', 'emergency_contact_phone')


def _is_section_collapsed(form: RegistrationForm, field_names: tuple, initial_data: dict) -> bool:
    if not all(initial_data.get(name) for name in field_names):
        return False
    if form.is_bound and any(name in form.errors for name in field_names):
        return False
    return True


def _get_registration_detail(form: RegistrationForm | RegistrationEditForm) -> RegistrationDetail:
    ride_leader_raw = form.cleaned_data.get('ride_leader_preference')
    first_time_raw = form.cleaned_data.get('first_time_attendee')
    prospective_member_raw = form.cleaned_data.get('prospective_member')
    return RegistrationDetail(
        ride=form.cleaned_data.get('ride'),
        speed_range_preference=form.cleaned_data.get('speed_range_preference'),
        emergency_contact_name=form.cleaned_data.get('emergency_contact_name'),
        emergency_contact_phone=form.cleaned_data.get('emergency_contact_phone'),
        ride_leader_preference=bool_to_yes_no(ride_leader_raw, Registration.RideLeaderPreference)
        if 'ride_leader_preference' in form.cleaned_data else None,
        first_time_attendee=bool_to_yes_no(first_time_raw, Registration.FirstTimeAttendee)
        if 'first_time_attendee' in form.cleaned_data else None,
        prospective_member=bool_to_yes_no(prospective_member_raw, Registration.ProspectiveMember)
        if 'prospective_member' in form.cleaned_data else None,
    )


def _get_user_details(form: RegistrationForm) -> UserDetail:
    return UserDetail(
        first_name=form.cleaned_data['first_name'],
        last_name=form.cleaned_data['last_name'],
        email=form.cleaned_data['email'],
        phone=form.cleaned_data['phone'],
        emergency_contact_name=form.cleaned_data.get('emergency_contact_name', ''),
        emergency_contact_phone=form.cleaned_data.get('emergency_contact_phone', ''),
    )


def _with_new_contact_fields(request: HttpRequest, shown_form: RegistrationForm, initial_data: dict) -> QueryDict:
    data = request.POST.copy()
    for name in EMERGENCY_CONTACT_FIELDS:
        if name not in shown_form.fields:
            data[name] = initial_data.get(name) or ''
    return data


def registration_create(request: HttpRequest, event_id: int) -> HttpResponseRedirect | HttpResponse:
    event = get_object_or_404(Event.objects.not_archived(), id=event_id)
    registration_service = RegistrationService()

    user = request.user if request.user.is_authenticated else None

    if user and registration_service.has_completed_registration(user, event):
        logger.info(
            "Redirecting user %d away from registration form for event %s (id=%d); already registered",
            user.id, event.name, event.id,
        )
        return redirect('event_detail', event_id=event.id)

    allowed, reason = registration_service.is_registration_allowed(event)
    if not allowed:
        logger.warning("Registration not allowed", extra={'event': event, 'reason': reason})
        return HttpResponseBadRequest(reason)

    # OK, proceed
    request_service = RequestService()

    initial_data = {}
    if user:
        initial_data = {
            'first_name': user.first_name,
            'last_name': user.last_name,
            'email': user.email,
            'phone': user.profile.phone,
            'emergency_contact_name': user.profile.emergency_contact_name,
            'emergency_contact_phone': user.profile.emergency_contact_phone,
        }

    form = RegistrationForm(request.POST or None, event=event, user=user, initial=initial_data)

    if request.method == 'POST':
        if form.is_valid():
            if user is None:
                limited = limit_requests(
                    request,
                    per_address=REGISTRATION_PER_ADDRESS,
                    per_account=REGISTRATION_PER_EMAIL,
                    accounts=[lower_email(form.cleaned_data['email'])],
                )
                if limited:
                    return limited

            request_detail = request_service.extract_details(request)
            user_detail = _get_user_details(form)
            if user and user.email:
                user_detail.email = user.email
            try:
                result = registration_service.register(
                    user_detail=user_detail,
                    registration_detail=_get_registration_detail(form),
                    event=event,
                    request_detail=request_detail,
                    acting_user=request.user if request.user.is_authenticated else None)
            except EventChangedError:
                event = get_object_or_404(Event.objects.not_archived(), id=event_id)
                form = RegistrationForm(
                    _with_new_contact_fields(request, form, initial_data), event=event, user=user,
                    initial=initial_data)
                form.add_error(None, EVENT_CHANGED_MESSAGE)
                result = None

            if request.user.is_authenticated:
                request.user.refresh_from_db()
                update_session_auth_hash(request, request.user)

            if result is None:
                return _render_registration_form(request, event, form, initial_data)

            if result == RegistrationResult.UNAVAILABLE:
                return redirect('event_detail', event_id=event.id)

            if result == RegistrationResult.VERIFICATION_REQUIRED:
                return redirect('registration_verification_sent')

            if result == RegistrationResult.DUPLICATE:
                if request.user.is_authenticated:
                    return redirect('registration_submitted', event_id=event.id)
                return redirect('registration_verification_sent')

            if (flag_is_active(request, 'capture_membership_number')
                    and event.requires_membership):
                user_service = UserService()
                registered_user = user_service.find_by_email(user_detail.email).unwrap()
                membership_service = MembershipService()
                if request.user.is_authenticated and membership_service.has_current_membership_number(registered_user):
                    return redirect('registration_submitted', event_id=event.id)
                request.session['membership_capture_user_id'] = registered_user.id
                return redirect('membership_number_capture', event_id=event.id)

            return redirect('registration_submitted', event_id=event.id)

    return _render_registration_form(request, event, form, initial_data)


def _render_registration_form(request: HttpRequest, event: Event, form: RegistrationForm,
                              initial_data: dict) -> HttpResponse:
    selected_ride_id = None

    if request.method == 'POST' and 'ride' in request.POST and request.POST['ride']:
        try:
            selected_ride_id = int(request.POST['ride'])
        except (ValueError, TypeError):
            pass

    return render(request, 'web/events/registration.html', {
        'event': event,
        'form': form,
        'selected_ride_id': selected_ride_id,
        'contact_collapsed': _is_section_collapsed(form, CONTACT_FIELDS, initial_data),
        'emergency_collapsed': (
            'emergency_contact_name' in form.fields
            and _is_section_collapsed(form, EMERGENCY_CONTACT_FIELDS, initial_data)
        ),
        'has_event_fields': any(
            name not in CONTACT_FIELDS + EMERGENCY_CONTACT_FIELDS for name in form.fields
        ),
    })


def _submitted_selection(request: HttpRequest, field_name: str, current_id: int | None) -> int | None:
    if request.method != 'POST' or field_name not in request.POST:
        return current_id

    try:
        return int(request.POST[field_name])
    except (ValueError, TypeError):
        return None


def _get_edit_initial(registration: Registration) -> dict:
    initial = {
        'ride': registration.ride_id,
        'speed_range_preference': registration.speed_range_preference_id,
        'emergency_contact_name': registration.emergency_contact_name,
        'emergency_contact_phone': registration.emergency_contact_phone,
    }

    if registration.event.ride_leaders_wanted:
        initial['ride_leader_preference'] = (
            registration.ride_leader_preference == Registration.RideLeaderPreference.YES
        )

    if registration.event.ask_first_time_attendee:
        initial['first_time_attendee'] = (
            registration.first_time_attendee == Registration.FirstTimeAttendee.YES
        )

    return initial


@login_required
def registration_edit(request: HttpRequest, registration_id: int) -> HttpResponseRedirect | HttpResponse:
    registration = get_object_or_404(
        Registration.objects.exclude(event__state=Event.STATE_ARCHIVED).select_related('event'),
        id=registration_id,
        user=request.user,
    )

    registration_service = RegistrationService()
    allowed, reason = registration_service.is_registration_editable(registration)

    if not allowed:
        logger.warning(
            "Registration edit not allowed",
            extra={'registration': registration.id, 'reason': reason},
        )
        return redirect('profile')

    event = registration.event
    redirect_target = safe_redirect_target(request)
    form = RegistrationEditForm(
        request.POST or None,
        event=event,
        registration=registration,
        initial=_get_edit_initial(registration),
    )

    if request.method == 'POST' and form.is_valid():
        try:
            registration_service.edit_registration(
                registration, request.user, _get_registration_detail(form)
            )
            return redirect(redirect_target or 'profile')
        except EventChangedError:
            registration = get_object_or_404(Registration.objects.select_related('event'), id=registration.id)
            event = registration.event
            form = RegistrationEditForm(
                request.POST, event=event, registration=registration, initial=_get_edit_initial(registration))
            form.add_error(None, EVENT_CHANGED_MESSAGE)
        except ValidationError as error:
            form.add_error(None, error.messages)
        except ValueError:
            logger.info("Registration %d could no longer be edited", registration.id)
            return redirect('profile')

    selected_ride_id = _submitted_selection(request, 'ride', registration.ride_id)
    selected_speed_range_id = _submitted_selection(
        request, 'speed_range_preference', registration.speed_range_preference_id
    )

    return render(request, 'web/registrations/edit.html', {
        'event': event,
        'registration': registration,
        'form': form,
        'selected_ride_id': selected_ride_id,
        'selected_speed_range_id': selected_speed_range_id,
        'next': redirect_target,
        'has_event_fields': any(
            name not in EMERGENCY_CONTACT_FIELDS for name in form.fields
        ),
    })


def membership_number_capture(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_object_or_404(Event.objects.not_archived(), id=event_id)

    if not flag_is_active(request, 'capture_membership_number') or not event.requires_membership:
        return redirect('registration_submitted', event_id=event.id)

    user_id = request.session.get('membership_capture_user_id')

    if not user_id:
        return redirect('registration_submitted', event_id=event.id)

    if request.method == 'POST':
        # Skip button bypasses validation and cleans up session
        if 'skip' in request.POST:
            request.session.pop('membership_capture_user_id', None)
            return redirect('registration_submitted', event_id=event.id)

        form = MembershipNumberForm(request.POST)
        if form.is_valid():
            user = get_object_or_404(User, id=user_id)
            membership_service = MembershipService()
            if not membership_service.has_current_membership_number(user):
                membership_service.save_membership_number(user, form.cleaned_data['membership_number'])
            request.session.pop('membership_capture_user_id', None)
            return redirect('registration_submitted', event_id=event.id)
    else:
        form = MembershipNumberForm()

    return render(request, 'web/registrations/membership_number.html', {
        'event': event,
        'form': form,
    })
