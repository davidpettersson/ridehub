from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.views.decorators.cache import never_cache

from backoffice.services.rate_limit_service import ADMIN_LOGIN_PER_ACCOUNT, ADMIN_LOGIN_PER_ADDRESS
from backoffice.services.user_service import UserService
from web.rate_limiting import limit_requests


def _submitted_accounts(request: HttpRequest) -> list[str]:
    try:
        username = AdminAuthenticationForm.base_fields['username'].clean(request.POST.get('username'))
    except ValidationError:
        return []

    account_ids = UserService().fetch_password_sign_in_accounts(username)
    if not account_ids:
        return [f'unknown:{username.lower()}']
    return [f'user:{account_id}' for account_id in account_ids]


@never_cache
def admin_login(request: HttpRequest) -> HttpResponse:
    if request.method == 'POST':
        limited = limit_requests(
            request,
            per_address=ADMIN_LOGIN_PER_ADDRESS,
            per_account=ADMIN_LOGIN_PER_ACCOUNT,
            accounts=_submitted_accounts(request),
        )
        if limited:
            return limited

    return admin.site.login(request)
