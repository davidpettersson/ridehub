import logging
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import format_html
from django.views.decorators.cache import never_cache
from django_tables2 import RequestConfig

from backoffice.models import Event, Registration
from backoffice.services.contact_access_service import ContactAccessService
from backoffice.services.management_access_service import ManagementAccessService
from backoffice.services.registration_history_service import RegistrationHistoryService
from backoffice.services.registration_service import (
    EventChangedError, EventClosedError, RegistrationDetail, RegistrationService, StaffAddition,
)
from backoffice.services.user_service import UserDetail
from web.filters import RegistrationFilter
from web.forms import EVENT_CHANGED_MESSAGE, StaffRegistrationForm, bool_to_yes_no
from web.tables import RegistrationTable

logger = logging.getLogger(__name__)


def _registration_management(view):
    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs) -> HttpResponse:
        access = ManagementAccessService()
        if not access.can_manage(request.user):
            raise PermissionDenied
        if not access.can_manage_registrations(request.user):
            return render(request, 'web/registrations/no_management_access.html', status=403)
        return view(request, *args, **kwargs)

    return never_cache(login_required(wrapper))


def _explain_addition(request: HttpRequest, addition: StaffAddition) -> None:
    if not addition.had_signed_up:
        return

    if addition.replaced is None:
        messages.success(request, 'This rider had already signed up with the same details. They are confirmed now.')
        return

    messages.warning(request, format_html(
        'This rider had already signed up. They are confirmed now, and what you entered replaced their answers: {}. '
        '<a href="{}" class="alert-link">See the history</a>',
        RegistrationHistoryService().describe_change(addition.replaced, addition.registration),
        reverse('staff_registration_history', args=[addition.registration.event_id, addition.registration.id]),
    ))


