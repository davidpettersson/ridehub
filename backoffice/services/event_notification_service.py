import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q, QuerySet
from django.utils import timezone

from backoffice.models import Event, EventNotification, Registration
from backoffice.services.email_service import EmailService

logger = logging.getLogger(__name__)

FIRST_RETRY_DELAY = timedelta(minutes=5)

LONGEST_RETRY_DELAY = timedelta(hours=1)


def describe_notifications(count: int) -> str:
    if count == 0:
        return 'There were no riders to notify.'
    if count == 1:
        return '1 rider is being notified by email.'
    return f'{count} riders are being notified by email.'


@dataclass(frozen=True)
class NotificationSummary:
    sent: int
    waiting: int
    failed: int

    @property
    def total(self) -> int:
        return self.sent + self.waiting + self.failed

    @property
    def unsent(self) -> int:
        return self.waiting + self.failed


class EventNotificationService:
    def __init__(self) -> None:
        self.email_service = EmailService()

    def create_notifications(self, event: Event, kind: str) -> int:
        with transaction.atomic():
            last_known_starts = self._replace_unsent(event)
            notifications = EventNotification.objects.bulk_create([
                EventNotification(
                    event=event,
                    registration=registration,
                    kind=kind,
                    previous_starts_at=last_known_starts.get(registration.id) or event.previous_starts_at,
                )
                for registration in event.registration_set.filter(state=Registration.STATE_CONFIRMED)
            ])

        return len(notifications)

    @staticmethod
    def _replace_unsent(event: Event) -> dict[int, datetime | None]:
        unsent = list(
            EventNotification.objects.filter(
                Q(event=event) | Q(registration__event=event),
                sent_at__isnull=True,
            ).select_for_update(of=('self',)).order_by('id')
        )
        EventNotification.objects.filter(id__in=[notification.id for notification in unsent]).delete()
        return {
            notification.registration_id: notification.previous_starts_at
            for notification in unsent
            if notification.event_id == event.id
        }

    def count_unsent(self, event: Event) -> int:
        return event.notifications.filter(
            sent_at__isnull=True,
            attempts__lt=EventNotification.MAX_ATTEMPTS,
            registration__state=Registration.STATE_CONFIRMED,
        ).count()

    def summarize(self, event: Event) -> NotificationSummary | None:
        changed_at = event.cancelled_at or event.rescheduled_at
        if changed_at is None:
            return None

        reachable = Q(registration__state=Registration.STATE_CONFIRMED)
        unsent = Q(sent_at__isnull=True) & reachable
        gave_up = Q(attempts__gte=EventNotification.MAX_ATTEMPTS)

        summary = NotificationSummary(**event.notifications.aggregate(
            sent=Count('id', filter=Q(sent_at__gte=changed_at)),
            waiting=Count('id', filter=unsent & ~gave_up),
            failed=Count('id', filter=unsent & gave_up),
        ))
        return summary if summary.total else None

    def retry_unsent(self, event: Event) -> int:
        with transaction.atomic():
            notifications = event.notifications.filter(
                sent_at__isnull=True,
                registration__state=Registration.STATE_CONFIRMED,
            )
            retried = EventNotification.objects.filter(
                id__in=list(
                    notifications.select_for_update(skip_locked=True, of=('self',)).values_list('id', flat=True)),
            ).update(attempts=0, next_attempt_at=timezone.now())

        self.start_delivery(event)
        return retried

    def start_delivery(self, event: Event) -> None:
        from backoffice.tasks import deliver_event_notifications

        if not self._fetch_due(event.id).exists():
            return

        try:
            deliver_event_notifications.delay(event.id)
        except Exception:
            logger.exception('Could not queue notifications for event %s, sending them now', event.id)
            self.deliver_due(event.id)

    def deliver_due(self, event_id: int | None = None) -> int:
        notification_ids = list(self._fetch_due(event_id).order_by('id').values_list('id', flat=True))
        return sum(self._deliver(notification_id) for notification_id in notification_ids)

    @staticmethod
    def _fetch_due(event_id: int | None = None) -> QuerySet[EventNotification]:
        due = EventNotification.objects.filter(
            sent_at__isnull=True,
            attempts__lt=EventNotification.MAX_ATTEMPTS,
            next_attempt_at__lte=timezone.now(),
            registration__state=Registration.STATE_CONFIRMED,
        )
        return due if event_id is None else due.filter(event_id=event_id)

    def _deliver(self, notification_id: int) -> bool:
        with transaction.atomic():
            notification = (
                self._fetch_due()
                .select_for_update(skip_locked=True, of=('self',))
                .select_related('event', 'registration')
                .filter(id=notification_id)
                .first()
            )
            if notification is None:
                return False

            notification.attempts += 1
            try:
                self._send(notification)
            except Exception as error:
                self._schedule_retry(notification, error)
                return False

            notification.sent_at = timezone.now()
            notification.save(update_fields=['attempts', 'sent_at'])
            return True

    def _send(self, notification: EventNotification) -> None:
        event = notification.event
        context = {
            'event': event,
            'registration': notification.registration,
            'previous_starts_at': notification.previous_starts_at,
            'base_url': f'https://{settings.WEB_HOST}',
        }

        if notification.kind == EventNotification.Kind.CANCELLED:
            template_name = 'event_cancelled'
            subject = f'RIDE CANCELLED {event.name}'
            context['cancellation_reason'] = event.cancellation_reason
        else:
            template_name = 'event_rescheduled'
            subject = f'RIDE RESCHEDULED {event.name}'
            context['reschedule_reason'] = event.reschedule_reason

        self.email_service.send_email(
            template_name=template_name,
            context=context,
            subject=subject,
            recipient_list=[notification.registration.email],
        )

    @staticmethod
    def _schedule_retry(notification: EventNotification, error: Exception) -> None:
        delay = min(FIRST_RETRY_DELAY * 2 ** (notification.attempts - 1), LONGEST_RETRY_DELAY)
        notification.next_attempt_at = timezone.now() + delay
        notification.save(update_fields=['attempts', 'next_attempt_at'])

        gave_up = notification.attempts >= EventNotification.MAX_ATTEMPTS
        logger.log(
            logging.ERROR if gave_up else logging.WARNING,
            'Could not send %s notification %s for event %s, attempt %s of %s: %s',
            notification.kind, notification.id, notification.event_id,
            notification.attempts, EventNotification.MAX_ATTEMPTS, type(error).__name__,
        )
