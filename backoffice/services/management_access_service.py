class ManagementAccessService:
    def can_manage(self, user) -> bool:
        return user.is_authenticated and user.is_active and user.is_staff
