from django.core.paginator import Paginator
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from backoffice.models import Event
from backoffice.services.event_management_service import EventManagementService
from backoffice.services.event_notification_service import EventNotificationService
from backoffice.services.management_access_service import ManagementAccessService
from web.manage_forms import EventListFilterForm
from web.views.manage.access import management_page

EVENTS_PER_PAGE = 25


def get_managed_event(event_id: int) -> Event:
    return get_object_or_404(Event.objects.not_archived().select_related('program'), id=event_id)


@management_page
def index(request: HttpRequest) -> HttpResponse:
    return redirect('manage:event_list')


@management_page
def event_list(request: HttpRequest) -> HttpResponse:
    form = EventListFilterForm(request.GET)
    events = EventManagementService().fetch_events(**form.get_filters())

    return render(request, 'web/manage/events/list.html', {
        'form': form,
        'page': Paginator(events, EVENTS_PER_PAGE).get_page(request.GET.get('page')),
        'is_filtered': form.is_filtered,
    })


@management_page
def event_detail(request: HttpRequest, event_id: int) -> HttpResponse:
    event = get_managed_event(event_id)
    service = EventManagementService()
    registration_counts = service.count_registrations(event)
    takes_registrations = event.registration_enabled and not event.external_registration_url

    return render(request, 'web/manage/events/detail.html', {
        'event': event,
        'actions': service.fetch_actions(event),
        'notifications': EventNotificationService().summarize(event),
        'rides': event.active_rides.select_related('route').prefetch_related('speed_ranges'),
        'registration_counts': registration_counts,
        'can_manage_registrations': ManagementAccessService().can_manage_registrations(request.user),
        'shows_registrations': takes_registrations or registration_counts.total > 0,
        'removed_rides': event.ride_set.filter(deleted=True),
        'history': service.fetch_history(event),
    })
