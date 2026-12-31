from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from js_asset import importmap

from backoffice.services.event_service import EventService
from web.manage_forms import EventForm
from web.views.manage.access import management_page
from web.views.manage.events import get_managed_event


@management_page
def event_create(request: HttpRequest) -> HttpResponse:
    form = EventForm(request.POST or None)

    if form.is_valid():
        event = EventService().create_event(form.cleaned_data, request.user)
        messages.success(request, 'The event is saved as a draft. Add its rides, then publish it.')
        return redirect('manage:event_detail', event_id=event.id)

    return render(request, 'web/manage/events/create.html', {'form': form, 'importmap': str(importmap)})


@management_page
def event_edit(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    service = EventService()
    has_registrations = service.has_registrations(event)
    form = EventForm(request.POST or None, instance=event, has_registrations=has_registrations)

    if form.is_valid():
        try:
            service.update_event(event, form.changes, request.user)
        except (ValueError, ValidationError):
            messages.error(
                request, 'Nothing was saved, because the event changed while you were editing it. Please try again.')
            return redirect('manage:event_edit', event_id=event.id)

        messages.success(request, 'The event is saved.' if form.changes else 'There was nothing to change.')
        return redirect('manage:event_detail', event_id=event.id)

    return render(request, 'web/manage/events/edit.html', {
        'event': get_managed_event(event_id),
        'form': form,
        'has_registrations': has_registrations,
        'importmap': str(importmap),
    })
