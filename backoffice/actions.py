from django.contrib import messages
from django.contrib.admin import ModelAdmin
from django.db import transaction
from django.db.models import QuerySet
from django.http import HttpRequest
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.utils import timezone
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.core.exceptions import ValidationError

from django_fsm import TransitionNotAllowed

from audit.services import AuditService
from backoffice.services.event_service import EventService
from backoffice.forms import EventDuplicationFormSet, EventRescheduleForm


def _describe_notifications(count: int) -> str:
    if count == 0:
        return 'There were no riders to notify.'
    if count == 1:
        return '1 rider is being notified by email.'
    return f'{count} riders are being notified by email.'


def _cancel_confirmation_page(admin: ModelAdmin, request: HttpRequest, query_set: QuerySet,
                              cancellation_reason: str = '', error: str = ''):
    context = {
        'title': 'Cancel selected events',
        'queryset': query_set,
        'opts': admin.model._meta,
        'action_checkbox_name': ACTION_CHECKBOX_NAME,
        'cancellation_reason': cancellation_reason,
        'error': error,
    }

    return TemplateResponse(request, 'admin/backoffice/event/cancel_selected.html', context)


def cancel_event(admin: ModelAdmin, request: HttpRequest, query_set: QuerySet):
    if request.method == 'POST' and 'post' in request.POST:
        cancellation_reason = request.POST.get('cancellation_reason', '').strip()

        if not cancellation_reason:
            return _cancel_confirmation_page(
                admin, request, query_set,
                error='A cancellation reason is required.',
            )

        cancel_count = 0
        notification_count = 0
        skipped = []
        for event in query_set:
            try:
                notification_count += EventService().cancel_event(event, cancellation_reason, request.user)
            except TransitionNotAllowed:
                skipped.append(event.name)
                continue

            cancel_count += 1

        if skipped:
            admin.message_user(
                request,
                f"Could not cancel: {', '.join(skipped)}. Only live events can be cancelled.",
                messages.ERROR,
            )

        if cancel_count == 1:
            message = f"1 event was successfully cancelled. {_describe_notifications(notification_count)}"
        elif cancel_count > 1:
            message = (
                f"{cancel_count} events were successfully cancelled. "
                f"{_describe_notifications(notification_count)}"
            )
        else:
            return redirect('admin:backoffice_event_changelist')

        admin.message_user(request, message, messages.SUCCESS)
        return redirect('admin:backoffice_event_changelist')

    return _cancel_confirmation_page(admin, request, query_set)


cancel_event.short_description = "Cancel selected events"


def _reschedule_page(admin: ModelAdmin, request: HttpRequest, query_set: QuerySet, event, form):
    context = {
        'title': 'Reschedule event',
        'queryset': query_set,
        'event': event,
        'form': form,
        'opts': admin.model._meta,
        'action_checkbox_name': ACTION_CHECKBOX_NAME,
    }

    return TemplateResponse(request, 'admin/backoffice/event/reschedule_selected.html', context)


def reschedule_event(admin: ModelAdmin, request: HttpRequest, query_set: QuerySet):
    events = list(query_set)

    if len(events) != 1:
        admin.message_user(
            request,
            'Select exactly one event to reschedule.',
            messages.ERROR,
        )
        return redirect('admin:backoffice_event_changelist')

    event = events[0]

    if not event.reschedulable:
        admin.message_user(
            request,
            f"Could not reschedule {event.name}. Only draft, announced and live events can be rescheduled.",
            messages.ERROR,
        )
        return redirect('admin:backoffice_event_changelist')

    if request.method == 'POST' and 'post' in request.POST:
        form = EventRescheduleForm(request.POST, event=event)

        if form.is_valid():
            notify_registrants = form.cleaned_data['notify_registrants']
            try:
                notification_count = EventService().reschedule_event(
                    event,
                    starts_at=form.cleaned_data['starts_at'],
                    ends_at=form.cleaned_data['ends_at'],
                    registration_closes_at=form.cleaned_data['registration_closes_at'],
                    reason=form.cleaned_data['reschedule_reason'],
                    actor=request.user,
                    notify_registrants=notify_registrants,
                )
            except (ValueError, ValidationError):
                admin.message_user(
                    request,
                    f"{event.name} was changed by someone else at the same time, or this form was sent twice. "
                    f"Check the event before trying again.",
                    messages.ERROR,
                )
                return redirect('admin:backoffice_event_changelist')

            if notify_registrants:
                message = f"{event.name} was rescheduled. {_describe_notifications(notification_count)}"
            elif notification_count:
                message = (
                    f"{event.name} was rescheduled. {_describe_notifications(notification_count)} "
                    f"They were still waiting to hear about an earlier change."
                )
            else:
                message = f"{event.name} was rescheduled. No notifications were sent."

            admin.message_user(request, message, messages.SUCCESS)
            return redirect('admin:backoffice_event_changelist')

        return _reschedule_page(admin, request, query_set, event, form)

    form = EventRescheduleForm(
        event=event,
        initial={
            'starts_at': event.starts_at,
            'ends_at': event.ends_at,
            'registration_closes_at': event.registration_closes_at,
        },
    )

    return _reschedule_page(admin, request, query_set, event, form)


