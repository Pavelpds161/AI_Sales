from __future__ import annotations

import json
import re
from typing import Any


EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-])([A-Za-z0-9._%+-]*)(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
PHONE_RE = re.compile(r"(?<!\d)(\+?\d[\d\s().-]{6,}\d)(?!\d)")
BEARER_RE = re.compile(r"(?i)(Bearer\s+)[^\s,]+")
SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)([\"']?(?:api[_-]?key|token|secret|password|authorization)[\"']?\s*[:=]\s*[\"']?)[^\"'\s,}]+"
)


def redact_text(value: str) -> str:
    value = BEARER_RE.sub(r"\1<redacted>", value)
    value = SECRET_ASSIGNMENT_RE.sub(r"\1<redacted>", value)
    value = EMAIL_RE.sub(lambda match: f"{match.group(1)}***{match.group(3)}", value)
    value = PHONE_RE.sub("<phone-redacted>", value)
    return value


def redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if str(key).lower() in {"authorization", "api_key", "apikey", "token", "secret", "password"}:
                result[key] = "<redacted>"
            else:
                result[key] = redact(item)
        return result
    return value


def redact_json_text(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return redact_text(value)
    return json.dumps(redact(parsed), ensure_ascii=False, indent=2)

