from django.urls import path

from web.views.manage import event_actions, events

app_name = 'manage'

urlpatterns = [
    path('', events.index, name='index'),
    path('events', events.event_list, name='event_list'),
    path('events/<int:event_id>', events.event_detail, name='event_detail'),
    path('events/<int:event_id>/state', event_actions.event_state, name='event_state'),
    path('events/<int:event_id>/cancel', event_actions.event_cancel, name='event_cancel'),
    path('events/<int:event_id>/reschedule', event_actions.event_reschedule, name='event_reschedule'),
    path('events/<int:event_id>/duplicate', event_actions.event_duplicate, name='event_duplicate'),
    path('events/<int:event_id>/archive', event_actions.event_archive, name='event_archive'),
    path('events/<int:event_id>/notifications/retry', event_actions.event_notifications_retry,
         name='event_notifications_retry'),
]
