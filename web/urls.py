from django.urls import include, path

from web.views.events import event_detail, event_forecasts, event_list, event_registrations, \
    event_emergency_contacts, event_emails, event_registrations_print, calendar_view, events_redirect
from web.views.debug import debug_index, forecasts as debug_forecasts_view, tasks_ping
from web.views.events_ical import EventFeed
from web.views.helpers import changes_email_addresses
from web.views.login import LoginFormView, logout_view, CustomLoginView
from web.views.pages import page_detail
from web.views.profile import profile, registration_withdraw, profile_membership_number, profile_name_visibility
from web.views.registration_manage import (
    event_registrations_manage, staff_registration_add,
    staff_registration_edit, staff_registration_history, staff_registration_withdraw,
)
from web.views.registrations import (
    registration_create, registration_edit, registration_submitted, membership_number_capture,
    registration_verification_sent, registration_verify,
)
from web.views.rides import ride_speed_ranges
from web.views.reviews import review_2025
from web.views.announcements import active_announcements
from web.views.robots import robots_txt

urlpatterns = [
    path('manage/', include('web.manage_urls')),
    path("login/", LoginFormView.as_view(), name="login_form"),
    path("login/auth/", CustomLoginView.as_view(), name="login"),
    path("logout/", logout_view, name="logout"),
    path('helpers/changes_email_addresses', changes_email_addresses),
    path('calendar', calendar_view, name='calendar'),
    path('calendar/<int:year>/<int:month>', calendar_view, name='calendar_month'),
    path('upcoming', event_list, name='upcoming'),
    path('events', events_redirect, name='events'),
    path('events/<int:event_id>/registrations/manage', event_registrations_manage, name='event_registrations_manage'),
    path('events/<int:event_id>/registrations/add', staff_registration_add, name='staff_registration_add'),
    path('events/<int:event_id>/registrations/<int:registration_id>/edit', staff_registration_edit, name='staff_registration_edit'),
    path('events/<int:event_id>/registrations/<int:registration_id>/history', staff_registration_history, name='staff_registration_history'),
    path('events/<int:event_id>/registrations/<int:registration_id>/withdraw', staff_registration_withdraw, name='staff_registration_withdraw'),
    path('events/<int:event_id>/registrations/emergency-contacts', event_emergency_contacts, name='event_emergency_contacts'),
    path('events/<int:event_id>/registrations/emails', event_emails, name='event_emails'),
    path('events/<int:event_id>/registrations/print', event_registrations_print, name='event_registrations_print'),
    path('events/<int:event_id>/registrations', event_registrations, name='riders_list'),
    path('events/<int:event_id>/registration', registration_create, name='registration_create'),
    path('events/<int:event_id>/forecasts', event_forecasts, name='event_forecasts'),
    path('events/<int:event_id>', event_detail, name='event_detail'),
    path('events.ics', EventFeed(), name='event_feed'),
    path('registrations/<int:registration_id>/edit', registration_edit, name='registration_edit'),
    path('registrations/<int:registration_id>/withdraw', registration_withdraw, name='registration_withdraw'),
    path('events/<int:event_id>/registrations/submitted', registration_submitted, name='registration_submitted'),
    path('registrations/verify', registration_verify, name='registration_verify'),
    path('registrations/verification-sent', registration_verification_sent, name='registration_verification_sent'),
    path('rides/<int:ride_id>/speed-ranges', ride_speed_ranges, name='get_speed_ranges'),
    path('events/<int:event_id>/membership-number', membership_number_capture, name='membership_number_capture'),
    path('profile', profile, name='profile'),
    path('profile/membership-number', profile_membership_number, name='profile_membership_number'),
    path('profile/name-visibility', profile_name_visibility, name='profile_name_visibility'),
    path('reviews/2025', review_2025, name='review_2025'),
    path('debug', debug_index, name='debug_index'),
    path('debug/tasks-ping', tasks_ping, name='debug_tasks_ping'),
    path('debug/forecasts', debug_forecasts_view, name='debug_forecasts'),
    path('robots.txt', robots_txt, name='robots_txt'),
    path('announcements', active_announcements, name='active_announcements'),
    path('help', page_detail, {'slug': 'help'}, name='help'),
    path('emergency', page_detail, {'slug': 'emergency'}, name='emergency'),
    path('pages/<slug:slug>', page_detail, name='page_detail'),
    path('', events_redirect, name='index'),
]
