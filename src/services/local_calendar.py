from __future__ import annotations

import sqlite3
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from ..db import utc_now
from ..repositories.bookings import CONFIRMED_BOOKING_STATUSES
from ..repositories.settings import get_calendar_settings


class CalendarError(RuntimeError):
    """A safe calendar error suitable for the UI."""


def _parse_time(value: str) -> time:
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError as exc:
        raise CalendarError(f"Некорректное время в настройках календаря: {value}") from exc


def _local_to_utc(value: datetime, timezone_name: str) -> str:
    aware = value.replace(tzinfo=ZoneInfo(timezone_name))
    utc_value = aware.astimezone(timezone.utc)
    if utc_value.astimezone(ZoneInfo(timezone_name)).replace(tzinfo=None) != value:
        raise CalendarError("Местное время не существует из-за перехода на летнее время.")
    return utc_value.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _utc_to_local(value: str, timezone_name: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.astimezone(ZoneInfo(timezone_name))


def _workday_key(day: date) -> str:
    return ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[day.weekday()]


def ensure_local_slots(
    connection: sqlite3.Connection,
    *,
    timezone_name: str,
    from_date: date | None = None,
) -> int:
    settings = get_calendar_settings(connection)
    start_date = from_date or datetime.now(ZoneInfo(timezone_name)).date()
    horizon = max(1, int(settings["booking_horizon_days"]))
    duration = max(5, int(settings["slot_duration_minutes"]))
    buffer = max(0, int(settings["buffer_minutes"]))
    work_start = _parse_time(str(settings["work_start"]))
    work_end = _parse_time(str(settings["work_end"]))
    workdays = set(settings.get("workdays", []))
    created = 0
    with connection:
        for offset in range(horizon):
            day = start_date + timedelta(days=offset)
            if _workday_key(day) not in workdays:
                continue
            cursor = datetime.combine(day, work_start)
            end_of_day = datetime.combine(day, work_end)
            while cursor + timedelta(minutes=duration) <= end_of_day:
                try:
                    slot_start = _local_to_utc(cursor, timezone_name)
                    slot_end = _local_to_utc(cursor + timedelta(minutes=duration), timezone_name)
                except CalendarError:
                    cursor += timedelta(minutes=duration + buffer)
                    continue
                result = connection.execute(
                    """
                    INSERT OR IGNORE INTO calendar_slots
                        (start_utc, end_utc, capacity, is_active, source, created_at)
                    VALUES (?, ?, 1, 1, 'local', ?)
                    """,
                    (slot_start, slot_end, utc_now()),
                )
                created += result.rowcount
                cursor += timedelta(minutes=duration + buffer)
    return created


def list_available_local_slots(
    connection: sqlite3.Connection,
    *,
    timezone_name: str,
    limit: int = 100,
) -> list[sqlite3.Row]:
    ensure_local_slots(connection, timezone_name=timezone_name)
    rows = connection.execute(
        """
        SELECT slots.*
        FROM calendar_slots AS slots
        WHERE slots.source = 'local' AND slots.is_active = 1
          AND slots.start_utc >= ?
          AND (
            SELECT COUNT(*) FROM bookings
            WHERE bookings.slot_id = slots.id
              AND bookings.status IN ('local_confirmed', 'google_confirmed', 'pending_external')
          ) < slots.capacity
        ORDER BY slots.start_utc LIMIT ?
        """,
        (utc_now(), limit),
    ).fetchall()
    return rows


def format_slot(row: sqlite3.Row, timezone_name: str) -> str:
    start = _utc_to_local(row["start_utc"], timezone_name)
    end = _utc_to_local(row["end_utc"], timezone_name)
    return f"{start:%d.%m.%Y %H:%M}–{end:%H:%M} ({timezone_name})"


def create_local_booking(
    connection: sqlite3.Connection,
    *,
    lead_id: int,
    client_id: int,
    conversation_id: int,
    slot_id: int,
    timezone_name: str,
    idempotency_key: str | None = None,
) -> int:
    idempotency_key = idempotency_key or str(uuid.uuid4())
    with connection:
        slot = connection.execute(
            "SELECT * FROM calendar_slots WHERE id = ? AND source = 'local' AND is_active = 1",
            (slot_id,),
        ).fetchone()
        if slot is None:
            raise CalendarError("Выбранный слот не найден или отключён.")
        if slot["start_utc"] <= utc_now():
            raise CalendarError("Выбранный слот уже прошёл.")
        existing = connection.execute(
            "SELECT id FROM bookings WHERE idempotency_key = ?", (idempotency_key,)
        ).fetchone()
        if existing is not None:
            return int(existing["id"])
        used = connection.execute(
            """
            SELECT COUNT(*) FROM bookings
            WHERE slot_id = ? AND status IN ('local_confirmed', 'google_confirmed', 'pending_external')
            """,
            (slot_id,),
        ).fetchone()[0]
        if int(used) >= int(slot["capacity"]):
            raise CalendarError("Этот слот уже занят. Выберите другое время.")
        conflict = connection.execute(
            """
            SELECT id FROM bookings
            WHERE start_utc < ? AND end_utc > ?
              AND status IN ('local_confirmed', 'google_confirmed', 'pending_external')
            LIMIT 1
            """,
            (slot["end_utc"], slot["start_utc"]),
        ).fetchone()
        if conflict is not None:
            raise CalendarError("В выбранное время уже есть запись.")
        cursor = connection.execute(
            """
            INSERT INTO bookings
                (lead_id, client_id, conversation_id, slot_id, start_utc, end_utc,
                 timezone, provider, status, idempotency_key, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'local', 'local_confirmed', ?, ?, ?)
            """,
            (
                lead_id,
                client_id,
                conversation_id,
                slot_id,
                slot["start_utc"],
                slot["end_utc"],
                timezone_name,
                idempotency_key,
                utc_now(),
                utc_now(),
            ),
        )
    return int(cursor.lastrowid)