@_registration_management
def event_registrations_manage(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_object_or_404(Event.objects.not_archived(), id=event_id)

    if event.external_registration_url:
        return redirect('event_detail', event_id=event.id)

    registrations = Registration.objects.filter(
        event_id=event_id,
        state__in=[Registration.STATE_CONFIRMED, Registration.STATE_UNVERIFIED],
    ).select_related(
        'ride', 'speed_range_preference', 'user'
    ).order_by(
        'ride__ordering', 'speed_range_preference__lower_limit',
        'last_name', 'first_name'
    )

    registration_filter = RegistrationFilter(
        request.GET, queryset=registrations, event=event
    )

    exclude_columns = []
    if not event.ask_first_time_attendee:
        exclude_columns.append('first_time_attendee')
    if not event.ask_prospective_member:
        exclude_columns.append('prospective_member')

    shown = registration_filter.qs
    has_emergency_contacts = shown.exclude(emergency_contact_name='', emergency_contact_phone='').exists()
    emergency_contacts_shown = request.method == 'POST' and has_emergency_contacts
    table = RegistrationTable(
        shown, exclude=exclude_columns, emergency_contacts_shown=emergency_contacts_shown)
    RequestConfig(request, paginate=False).configure(table)

    listed_ids = [row.record.id for row in table.rows]
    contact_access = ContactAccessService()
    contact_access.log_registrations_listed(request.user, event, listed_ids)
    if emergency_contacts_shown:
        contact_access.log_emergency_contacts_shown(request.user, event, listed_ids)

    context = {
        'event': event,
        'table': table,
        'filter': registration_filter,
        'filter_clear_url': reverse('event_registrations_manage', args=[event_id]),
        'registrations_available': True,
        'emergency_contacts_shown': emergency_contacts_shown,
        'can_show_emergency_contacts': has_emergency_contacts and not emergency_contacts_shown,
        'withdrawn': Registration.objects.filter(
            event=event, state=Registration.STATE_WITHDRAWN).order_by('-withdrawn_at', '-id'),
        'has_ride_leaders': registrations.filter(
            ride_leader_preference=Registration.RideLeaderPreference.YES,
            state=Registration.STATE_CONFIRMED,
        ).exists(),
    }

    return render(request, 'web/events/registrations_manage.html', context)


@_registration_management
def staff_registration_add(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_object_or_404(Event.objects.not_archived(), id=event_id)

    if event.external_registration_url or event.cancelled:
        return redirect('event_detail', event_id=event.id)

    if request.method == 'POST':
        form = StaffRegistrationForm(request.POST, event=event)
        if form.is_valid():
            data = form.cleaned_data
            service = RegistrationService()

            user_detail = UserDetail(
                first_name=data['first_name'],
                last_name=data['last_name'],
                email=data['email'],
                phone=str(data['phone']),
                emergency_contact_name=data.get('emergency_contact_name', ''),
                emergency_contact_phone=data.get('emergency_contact_phone', ''),
            )

            registration_detail = RegistrationDetail(
                ride=data.get('ride'),
                ride_leader_preference=bool_to_yes_no(data.get('ride_leader_preference'), Registration.RideLeaderPreference)
                if 'ride_leader_preference' in data else None,
                speed_range_preference=data.get('speed_range_preference'),
                emergency_contact_name=data.get('emergency_contact_name', ''),
                emergency_contact_phone=data.get('emergency_contact_phone', ''),
                first_time_attendee=bool_to_yes_no(data.get('first_time_attendee'), Registration.FirstTimeAttendee)
                if 'first_time_attendee' in data else None,
                prospective_member=bool_to_yes_no(data.get('prospective_member'), Registration.ProspectiveMember)
                if 'prospective_member' in data else None,
            )

            try:
                result = service.staff_register(user_detail, registration_detail, event, request.user)
            except EventClosedError:
                return redirect('event_detail', event_id=event.id)
            except EventChangedError:
                event = get_object_or_404(Event.objects.not_archived(), id=event_id)
                form = StaffRegistrationForm(request.POST, event=event)
                form.add_error(None, EVENT_CHANGED_MESSAGE)
                result = None
            else:
                if result is None:
                    form.add_error(None, "This person already has an active registration for this event.")

            if result is not None:
                _explain_addition(request, result)
                return redirect('event_registrations_manage', event_id=event.id)
    else:
        form = StaffRegistrationForm(event=event)

    context = {
        'event': event,
        'form': form,
        'form_title': 'Add registration',
    }

    return render(request, 'web/events/registration_staff_form.html', context)


@_registration_management
def staff_registration_edit(request: HttpRequest, event_id: int, registration_id: int) -> HttpResponse:
    event = get_object_or_404(Event.objects.not_archived(), id=event_id)

    if event.external_registration_url:
        return redirect('event_detail', event_id=event.id)

    registration = get_object_or_404(Registration, id=registration_id, event=event)
    registration.event = event

    if request.method == 'POST':
        form = StaffRegistrationForm(request.POST, event=event, registration=registration)
        if form.is_valid():
            data = form.cleaned_data
            service = RegistrationService()

            fields = {
                'first_name': data['first_name'],
                'last_name': data['last_name'],
                'email': data['email'],
                'phone': str(data['phone']),
            }

            if 'ride' in data:
                fields['ride'] = data['ride']
            if 'speed_range_preference' in data:
                fields['speed_range_preference'] = data['speed_range_preference']
            if 'ride_leader_preference' in data:
                fields['ride_leader_preference'] = bool_to_yes_no(data['ride_leader_preference'], Registration.RideLeaderPreference)
            if 'first_time_attendee' in data:
                fields['first_time_attendee'] = bool_to_yes_no(data['first_time_attendee'], Registration.FirstTimeAttendee)
            if 'prospective_member' in data:
                fields['prospective_member'] = bool_to_yes_no(data['prospective_member'], Registration.ProspectiveMember)
            if 'emergency_contact_name' in data:
                fields['emergency_contact_name'] = data['emergency_contact_name']
            if 'emergency_contact_phone' in data:
                fields['emergency_contact_phone'] = data['emergency_contact_phone']

            try:
                service.staff_update_registration(registration, request.user, **fields)
                return redirect('event_registrations_manage', event_id=event.id)
            except EventChangedError:
                event = get_object_or_404(Event.objects.not_archived(), id=event_id)
                registration = get_object_or_404(Registration, id=registration_id, event=event)
                form = StaffRegistrationForm(request.POST, event=event, registration=registration)
                form.add_error(None, EVENT_CHANGED_MESSAGE)
            except ValidationError as error:
                form.add_error(None, error.messages)
    else:
        initial = {
            'first_name': registration.first_name,
            'last_name': registration.last_name,
            'email': registration.email,
            'phone': registration.phone,
            'ride': registration.ride_id,
            'speed_range_preference': registration.speed_range_preference_id,
            'emergency_contact_name': registration.emergency_contact_name,
            'emergency_contact_phone': registration.emergency_contact_phone,
        }
        if event.ride_leaders_wanted:
            initial['ride_leader_preference'] = registration.ride_leader_preference == Registration.RideLeaderPreference.YES
        if event.ask_first_time_attendee:
            initial['first_time_attendee'] = registration.first_time_attendee == Registration.FirstTimeAttendee.YES
        if event.ask_prospective_member:
            initial['prospective_member'] = registration.prospective_member == Registration.ProspectiveMember.YES
        form = StaffRegistrationForm(initial=initial, event=event, registration=registration)
        ContactAccessService().log_registration_opened(request.user, registration)

    context = {
        'event': event,
        'form': form,
        'form_title': 'Edit registration',
        'registration': registration,
    }

    return render(request, 'web/events/registration_staff_form.html', context)


@_registration_management
def staff_registration_withdraw(request: HttpRequest, event_id: int, registration_id: int) -> HttpResponse:
    event = get_object_or_404(Event.objects.not_archived(), id=event_id)

    if event.external_registration_url:
        return redirect('event_detail', event_id=event.id)

    if request.method != 'POST':
        return redirect('event_registrations_manage', event_id=event_id)

    registration = get_object_or_404(Registration, id=registration_id, event=event)

    service = RegistrationService()
    try:
        service.staff_withdraw(registration, request.user)
    except ValueError:
        logger.info("Registration %d could not be withdrawn", registration.id)

    return redirect('event_registrations_manage', event_id=event.id)


@_registration_management
def staff_registration_history(request: HttpRequest, event_id: int, registration_id: int) -> HttpResponse:
    event = get_object_or_404(Event.objects.not_archived(), id=event_id)

    if event.external_registration_url:
        return redirect('event_detail', event_id=event.id)

    registration = get_object_or_404(Registration, id=registration_id, event=event)

    return render(request, 'web/events/registration_history.html', {
        'event': event,
        'registration': registration,
        'history': RegistrationHistoryService().fetch_history(registration),
    })
