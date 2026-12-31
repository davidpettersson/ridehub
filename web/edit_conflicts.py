import hashlib
import json

from django import forms


class EditConflictMixin:
    LOCKED_MESSAGE = 'This was locked while you were editing, so nothing was saved. Check the page and save again.'
    CONFLICT_MESSAGE = (
        'Someone else changed this while you were editing, so nothing was saved. '
        'Save again to use your version, or open the page again to see theirs.'
    )
    RESET_WITH_LOCKED_FIELDS = ()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._shown = self._current_values()
        self._touched = set(self.fields)
        self._refused = set()

    def lock_fields(self, names) -> None:
        for name in names:
            self.fields[name].disabled = True
            self._shown.pop(name, None)

    def is_touched(self, name: str) -> bool:
        return name in self._touched

    @property
    def shown_values(self) -> str:
        return json.dumps(self._shown)

    @property
    def changes(self) -> dict:
        return {
            name: value for name, value in self.cleaned_data.items()
            if name in self._touched and name in self._shown and self._digest(name, value) != self._shown[name]
        }

    def full_clean(self) -> None:
        if self.is_bound and self.instance.pk:
            self._use_current_values_where_untouched()
        super().full_clean()

    def clean(self):
        cleaned_data = super().clean()
        if self.instance.pk:
            for name in self._refused:
                self.add_error(name, self.LOCKED_MESSAGE)
            self._report_conflicts()
        return cleaned_data

    def _use_current_values_where_untouched(self) -> None:
        current = self._current_values()
        editable = {name for name, field in self.fields.items() if not field.disabled}
        shown = self._read_shown_values()
        if shown is None:
            shown = {name: current[name] for name in editable}

        touched = {name for name in shown if self._digest(name, self._posted_value(name)) != shown[name]}
        self._refused = touched - editable
        self._touched = touched & editable
        if self._refused:
            self._touched -= set(self.RESET_WITH_LOCKED_FIELDS)

        self.data = self.data.copy()
        for name in self.fields:
            if name not in self._touched:
                self.data.setlist(self.add_prefix(name), self._current_input(name))
        self._shown = {name: shown[name] if name in self._touched else current[name] for name in editable}

    def _report_conflicts(self) -> None:
        current = self._current_values()
        for name, value in self.changes.items():
            if current[name] not in (self._shown[name], self._digest(name, value)):
                self._shown[name] = current[name]
                self.add_error(name, self.CONFLICT_MESSAGE)

    def _read_shown_values(self) -> dict | None:
        try:
            posted = json.loads(self.data.get('shown_values', ''))
        except (ValueError, RecursionError):
            return None
        if not isinstance(posted, dict):
            return None
        return {name: posted[name] for name in self.fields if name in posted}

    def _posted_value(self, name: str):
        return self.fields[name].widget.value_from_datadict(self.data, self.files, self.add_prefix(name))

    def _current_values(self) -> dict:
        return {name: self._digest(name, self.get_initial_for_field(field, name))
                for name, field in self.fields.items()}

    def _current_input(self, name: str) -> list:
        field = self.fields[name]
        value = self.get_initial_for_field(field, name)
        if isinstance(field, forms.BooleanField):
            return ['on'] if value else []
        shown = field.widget.format_value(field.prepare_value(value))
        if isinstance(shown, list):
            return shown
        return ['' if shown is None else shown]

    def _digest(self, name: str, value) -> str:
        field = self.fields[name]
        if isinstance(field, forms.BooleanField):
            text = str(bool(value))
        else:
            shown = field.widget.format_value(field.prepare_value(value))
            if isinstance(shown, list):
                text = json.dumps(sorted(shown))
            else:
                text = str(shown or '').replace('\r\n', '\n').strip()
        return hashlib.sha256(text.encode()).hexdigest()[:16]
