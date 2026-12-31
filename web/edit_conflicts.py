import hashlib
import json

from django import forms


class EditConflictMixin:
    LOCKED_MESSAGE = 'This was locked while you were editing, so nothing was saved. Check the page and save again.'
    CONFLICT_MESSAGE = (
        'Someone else changed this while you were editing, so nothing was saved. '
        'Save again to use your version, or open the page again to see theirs.'
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._shown = self._read_shown_values()

    def lock_fields(self, names) -> None:
        for name in names:
            self.fields[name].disabled = True
            if not self.is_bound or 'shown_values' not in self.data:
                self._shown.pop(name, None)

    @property
    def shown_values(self) -> str:
        return json.dumps(self._shown)

    @property
    def changes(self) -> dict:
        return {
            name: value for name, value in self.cleaned_data.items()
            if name in self._shown and self._digest(name, value) != self._shown[name]
        }

    def clean(self):
        cleaned_data = super().clean()
        if self.instance.pk:
            self._report_locked_fields()
            self._report_conflicts()
        return cleaned_data

    def _report_locked_fields(self) -> None:
        for name, field in self.fields.items():
            if not field.disabled or name not in self._shown:
                continue
            posted = field.widget.value_from_datadict(self.data, self.files, self.add_prefix(name))
            if self._digest(name, posted) != self._shown.pop(name):
                self.add_error(name, self.LOCKED_MESSAGE)

    def _report_conflicts(self) -> None:
        current = self._current_values()
        for name, value in self.changes.items():
            if current[name] not in (self._shown[name], self._digest(name, value)):
                self._shown[name] = current[name]
                self.add_error(name, self.CONFLICT_MESSAGE)

    def _read_shown_values(self) -> dict:
        if self.is_bound:
            try:
                posted = json.loads(self.data.get('shown_values', ''))
            except ValueError:
                posted = None
            if isinstance(posted, dict):
                return {name: posted[name] for name in self.fields if name in posted}
        return self._current_values()

    def _current_values(self) -> dict:
        return {name: self._digest(name, self.get_initial_for_field(field, name))
                for name, field in self.fields.items()}

    def _digest(self, name: str, value) -> str:
        field = self.fields[name]
        if isinstance(field, forms.BooleanField):
            text = str(bool(value))
        else:
            shown = field.widget.format_value(field.prepare_value(value))
            text = json.dumps(sorted(shown) if isinstance(shown, list) else shown or '')
        return hashlib.sha256(text.replace('\\r\\n', '\\n').encode()).hexdigest()[:16]
