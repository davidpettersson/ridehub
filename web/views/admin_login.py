from django.contrib import admin
from django.http import HttpRequest, HttpResponse
from django.views.decorators.cache import never_cache

from backoffice.services.rate_limit_service import ADMIN_LOGIN_PER_ADDRESS
from web.rate_limiting import limit_requests


@never_cache
def admin_login(request: HttpRequest) -> HttpResponse:
    if request.method == 'POST':
        limited = limit_requests(request, per_address=ADMIN_LOGIN_PER_ADDRESS)
        if limited:
            return limited

    return admin.site.login(request)
