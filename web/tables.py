import django_tables2 as tables
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from backoffice.models import Registration
from web.templatetags.name_filters import styled_name
from web.templatetags.phone_filters import national_phone, phone_uri


HIDDEN_PLACEHOLDER = mark_safe('<span class="small text-muted fst-italic">(hidden)</span>')


class RegistrationTable(tables.Table):
    name = tables.Column(order_by=('last_name', 'first_name'))
    email = tables.Column()
    phone = tables.Column()
    ride = tables.Column()
    speed_range_preference = tables.Column(verbose_name="Speed")
    ride_leader_preference = tables.Column(verbose_name="Ride leader")
    first_time_attendee = tables.Column(verbose_name="First time")
    prospective_member = tables.Column(verbose_name="Prospective member")
    emergency_contact_name = tables.Column(verbose_name="Emergency contact", orderable=False)
    emergency_contact_phone = tables.Column(verbose_name="Emergency phone", orderable=False)
    actions = tables.TemplateColumn(
        template_name='web/events/_registration_actions.html',
        orderable=False,
        verbose_name="",
    )

    class Meta:
        model = Registration
        fields = (
            'name', 'email', 'phone', 'ride', 'speed_range_preference',
            'ride_leader_preference', 'first_time_attendee', 'prospective_member',
            'emergency_contact_name', 'emergency_contact_phone', 'actions',
        )
        attrs = {
            'class': 'table',
            'th': {'class': 'small fw-medium'},
        }

    def __init__(self, *args, emergency_contacts_shown=False, **kwargs):
        self.emergency_contacts_shown = emergency_contacts_shown
        if emergency_contacts_shown:
            kwargs['sequence'] = ('name', 'emergency_contact_name', 'emergency_contact_phone', '...')
        super().__init__(*args, **kwargs)

    def render_name(self, value, record):
        if record.state == Registration.STATE_UNVERIFIED:
            return format_html(
                '<span class="small fw-medium">{}</span> '
                '<span class="badge bg-warning text-dark" '
                'title="This user has not verified their email address">Unverified</span>',
                value,
            )
        return format_html(
            '<span class="small fw-medium">{}</span>', value
        )

    def render_email(self, value):
        return format_html('<span class="small text-muted">{}</span>', value)

    def render_phone(self, value):
        formatted = national_phone(value)
        return format_html('<span class="small text-muted">{}</span>', formatted)

    def render_ride(self, value):
        return format_html('<span class="small text-muted">{}</span>', value)

    def render_speed_range_preference(self, value):
        return format_html('<span class="small text-muted">{}</span>', value)

    def render_ride_leader_preference(self, value, record):
        if value == Registration.RideLeaderPreference.YES:
            return format_html('<span class="badge bg-primary">Yes</span>')
        display = record.get_ride_leader_preference_display()
        return format_html('<span class="small text-muted">{}</span>', display)

    def render_first_time_attendee(self, value, record):
        if value == Registration.FirstTimeAttendee.YES:
            return format_html('<span class="badge bg-primary">Yes</span>')
        display = record.get_first_time_attendee_display()
        return format_html('<span class="small text-muted">{}</span>', display)

    def render_prospective_member(self, value, record):
        if value == Registration.ProspectiveMember.YES:
            return format_html('<span class="badge bg-primary">Yes</span>')
        display = record.get_prospective_member_display()
        return format_html('<span class="small text-muted">{}</span>', display)

    def render_emergency_contact_name(self, value):
        if not self.emergency_contacts_shown:
            return HIDDEN_PLACEHOLDER
        return format_html('<span class="small text-muted">{}</span>', value)

    def render_emergency_contact_phone(self, value):
        if not self.emergency_contacts_shown:
            return HIDDEN_PLACEHOLDER
        return format_html(
            '<a href="tel:{}" class="small text-primary">{}</a>', phone_uri(value), national_phone(value)
        )


class PublicRegistrationTable(tables.Table):
    RIDE_COUNT_LABELS = {1: '1st', 2: '2nd', 3: '3rd'}

    name = tables.Column(order_by=('last_name', 'first_name'))
    ride = tables.Column()
    speed_range_preference = tables.Column(verbose_name="Speed group")
    first_time_attendee = tables.Column(verbose_name="First time")
    prospective_member = tables.Column(verbose_name="Prospective member")
    email = tables.Column()
    phone = tables.Column()
    emergency_contact_name = tables.Column(verbose_name="Emergency contact")
    emergency_contact_phone = tables.Column(verbose_name="Emergency phone")

    class Meta:
        model = Registration
        fields = (
            'name', 'ride', 'speed_range_preference',
            'first_time_attendee', 'prospective_member', 'email', 'phone',
            'emergency_contact_name', 'emergency_contact_phone',
        )
        attrs = {
            'class': 'table',
            'th': {'class': 'small fw-medium'},
        }
        row_attrs = {
            'data-registration-id': lambda record: record.id,
        }

    def __init__(self, *args, contacts_hidden=False, ride_counts=None, **kwargs):
        self.contacts_hidden = contacts_hidden
        self.ride_counts = ride_counts or {}
        super().__init__(*args, **kwargs)

    def render_name(self, value, record):
        html = format_html('<span class="small fw-medium">{}</span>', styled_name(value))

        if record.ride_leader_preference == Registration.RideLeaderPreference.YES:
            html = format_html(
                '{} <span class="badge badge-ride-leader">Leader</span>', html
            )

        if record.state == Registration.STATE_UNVERIFIED:
            html = format_html(
                '{} <span class="badge bg-warning text-dark" '
                'title="This user has not verified their email address">Unverified</span>',
                html,
            )

        count = self.ride_counts.get(record.user_id)
        if count in self.RIDE_COUNT_LABELS:
            html = format_html(
                '{} <span class="badge badge-ride-count-{}">{} ride</span>',
                html, count, self.RIDE_COUNT_LABELS[count]
            )

        return html

    def render_ride(self, value):
        return format_html('<span class="small text-muted">{}</span>', value or 'N/A')

    def render_speed_range_preference(self, value):
        return format_html('<span class="small text-muted">{}</span>', value or 'N/A')

    def render_first_time_attendee(self, value, record):
        display = record.get_first_time_attendee_display()
        return format_html('<span class="small text-muted">{}</span>', display)

    def render_prospective_member(self, value, record):
        display = record.get_prospective_member_display()
        return format_html('<span class="small text-muted">{}</span>', display)

    def render_email(self, value):
        if self.contacts_hidden:
            return HIDDEN_PLACEHOLDER
        return format_html(
            '<a href="mailto:{}" class="small text-primary">{}</a>', value, value
        )

    def render_phone(self, value):
        if self.contacts_hidden:
            return HIDDEN_PLACEHOLDER
        formatted = national_phone(value)
        return format_html(
            '<a href="tel:{}" class="small text-primary">{}</a>', value, formatted
        )

    def render_emergency_contact_name(self, value):
        if self.contacts_hidden:
            return HIDDEN_PLACEHOLDER
        return format_html('<span class="small text-muted">{}</span>', value)

    def render_emergency_contact_phone(self, value):
        if self.contacts_hidden:
            return HIDDEN_PLACEHOLDER
        formatted = national_phone(value)
        return format_html(
            '<a href="tel:{}" class="small text-primary">{}</a>', value, formatted
        )
