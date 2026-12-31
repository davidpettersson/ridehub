from dataclasses import dataclass

from django.contrib.auth.models import User
from django.db.models import Q
from returns.maybe import Maybe, Some, Nothing

from backoffice.models import UserProfile
from backoffice.utils import ensure, lower_email


@dataclass
class UserDetail:
    first_name: str
    last_name: str
    email: str
    phone: str
    emergency_contact_name: str = ''
    emergency_contact_phone: str = ''


class UserService(object):
    def update_name_visibility(self, user: User, name_visibility: str) -> None:
        ensure(name_visibility in UserProfile.NameVisibility.values, "valid name visibility choice")
        user.profile.name_visibility = name_visibility
        user.profile.save(update_fields=['name_visibility'])

    def fetch_password_sign_in_accounts(self, identifier: str) -> list[int]:
        return list(
            User.objects.filter(
                Q(username=identifier)
                | Q(email__iexact=identifier)
                | Q(emailaddress__email__iexact=identifier)
            ).order_by('id').values_list('id', flat=True).distinct()
        )

    def find_by_email(self, email: str) -> Maybe[User]:
        lowercase_email = lower_email(email)
        users = User.objects.filter(email=lowercase_email)
        ensure(users.count() <= 1, "zero or one users for a given email")

        if users.count() == 1:
            user = users.first()
            return Some(user)
        else:
            return Nothing

    def _apply_user_detail(self, user: User, user_detail: UserDetail) -> None:
        if not user.is_staff and user.has_usable_password():
            user.set_unusable_password()

        user.first_name = user_detail.first_name
        user.last_name = user_detail.last_name
        user.save()

        user.profile.phone = user_detail.phone
        if user_detail.emergency_contact_name:
            user.profile.emergency_contact_name = user_detail.emergency_contact_name
        if user_detail.emergency_contact_phone:
            user.profile.emergency_contact_phone = user_detail.emergency_contact_phone
        user.profile.save()

    def find_by_email_or_create(self, user_detail: UserDetail, update_existing: bool = False) -> User:
        lowercase_email = lower_email(user_detail.email)

        match self.find_by_email(lowercase_email):
            case Some(user):
                if update_existing:
                    self._apply_user_detail(user, user_detail)
                return user
            case _:
                user = User.objects.create_user(
                    username=lowercase_email,
                    email=lowercase_email,
                )
                user.set_unusable_password()
                self._apply_user_detail(user, user_detail)
                return user
