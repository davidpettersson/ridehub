import django_tables2 as tables
from django.db.models import F, QuerySet
from django.http import HttpRequest
from django.utils.html import format_html
from django.utils.safestring import SafeString
from django_tables2 import RequestConfig

from backoffice.models import Announcement, Event, Program, Route, SpeedRange

MUTED = {'td': {'class': 'small text-muted'}}
NOWRAP = {'td': {'class': 'small text-muted text-nowrap'}}
NAME = {'td': {'class': 'manage-name'}, 'a': {'class': 'small fw-medium'}}


def _badge(label: str, style: str = '') -> SafeString:
    return format_html('<span class="badge manage-state {}">{}</span>', style, label)


def _order_empty_last(records: QuerySet, field: str, is_descending: bool) -> tuple[QuerySet, bool]:
    value = F(field)
    ordering = value.desc(nulls_last=True) if is_descending else value.asc(nulls_last=True)
    return records.order_by(ordering, 'name', 'id'), True


class ManageTable(tables.Table):
    @classmethod
    def for_request(cls, request: HttpRequest, records: QuerySet, per_page: int | None = None) -> 'ManageTable':
        table = cls(records, template_name='web/manage/_table.html', attrs={'class': 'table mb-0'})
        RequestConfig(request, paginate=False).configure(table)
        if per_page:
            table.paginate(per_page=per_page)
            table.page = table.paginator.get_page(request.GET.get('page'))
        return table


class EventTable(ManageTable):
    name = tables.Column(
        verbose_name='Event', linkify=('manage:event_detail', [tables.A('pk')]),
        order_by=('name', 'starts_at', 'id'), attrs=NAME)
    starts_at = tables.TemplateColumn(
        '{% include "web/manage/events/_when.html" with event=record %}',
        verbose_name='Date', order_by=('starts_at', 'id'), attrs={'td': {'class': 'small text-muted manage-when'}})
    state = tables.TemplateColumn(
        '{% include "web/manage/events/_state_badge.html" with event=record %}',
        verbose_name='Status', order_by=('state', 'starts_at', 'id'))
    registered = tables.Column(
        empty_values=(), order_by=('annotated_registration_count', 'starts_at', 'id'), attrs=NOWRAP)
    rides = tables.Column(
        accessor='annotated_ride_count', order_by=('annotated_ride_count', 'starts_at', 'id'), attrs=NOWRAP)
    program = tables.Column(
        order_by=('program__name', 'starts_at', 'id'),
        attrs={'td': {'class': 'small text-muted manage-program'}})

    def render_registered(self, record: Event) -> str:
        takes_registrations = record.registration_enabled and not record.external_registration_url
        parts = []
        if record.registration_count or takes_registrations:
            limit = '' if record.registration_limit is None else f' of {record.registration_limit}'
            parts.append(f'{record.registration_count}{limit}')
        if record.external_registration_url:
            parts.append('External')
        elif not record.registration_enabled:
            parts.append('Off')
        return ' · '.join(parts)

    def render_program(self, value: Program) -> str:
        return f'{value.emoji} {value.name}'.strip()


class RouteTable(ManageTable):
    name = tables.Column(
        verbose_name='Route', linkify=('manage:route_edit', [tables.A('pk')]), order_by=('name', 'id'), attrs=NAME)
    distance = tables.Column(attrs=NOWRAP)
    elevation_gain = tables.Column(verbose_name='Elevation gain', attrs=NOWRAP)
    upcoming_events = tables.Column(
        verbose_name='Upcoming events', order_by=('upcoming_events', 'name', 'id'), attrs=NOWRAP)
    status = tables.Column(empty_values=(), order_by=('deleted', 'archived', 'name', 'id'))

    def order_distance(self, queryset: QuerySet, is_descending: bool) -> tuple[QuerySet, bool]:
        return _order_empty_last(queryset, 'distance', is_descending)

    def order_elevation_gain(self, queryset: QuerySet, is_descending: bool) -> tuple[QuerySet, bool]:
        return _order_empty_last(queryset, 'elevation_gain', is_descending)

    def render_distance(self, value: int) -> str:
        return f'{value} km' if value else self.default

    def render_elevation_gain(self, value: int) -> str:
        return f'{value} m' if value else self.default

    def render_status(self, record: Route) -> str:
        if record.deleted:
            return _badge('Gone from Ride with GPS')
        return _badge('Archived') if record.archived else ''


class ProgramTable(ManageTable):
    name = tables.Column(
        verbose_name='Program', linkify=('manage:program_edit', [tables.A('pk')]), order_by=('name', 'id'), attrs=NAME)
    upcoming_events = tables.Column(
        verbose_name='Upcoming events', order_by=('upcoming_events', 'name', 'id'), attrs=NOWRAP)
    archived = tables.Column(verbose_name='Status', order_by=('archived', 'name', 'id'))
    description = tables.Column(
        orderable=False, attrs={'td': {'class': 'small text-muted manage-description'}})

    def render_name(self, value: str, record: Program) -> str:
        return f'{record.emoji} {value}'.strip()

    def render_archived(self, value: bool) -> str:
        return _badge('Archived') if value else ''


class AnnouncementTable(ManageTable):
    title = tables.Column(
        verbose_name='Announcement', linkify=('manage:announcement_edit', [tables.A('pk')]),
        order_by=('title', 'id'), attrs=NAME)
    status = tables.Column(empty_values=(), orderable=False)
    begin_at = tables.DateTimeColumn(
        format='M j, Y, g:i A', verbose_name='Starts', order_by=('begin_at', 'id'), attrs=NOWRAP)
    end_at = tables.DateTimeColumn(
        format='M j, Y, g:i A', verbose_name='Ends', order_by=('end_at', 'id'), attrs=NOWRAP)
    audience = tables.Column(order_by=('audience', '-end_at', 'id'), attrs=MUTED)

    def render_status(self, record: Announcement) -> str:
        if record.is_active:
            return _badge('Showing now', 'manage-state-live')
        return _badge('Over') if record.is_over else _badge('Planned', 'manage-state-announced')


class SpeedRangeTable(ManageTable):
    range = tables.Column(
        verbose_name='Speed range', linkify=('manage:speed_range_edit', [tables.A('pk')]),
        order_by=('lower_limit', 'upper_limit', 'id'), attrs=NAME)
    upcoming_events = tables.Column(
        verbose_name='Upcoming events', order_by=('upcoming_events', 'lower_limit', 'upper_limit', 'id'), attrs=NOWRAP)


RECORD_TABLES: dict[type, type[ManageTable]] = {
    Route: RouteTable,
    Announcement: AnnouncementTable,
    Program: ProgramTable,
    SpeedRange: SpeedRangeTable,
}
