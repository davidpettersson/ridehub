import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth import logout
from django.contrib.auth.models import User
from django.shortcuts import render, redirect
from django.urls import reverse
from django.views.generic import FormView
from sesame.utils import get_query_string
from sesame.views import LoginView as SesameLoginView

from backoffice.services.email_service import EmailService
from backoffice.services.rate_limit_service import LOGIN_LINK_PER_ADDRESS, LOGIN_LINK_PER_EMAIL
from web.forms import EmailLoginForm
from backoffice.utils import lower_email
from web.rate_limiting import limit_requests
from web.utils import get_sesame_max_age_minutes, is_sesame_one_time, get_absolute_url, safe_redirect_target

logger = logging.getLogger(__name__)


class LoginFormView(FormView):
    template_name = "web/login/login_form.html"
    form_class = EmailLoginForm

    def get_context_data(self, **kwargs) -> dict:
        return super().get_context_data(next_url=safe_redirect_target(self.request), **kwargs)

    def _get_user(self, email: str) -> User | None:
        User = get_user_model()
        try:
            return User.objects.get(email=email)
        except User.DoesNotExist:
            return None

    def _base_url(self) -> str:
        protocol = 'https' if getattr(settings, 'SECURE_SSL_REDIRECT', False) else 'http'
        return f"{protocol}://{settings.WEB_HOST}"

    def _create_link(self, user: User) -> str:
        link = f"{self._base_url()}{reverse('login')}"
        link += get_query_string(user)
        return link

    def _send_email(self, user: User, link: str) -> None:
        base_url = self._base_url()

        context = {
            'login_link': link,
            'base_url': base_url,
        }

        EmailService().send_email(
            template_name='login_link',
            context=context,
            subject="Login link",
            recipient_list=[user.email],
        )

    def _email_submitted(self, email: str) -> None:
        user = self._get_user(email)
        if user is None:
            # Ignore the case when no user is registered with this address.
            # Possible improvement: send an email telling them to register.
            logger.warning("Login link requested for an address without an account")
            return
        link = self._create_link(user)
        self._send_email(user, link)

    def form_valid(self, form):
        lowercase_email = lower_email(form.cleaned_data['email'])
        limited = limit_requests(
            self.request,
            per_address=LOGIN_LINK_PER_ADDRESS,
            per_account=LOGIN_LINK_PER_EMAIL,
            accounts=[lowercase_email],
        )
        if limited:
            return limited

        self._email_submitted(lowercase_email)
        return render(self.request, "web/login/login_email_sent.html")


class CustomLoginView(SesameLoginView):
    """Custom login view that handles expired/invalid tokens gracefully."""
    
    def dispatch(self, request, *args, **kwargs):
        try:
            return super().dispatch(request, *args, **kwargs)
        except Exception as e:
            # If we get any error (including 403 from invalid/expired token),
            # show a friendly error page
            logger.info(f"Login failed with sesame token: {e}")
            return render(request, "web/login/login_expired.html")


def logout_view(request):
    logout(request)
    return redirect('events')
