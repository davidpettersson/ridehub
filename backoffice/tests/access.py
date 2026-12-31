from django.contrib.auth.models import Permission, User


def allow_managing_registrations(user: User) -> User:
    user.user_permissions.add(Permission.objects.get(codename='manage_registrations'))
    return User.objects.get(pk=user.pk)
