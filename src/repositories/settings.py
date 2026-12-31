from __future__ import annotations

import json
import sqlite3
from typing import Any
from pydantic import ValidationError

from ..db import utc_now
from ..models import CalendarSettings


DEFAULT_CALENDAR_SETTINGS: dict[str, Any] = {
    "workdays": ["mon", "tue", "wed", "thu", "fri"],
    "work_start": "10:00",
    "work_end": "19:00",
    "slot_duration_minutes": 30,
    "buffer_minutes": 10,
    "booking_horizon_days": 30,
}


def get_setting(connection: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = connection.execute("SELECT value_json FROM app_settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return default
    try:
        return json.loads(row["value_json"])
    except (TypeError, json.JSONDecodeError):
        return default


def set_setting(connection: sqlite3.Connection, key: str, value: Any) -> None:
    if key == "calendar":
        value = CalendarSettings.model_validate(value).model_dump()
    with connection:
        connection.execute(
            """
            INSERT INTO app_settings(key, value_json, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
            """,
            (key, json.dumps(value, ensure_ascii=False), utc_now()),
        )


def get_calendar_settings(connection: sqlite3.Connection) -> dict[str, Any]:
    stored = get_setting(connection, "calendar", {})
    result = dict(DEFAULT_CALENDAR_SETTINGS)
    if isinstance(stored, dict):
        result.update(stored)
    try:
        return CalendarSettings.model_validate(result).model_dump()
    except ValidationError:
        return CalendarSettings.model_validate(DEFAULT_CALENDAR_SETTINGS).model_dump()

