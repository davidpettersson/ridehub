import re
from typing import Any

EMAIL_PLACEHOLDER = '[email]'
ROW_PLACEHOLDER = 'Failing row contains [Filtered]'

SENSITIVE_QUERY_PARAMS = ('token', 'sesame', 'search', 'code', 'state')

EMAIL_PATTERN = re.compile(r"[\w.+'-]+(?:@|%40)[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)
DATABASE_ROW_PATTERN = re.compile(r'Failing row contains \(.*\)', re.DOTALL)
QUERY_PARAM_PATTERN = re.compile(
    rf'((?:^|[?&])(?:{"|".join(SENSITIVE_QUERY_PARAMS)})=)[^&\s"\'#]+',
    re.IGNORECASE,
)


def redact(value: Any) -> Any:
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact(item) for item in value)
    return value


def _redact_text(text: str) -> str:
    text = DATABASE_ROW_PATTERN.sub(ROW_PLACEHOLDER, text)
    text = QUERY_PARAM_PATTERN.sub(r'\1[Filtered]', text)
    return EMAIL_PATTERN.sub(EMAIL_PLACEHOLDER, text)
