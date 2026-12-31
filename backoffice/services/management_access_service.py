MANAGE_REGISTRATIONS = 'backoffice.manage_registrations'


class ManagementAccessService:
    def can_manage(self, user) -> bool:
        return user.is_authenticated and user.is_active and user.is_staff

    def can_manage_registrations(self, user) -> bool:
        return self.can_manage(user) and user.has_perm(MANAGE_REGISTRATIONS)

    def can_open_admin(self, user) -> bool:
        return self.can_manage(user) and bool(user.get_all_permissions() - {MANAGE_REGISTRATIONS})
