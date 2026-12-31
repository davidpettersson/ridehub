from django import template
from django.contrib.auth.models import User

from backoffice.services.management_access_service import ManagementAccessService

register = template.Library()


@register.filter
def can_open_admin(user: User) -> bool:
    return ManagementAccessService().can_open_admin(user)
