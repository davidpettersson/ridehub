from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache

from backoffice.services.management_access_service import ManagementAccessService


def management_page(view):
    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs) -> HttpResponse:
        if not ManagementAccessService().can_manage(request.user):
            return render(request, 'web/manage/no_access.html', status=403)
        return view(request, *args, **kwargs)

    return never_cache(login_required(wrapper))


def event_button(view):
    @wraps(view)
    def wrapper(request: HttpRequest, event_id: int, *args, **kwargs) -> HttpResponse:
        if request.method != 'POST':
            return redirect('manage:event_detail', event_id=event_id)
        return view(request, event_id, *args, **kwargs)

    return management_page(wrapper)
