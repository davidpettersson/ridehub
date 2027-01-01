from dataclasses import dataclass

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models import Model
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from js_asset import importmap

from backoffice.models import Announcement, Program, Route, SpeedRange
from backoffice.services.shared_record_service import SharedRecordService
from web.manage_forms import AnnouncementForm, ProgramForm, RouteFilterForm, RouteForm, SpeedRangeForm
from web.manage_tables import RECORD_TABLES, RouteTable
from web.views.manage.access import management_page

ROUTES_PER_PAGE = 50


@dataclass(frozen=True)
class Section:
    key: str
    url_prefix: str
    model: type[Model]
    form: type[forms.ModelForm]
    title: str
    singular: str

    def url(self, action: str) -> str:
        return f'manage:{self.url_prefix}_{action}'


SECTIONS = {
    section.key: section for section in (
        Section('routes', 'route', Route, RouteForm, 'Routes', 'route'),
        Section('announcements', 'announcement', Announcement, AnnouncementForm, 'Announcements', 'announcement'),
        Section('programs', 'program', Program, ProgramForm, 'Programs', 'program'),
        Section('speed_ranges', 'speed_range', SpeedRange, SpeedRangeForm, 'Speed ranges', 'speed range'),
    )
}


def _render(request: HttpRequest, section: Section, template: str, **context) -> HttpResponse:
    return render(request, f'web/manage/shared/{template}.html', {
        'section': section.key,
        'title': section.title,
        'singular': section.singular,
        'list_url': section.url('list'),
        'create_url': section.url('create'),
        'edit_url': section.url('edit'),
        'delete_url': section.url('delete'),
        'archive_url': section.url('archive'),
        **context,
    })


@management_page
def route_list(request: HttpRequest) -> HttpResponse:
    form = RouteFilterForm(request.GET)
    routes = SharedRecordService().fetch_routes(**form.get_filters())
    return _render(
        request, SECTIONS['routes'], 'routes',
        form=form,
        is_filtered=form.is_filtered,
        table=RouteTable.for_request(request, routes, per_page=ROUTES_PER_PAGE),
        empty='No routes match your filters.' if form.is_filtered else 'There are no routes yet.',
    )


@management_page
def record_list(request: HttpRequest, section: str) -> HttpResponse:
    records = getattr(SharedRecordService(), f'fetch_{section}')()
    section = SECTIONS[section]
    return _render(
        request, section, 'list',
        table=RECORD_TABLES[section.model].for_request(request, records),
        empty=f'There are no {section.title.lower()} yet.',
    )


@management_page
def record_create(request: HttpRequest, section: str) -> HttpResponse:
    section = SECTIONS[section]
    form = section.form(request.POST or None)

    if form.is_valid() and 'preview' not in request.POST:
        try:
            record = SharedRecordService().create(form.instance, request.user)
        except ValidationError as error:
            form.add_error(None, error.messages)
        except IntegrityError:
            form.add_error(None, f'This {section.singular} was not added. Someone may have added the same one just now.')
        else:
            messages.success(request, f'{record} is added.')
            return redirect(section.url('list'))

    return _render_form(request, section, form, is_new=True)


@management_page
def record_edit(request: HttpRequest, section: str, record_id: int) -> HttpResponse:
    section = SECTIONS[section]
    record = get_object_or_404(section.model, id=record_id)
    form = section.form(request.POST or None, instance=record)

    if form.is_valid() and 'preview' not in request.POST:
        try:
            SharedRecordService().update(record, form.changes, request.user)
        except (ValidationError, IntegrityError, section.model.DoesNotExist):
            messages.error(request, 'Nothing was saved, because someone else changed this just now. Please try again.')
            return redirect(section.url('list'))

        messages.success(request, f'{record} is saved.' if form.changes else 'There was nothing to change.')
        return redirect(section.url('list'))

    return _render_form(request, section, form, is_new=False)


def _render_form(request: HttpRequest, section: Section, form, is_new: bool) -> HttpResponse:
    service = SharedRecordService()
    is_previewable = section.model is Announcement
    return _render(
        request, section, 'form',
        form=form,
        is_new=is_new,
        record=None if is_new else section.model.objects.get(pk=form.instance.pk),
        usage=None if is_new else service.fetch_usage(form.instance),
        is_deletable=not is_new and service.is_deletable(form.instance),
        preview=form.instance if is_previewable and 'preview' in request.POST and form.is_valid() else None,
        preview_label='Preview' if is_previewable else '',
        importmap=str(importmap) if is_previewable else '',
    )


@management_page
def record_archive(request: HttpRequest, section: str, record_id: int) -> HttpResponse:
    section = SECTIONS[section]
    record = get_object_or_404(section.model, id=record_id)

    if request.method == 'POST':
        archived = request.POST.get('archived') == 'yes'
        SharedRecordService().set_archived(record, archived, request.user)
        messages.success(
            request, f'{record} is archived. New events and rides can no longer use it.' if archived
            else f'{record} can be used again.')

    return redirect(section.url('edit'), record_id=record.pk)


@management_page
def record_delete(request: HttpRequest, section: str, record_id: int) -> HttpResponse:
    section = SECTIONS[section]
    record = get_object_or_404(section.model, id=record_id)
    service = SharedRecordService()

    if request.method != 'POST':
        if not service.is_deletable(record):
            raise Http404
        return _render(request, section, 'delete', record=record)

    try:
        service.delete(record, request.user)
    except (ValueError, section.model.DoesNotExist):
        messages.error(request, f"{record} wasn't deleted, because it is in use or already gone.")
    else:
        messages.success(request, f'{record} is deleted.')
    return redirect(section.url('list'))
