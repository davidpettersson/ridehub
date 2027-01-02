import logging
from dataclasses import dataclass, replace
from secrets import token_hex

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import Q
from returns.maybe import Maybe, Some, Nothing

from backoffice.models import UserProfile
from backoffice.utils import ensure, lower_email

logger = logging.getLogger(__name__)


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
        if not lowercase_email:
            return Nothing

        users = [
            user for user in User.objects.filter(email__iexact=lowercase_email)
            if lower_email(user.email) == lowercase_email
        ]
        if not users:
            return Nothing
        if len(users) > 1:
            logger.warning("Users %s share an email address", sorted(user.id for user in users))
        return Some(min(users, key=lambda user: (not user.is_active, user.email != lowercase_email, user.id)))

    def lowercase_email(self, user: User) -> None:
        lowercase_email = lower_email(user.email) or ''
        if user.email == lowercase_email:
            return
        if User.objects.filter(email=lowercase_email).exclude(pk=user.pk).exists():
            logger.warning("User %s keeps capitals in the email because another account uses it", user.pk)
            return
        user.email = lowercase_email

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

    def update_from_staff(self, user: User, user_detail: UserDetail) -> None:
        if user.profile.emergency_contact_name and user.profile.emergency_contact_phone:
            user_detail = replace(user_detail, emergency_contact_name='', emergency_contact_phone='')
        self._apply_user_detail(user, user_detail)

    def _find_or_create_account(self, email: str) -> tuple[User, bool]:
        try:
            with transaction.atomic():
                return User.objects.create_user(username=email, email=email), True
        except IntegrityError:
            match self.find_by_email(email):
                case Some(user):
                    return user, False
                case _:
                    return User.objects.create_user(username=f'{email}-{token_hex(4)}', email=email), True

    def find_by_email_or_create(self, user_detail: UserDetail, own_account: User | None = None) -> User:
        if own_account is not None:
            user = User.objects.get(pk=own_account.pk)
            self._apply_user_detail(user, user_detail)
            return user

        lowercase_email = lower_email(user_detail.email)

        match self.find_by_email(lowercase_email):
            case Some(user):
                return user
            case _:
                user, created = self._find_or_create_account(lowercase_email)
                if created:
                    self._apply_user_detail(user, user_detail)
                return user
