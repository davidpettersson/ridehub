from django.contrib.auth.models import User
from django.db.models import Model

from .models import AuditEvent


class AuditService:
    def log(self, actor: User, action: str, target: Model | None = None,
            details: dict[str, object] | None = None) -> AuditEvent:
        target_repr = ''
        if target is not None:
            target_repr = f'{str(target._meta.verbose_name).capitalize()} #{target.pk}'
        return AuditEvent.objects.create(
            actor=actor,
            action=action,
            target=target,
            target_repr=target_repr,
            details=details or {},
        )
