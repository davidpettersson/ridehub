from math import ceil

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from backoffice.services.rate_limit_service import RateLimit, RateLimitService
from backoffice.services.request_service import RequestService
from backoffice.utils import lower_email


def limit_requests(request: HttpRequest, per_address: RateLimit, per_email: RateLimit | None = None,
                   email: str | None = None) -> HttpResponse | None:
    service = RateLimitService()
    address = service.group_address(RequestService().fetch_trusted_address(request))

    seconds = service.seconds_until_allowed(per_address, address)
    if not seconds and per_email:
        seconds = service.seconds_until_allowed(per_email, lower_email(email))

    if not seconds:
        return None

    response = render(request, 'web/rate_limited.html', {'minutes': ceil(seconds / 60)}, status=429)
    response['Retry-After'] = str(seconds)
    return response
