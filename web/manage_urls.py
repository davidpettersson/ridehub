from django.urls import path

from web.views.manage import events

app_name = 'manage'

urlpatterns = [
    path('', events.index, name='index'),
    path('events', events.event_list, name='event_list'),
    path('events/<int:event_id>', events.event_detail, name='event_detail'),
]
