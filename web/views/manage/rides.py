from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from js_asset import importmap

from backoffice.models import Event, Ride
from backoffice.services.ride_service import RideService
from web.manage_forms import RideForm
from web.views.manage.access import event_button, management_page
from web.views.manage.events import get_managed_event


def _refuse(request: HttpRequest, event: Event) -> HttpResponse:
    messages.error(request, 'Nothing was changed, because someone else changed this ride just now. Please try again.')
    return redirect('manage:event_detail', event_id=event.id)


def _get_ride(event: Event, ride_id: int, deleted: bool = False) -> Ride:
    return get_object_or_404(Ride, event=event, id=ride_id, deleted=deleted)


def _edit(request: HttpRequest, event: Event, ride: Ride) -> HttpResponse:
    is_new = ride.pk is None
    form = RideForm(request.POST or None, instance=ride)

    if form.is_valid():
        try:
            if is_new:
                RideService().create_ride(form.instance, form.cleaned_data['speed_ranges'], request.user)
            else:
                RideService().update_ride(ride, form.changes, request.user)
        except (ValueError, ValidationError, IntegrityError):
            return _refuse(request, event)

        if is_new or form.changes:
            messages.success(request, f'{form.instance.name} is {"added" if is_new else "saved"}.')
        else:
            messages.success(request, 'There was nothing to change.')
        return redirect('manage:event_detail', event_id=event.id)

    return render(request, 'web/manage/rides/form.html', {
        'event': event,
        'form': form,
        'is_new': is_new,
        'importmap': str(importmap),
        'registration_count': 0 if is_new else RideService().count_registrations(ride),
    })


@management_page
def ride_create(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    return _edit(request, event, Ride(event=event))


@management_page
def ride_edit(request: HttpRequest, event_id: int, ride_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    return _edit(request, event, _get_ride(event, ride_id))


@event_button
def ride_move(request: HttpRequest, event_id: int, ride_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    offset = {'up': -1, 'down': 1}.get(request.POST.get('direction'), 0)
    ride = _get_ride(event, ride_id)
    try:
        RideService().move_ride(ride, offset)
    except ValueError:
        return _refuse(request, event)
    return redirect('manage:event_detail', event_id=event.id)


@management_page
def ride_remove(request: HttpRequest, event_id: int, ride_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    ride = _get_ride(event, ride_id)

    if request.method == 'POST':
        try:
            RideService().remove_ride(ride, request.user)
        except ValueError:
            return _refuse(request, event)
        messages.success(request, f'{ride.name} is removed.')
        return redirect('manage:event_detail', event_id=event.id)

    return render(request, 'web/manage/rides/remove.html', {
        'event': event,
        'ride': ride,
        'is_last_ride': RideService().is_last_ride(ride),
        'registration_count': RideService().count_registrations(ride),
    })


@event_button
def ride_restore(request: HttpRequest, event_id: int, ride_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    ride = _get_ride(event, ride_id, deleted=True)
    try:
        RideService().restore_ride(ride, request.user)
    except ValueError:
        return _refuse(request, event)
    messages.success(request, f'{ride.name} is back.')
    return redirect('manage:event_detail', event_id=event.id)