reschedule_event.short_description = "Reschedule selected event"


def _duplicate_page(admin: ModelAdmin, request: HttpRequest, query_set: QuerySet, formset):
    events_by_id = {str(event.pk): event for event in query_set}
    context = {
        'title': 'Duplicate selected events',
        'queryset': query_set,
        'opts': admin.model._meta,
        'action_checkbox_name': ACTION_CHECKBOX_NAME,
        'formset': formset,
        'forms_with_events': [(form, events_by_id.get(str(form['event_id'].value()))) for form in formset],
    }

    return TemplateResponse(request, 'admin/backoffice/event/duplicate_selected.html', context)


def duplicate_event(admin: ModelAdmin, request: HttpRequest, query_set: QuerySet):
    if request.method == 'POST' and 'post' in request.POST:
        formset = EventDuplicationFormSet(request.POST)

        if formset.is_valid():
            service = EventService()
            duplicate_count = 0

            events_by_id = {event.pk: event for event in query_set}

            with transaction.atomic():
                for form in formset:
                    source_event = events_by_id.get(form.cleaned_data['event_id'])
                    if source_event:
                        new_event = service.duplicate_event(
                            source_event, form.cleaned_data['new_name'], form.cleaned_data['new_date'])
                        AuditService().log(request.user, 'duplicated', target=new_event)
                        duplicate_count += 1

            if duplicate_count == 1:
                message = "1 event was successfully duplicated."
            else:
                message = f"{duplicate_count} events were successfully duplicated."

            admin.message_user(request, message, messages.SUCCESS)
            return redirect('admin:backoffice_event_changelist')

        if formset.management_form.is_valid():
            return _duplicate_page(admin, request, query_set, formset)

    return _duplicate_page(admin, request, query_set, EventDuplicationFormSet(initial=[
        {
            'event_id': event.pk,
            'new_name': event.name,
            'new_date': timezone.localtime(event.starts_at).strftime('%Y-%m-%d'),
        }
        for event in query_set
    ]))


duplicate_event.short_description = "Duplicate selected events"

def _archive_confirmation_page(admin: ModelAdmin, request: HttpRequest, query_set: QuerySet,
                               archival_reason: str = '', error: str = ''):
    context = {
        'title': 'Archive selected events',
        'queryset': query_set,
        'opts': admin.model._meta,
        'action_checkbox_name': ACTION_CHECKBOX_NAME,
        'archival_reason': archival_reason,
        'error': error,
    }

    return TemplateResponse(request, 'admin/backoffice/event/archive_selected.html', context)


def archive_event(admin: ModelAdmin, request: HttpRequest, query_set: QuerySet):
    if request.method == 'POST' and 'post' in request.POST:
        archival_reason = request.POST.get('archival_reason', '').strip()

        if not archival_reason:
            return _archive_confirmation_page(
                admin, request, query_set,
                error='An archival reason is required.',
            )

        archive_count = 0
        already_archived = []
        blocked = []
        for event in query_set:
            if event.archived:
                already_archived.append(event.name)
                continue

            try:
                event.archival_reason = archival_reason
                event.archive()
                event.save()
            except TransitionNotAllowed:
                blocked.append(event.name)
                continue

            AuditService().log(request.user, 'archived', target=event)

            archive_count += 1

        if already_archived:
            admin.message_user(
                request,
                f"Already archived: {', '.join(already_archived)}. "
                f"Archiving cannot be repeated or undone.",
                messages.WARNING,
            )

        if blocked:
            admin.message_user(
                request,
                f"Could not archive: {', '.join(blocked)}. "
                f"Events with confirmed registrations must be cancelled before they can be archived.",
                messages.ERROR,
            )

        if archive_count == 1:
            message = "1 event was successfully archived."
        elif archive_count > 1:
            message = f"{archive_count} events were successfully archived."
        else:
            return redirect('admin:backoffice_event_changelist')

        admin.message_user(request, message, messages.SUCCESS)
        return redirect('admin:backoffice_event_changelist')

    return _archive_confirmation_page(admin, request, query_set)


archive_event.short_description = "Archive selected events"
