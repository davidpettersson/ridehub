from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django_fsm import TransitionNotAllowed

from backoffice.models import Event
from backoffice.services.event_management_service import EventManagementService
from backoffice.services.event_notification_service import EventNotificationService, describe_notifications
from backoffice.services.event_service import EventService
from web.manage_forms import ArchiveEventForm, CancelEventForm, DuplicateEventForm, RescheduleEventForm
from web.views.manage.access import event_button, management_page
from web.views.manage.events import get_managed_event

STATE_MESSAGES = {
    Event.STATE_LIVE: 'The event is published.',
    Event.STATE_ANNOUNCED: 'The event is announced. Riders can see it but not register.',
    Event.STATE_DRAFT: 'The event is a draft again. It is no longer listed, but anyone with the link can still see it.',
}


def _refuse(request: HttpRequest, event: Event, message: str) -> HttpResponse:
    messages.error(request, message)
    return redirect('manage:event_detail', event_id=event.id)


def _confirm(request: HttpRequest, event: Event, message: str) -> HttpResponse:
    messages.success(request, message)
    return redirect('manage:event_detail', event_id=event.id)


def _render_form(request: HttpRequest, event: Event, form, template: str) -> HttpResponse:
    return render(request, f'web/manage/events/{template}.html', {
        'event': event,
        'form': form,
        'registration_counts': EventManagementService().count_registrations(event),
        'notifications': EventNotificationService().summarize(event),
        'is_over': event.starts_at < timezone.now(),
    })


@event_button
def event_state(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    state = request.POST.get('state', '')
    if state in STATE_MESSAGES and state == event.state:
        return _confirm(request, event, STATE_MESSAGES[state])

    try:
        EventService().change_state(event, state, request.user)
    except (TransitionNotAllowed, ValueError):
        return _refuse(
            request, event,
            "The event couldn't be changed. Events with registered riders have to stay published or be cancelled.")

    return _confirm(request, event, STATE_MESSAGES[state])


@management_page
def event_cancel(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    if event.cancelled:
        return _confirm(request, event, 'The event is cancelled.')
    if not EventManagementService().fetch_actions(event).cancel:
        return _refuse(request, event, 'Only published events can be cancelled.')

    form = CancelEventForm(request.POST or None)
    if not form.is_valid():
        return _render_form(request, event, form, 'cancel')

    try:
        count = EventService().cancel_event(event, form.cleaned_data['reason'], request.user)
    except TransitionNotAllowed:
        return _refuse(request, event, 'This event was already changed. Check it before trying again.')

    messages.success(request, f'The event is cancelled. {describe_notifications(count)}')
    return redirect('manage:event_detail', event_id=event.id)


@management_page
def event_reschedule(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    if not event.reschedulable:
        return _refuse(request, event, 'Cancelled events cannot be rescheduled. Duplicate the event instead.')

    form = RescheduleEventForm(request.POST or None, event=event, initial={
        'starts_at': event.starts_at,
        'ends_at': event.ends_at,
        'registration_closes_at': event.registration_closes_at,
    })
    if not form.is_valid():
        return _render_form(request, event, form, 'reschedule')

    notify_registrants = form.cleaned_data['notify_registrants']
    try:
        count = EventService().reschedule_event(
            event,
            starts_at=form.cleaned_data['starts_at'],
            ends_at=form.cleaned_data['ends_at'],
            registration_closes_at=form.cleaned_data['registration_closes_at'],
            reason=form.cleaned_data['reschedule_reason'],
            actor=request.user,
            notify_registrants=notify_registrants,
        )
    except (ValueError, ValidationError):
        return _refuse(request, event, 'This event was already changed. Check it before trying again.')

    if notify_registrants:
        outcome = describe_notifications(count)
    elif count:
        outcome = f'{describe_notifications(count)} They were still waiting to hear about an earlier change.'
    else:
        outcome = 'No emails were sent.'

    messages.success(request, f'The event is rescheduled. {outcome}')
    return redirect('manage:event_detail', event_id=event.id)


@management_page
def event_duplicate(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    form = DuplicateEventForm(request.POST or None, initial={
        'name': event.name,
        'date': timezone.localtime(event.starts_at).date(),
    })
    if not form.is_valid():
        return _render_form(request, event, form, 'duplicate')

    new_event = EventService().duplicate_event(
        event, form.cleaned_data['name'], form.cleaned_data['date'], actor=request.user)

    messages.success(request, f'This is the new event. Its status is {new_event.get_state_display().lower()}.')
    return redirect('manage:event_detail', event_id=new_event.id)


@management_page
def event_archive(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    if not EventManagementService().fetch_actions(event).archive:
        return _refuse(request, event, 'Events with registered riders must be cancelled before they are archived.')

    form = ArchiveEventForm(request.POST or None)
    if not form.is_valid():
        return _render_form(request, event, form, 'archive')

    try:
        EventService().archive_event(event, form.cleaned_data['reason'], request.user)
    except TransitionNotAllowed:
        return _refuse(request, event, 'This event was already changed. Check it before trying again.')

    messages.success(request, f'{event.name} is archived.')
    return redirect('manage:event_list')


@event_button
def event_notifications_retry(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    count = EventNotificationService().retry_unsent(event)
    messages.success(
        request, describe_notifications(count) if count else 'Nobody is left to email, or the emails are being sent now.')
    return redirect('manage:event_detail', event_id=event.id)
