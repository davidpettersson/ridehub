from collections.abc import Sequence
from math import ceil

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from backoffice.services.rate_limit_service import RateLimit, RateLimitService
from backoffice.services.request_service import RequestService


def limit_requests(request: HttpRequest, per_address: RateLimit, per_account: RateLimit | None = None,
                   accounts: Sequence[str] = ()) -> HttpResponse | None:
    service = RateLimitService()
    address = service.group_address(RequestService().fetch_trusted_address(request))

    seconds = service.seconds_until_allowed(per_address, address)
    if not seconds and per_account:
        seconds = max(
            (service.seconds_until_allowed(per_account, account) for account in accounts),
            default=0,
        )

    if not seconds:
        return None

    response = render(request, 'web/rate_limited.html', {'minutes': ceil(seconds / 60)}, status=429)
    response['Retry-After'] = str(seconds)
    return response
