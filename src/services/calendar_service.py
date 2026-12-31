from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from ..config import Settings
from ..db import utc_now
from ..repositories.bookings import update_booking_status
from ..repositories.leads import update_lead_status
from ..repositories.settings import get_calendar_settings
from .dialogue import add_event
from .google_calendar import GoogleCalendarService, GoogleCalendarInsertError
from .local_calendar import (
    CalendarError,
    _local_to_utc,
    _parse_time,
    _workday_key,
    create_local_booking,
    format_slot,
    list_available_local_slots,
)


@dataclass(frozen=True)
class AvailableSlot:
    slot_id: int | None
    start_utc: str
    end_utc: str
    label: str
    source: str


def _google_candidates(connection: sqlite3.Connection, settings: Settings) -> list[AvailableSlot]:
    calendar = get_calendar_settings(connection)
    timezone_name = settings.app_timezone
    today = datetime.now(ZoneInfo(timezone_name)).date()
    horizon = max(1, int(calendar["booking_horizon_days"]))
    duration = max(5, int(calendar["slot_duration_minutes"]))
    buffer = max(0, int(calendar["buffer_minutes"]))
    work_start = _parse_time(str(calendar["work_start"]))
    work_end = _parse_time(str(calendar["work_end"]))
    workdays = set(calendar.get("workdays", []))
    candidates: list[AvailableSlot] = []
    for offset in range(horizon):
        day = today + timedelta(days=offset)
        if _workday_key(day) not in workdays:
            continue
        cursor = datetime.combine(day, work_start)
        end_of_day = datetime.combine(day, work_end)
        while cursor + timedelta(minutes=duration) <= end_of_day:
            try:
                start_utc = _local_to_utc(cursor, timezone_name)
                end_utc = _local_to_utc(cursor + timedelta(minutes=duration), timezone_name)
            except CalendarError:
                cursor += timedelta(minutes=duration + buffer)
                continue
            if start_utc <= utc_now():
                cursor += timedelta(minutes=duration + buffer)
                continue
            candidates.append(
                AvailableSlot(
                    slot_id=None,
                    start_utc=start_utc,
                    end_utc=end_utc,
                    label=f"{cursor:%d.%m.%Y %H:%M}–{(cursor + timedelta(minutes=duration)):%H:%M} ({timezone_name})",
                    source="google",
                )
            )
            cursor += timedelta(minutes=duration + buffer)
    if not candidates:
        return []
    busy = GoogleCalendarService(settings).freebusy(
        start_utc=(datetime.fromisoformat(candidates[0].start_utc.replace("Z", "+00:00")) - timedelta(minutes=buffer)).isoformat(),
        end_utc=(datetime.fromisoformat(candidates[-1].end_utc.replace("Z", "+00:00")) + timedelta(minutes=buffer)).isoformat(),
    )
    busy_ranges = [
        (
            datetime.fromisoformat(item["start"].replace("Z", "+00:00")),
            datetime.fromisoformat(item["end"].replace("Z", "+00:00")),
        )
        for item in busy
        if item.get("start") and item.get("end")
    ]
    local_conflicts = connection.execute(
        """
        SELECT start_utc, end_utc FROM bookings
        WHERE status IN ('local_confirmed', 'google_confirmed', 'pending_external')
          AND start_utc < ? AND end_utc > ?
        """,
        (candidates[-1].end_utc, candidates[0].start_utc),
    ).fetchall()
    result: list[AvailableSlot] = []
    for candidate in candidates:
        start = datetime.fromisoformat(candidate.start_utc.replace("Z", "+00:00"))
        end = datetime.fromisoformat(candidate.end_utc.replace("Z", "+00:00"))
        padded_start = start - timedelta(minutes=buffer)
        padded_end = end + timedelta(minutes=buffer)
        if any(padded_start < busy_end and padded_end > busy_start for busy_start, busy_end in busy_ranges):
            continue
        if any(padded_start < datetime.fromisoformat(row["end_utc"].replace("Z", "+00:00"))
               and padded_end > datetime.fromisoformat(row["start_utc"].replace("Z", "+00:00"))
               for row in local_conflicts):
            continue
        result.append(candidate)
    return result


def list_available_slots(connection: sqlite3.Connection, settings: Settings, limit: int = 100) -> list[AvailableSlot]:
    if settings.calendar_provider == "local":
        return [
            AvailableSlot(
                slot_id=row["id"],
                start_utc=row["start_utc"],
                end_utc=row["end_utc"],
                label=format_slot(row, settings.app_timezone),
                source="local",
            )
            for row in list_available_local_slots(
                connection, timezone_name=settings.app_timezone, limit=limit
            )
        ]
    if settings.calendar_provider == "google":
        return _google_candidates(connection, settings)[:limit]
    raise CalendarError(f"Неизвестный CALENDAR_PROVIDER: {settings.calendar_provider}")


def _check_db_conflict(connection: sqlite3.Connection, start_utc: str, end_utc: str) -> None:
    conflict = connection.execute(
        """
        SELECT id FROM bookings
        WHERE start_utc < ? AND end_utc > ?
          AND status IN ('local_confirmed', 'google_confirmed', 'pending_external')
        LIMIT 1
        """,
        (end_utc, start_utc),
    ).fetchone()
    if conflict is not None:
        raise CalendarError("В выбранное время уже есть запись.")


def book_slot(
    connection: sqlite3.Connection,
    settings: Settings,
    *,
    lead_id: int,
    client_id: int,
    conversation_id: int,
    slot: AvailableSlot,
    client_name: str,
    contact: str,
    course_title: str,
    confirmed_by_client: bool = False,
) -> int:
    if not confirmed_by_client:
        raise CalendarError("Для записи требуется явное подтверждение клиента.")
    if not client_name.strip() or not contact.strip():
        raise CalendarError("Для бронирования нужны имя и один контакт клиента.")
    ownership = connection.execute(
        """SELECT leads.id FROM leads JOIN clients ON clients.id = leads.client_id
           JOIN conversations ON conversations.id = ? AND conversations.client_id = clients.id
           WHERE leads.id = ? AND leads.client_id = ? AND clients.contact_confirmed = 1""",
        (conversation_id, lead_id, client_id),
    ).fetchone()
    if ownership is None:
        raise CalendarError("Заявка, клиент и беседа не согласованы или контакт не подтверждён.")
    if settings.calendar_provider == "local":
        if slot.slot_id is None:
            raise CalendarError("Локальный слот имеет некорректный идентификатор.")
        booking_id = create_local_booking(
            connection,
            lead_id=lead_id,
            client_id=client_id,
            conversation_id=conversation_id,
            slot_id=slot.slot_id,
            timezone_name=settings.app_timezone,
        )
        update_lead_status(connection, lead_id, "booked")
        add_event(connection, conversation_id, "booking_confirmed", {
            "booking_id": booking_id, "provider": "local", "start_utc": slot.start_utc,
        })
        return booking_id
    if settings.calendar_provider != "google":
        raise CalendarError(f"Неизвестный CALENDAR_PROVIDER: {settings.calendar_provider}")
    if getattr(slot, "source", "google") != "google":
        raise CalendarError("Слот не относится к Google Calendar.")
    candidate = next(
        (item for item in _google_candidates(connection, settings)
         if item.start_utc == slot.start_utc and item.end_utc == slot.end_utc), None
    )
    if candidate is None:
        raise CalendarError("Выбранный слот больше не доступен.")

    google = GoogleCalendarService(settings)
    # FreeBusy is repeated immediately before insert; local conflicts are checked in the same transaction.
    busy = google.freebusy(start_utc=slot.start_utc, end_utc=slot.end_utc)
    if busy:
        raise CalendarError("Google Calendar сообщил, что слот уже занят.")
    with connection:
        _check_db_conflict(connection, slot.start_utc, slot.end_utc)
        idempotency_key = uuid.uuid4().hex
        cursor = connection.execute(
            """
            INSERT INTO bookings
                (lead_id, client_id, conversation_id, start_utc, end_utc, timezone,
                 provider, status, idempotency_key, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'google', 'pending_external', ?, ?, ?)
            """,
            (
                lead_id,
                client_id,
                conversation_id,
                slot.start_utc,
                slot.end_utc,
                settings.app_timezone,
                idempotency_key,
                utc_now(),
                utc_now(),
            ),
        )
        booking_id = int(cursor.lastrowid)
    try:
        event = google.create_event(
            start_utc=slot.start_utc,
            end_utc=slot.end_utc,
            timezone_name=settings.app_timezone,
            summary=f"Hola Claro — консультация для {client_name}",
            description=f"Вводная консультация Hola Claro. Программа: {course_title}.",
            attendee_email=contact if "@" in contact else None,
            event_id=idempotency_key,
        )
    except Exception as exc:
        try:
            existing_event = google.get_event(idempotency_key)
        except Exception:
            existing_event = None
        if existing_event and existing_event.get("id") == idempotency_key and existing_event.get("status") != "cancelled":
            event = existing_event
        else:
            if isinstance(exc, GoogleCalendarInsertError) and not exc.outcome_uncertain:
                update_booking_status(connection, booking_id, status="failed", error_text=str(exc))
                raise CalendarError(str(exc)) from exc
            update_booking_status(
                connection, booking_id, status="pending_external",
                error_text="Результат Google Calendar неясен; проверьте событие перед новой попыткой.",
            )
            raise CalendarError("Результат Google Calendar неясен; запись ожидает проверки.") from exc
    if event.get("id") != idempotency_key:
        error = CalendarError("Google Calendar не вернул идентификатор события; бронь не подтверждена.")
        update_booking_status(connection, booking_id, status="pending_external", error_text=str(error))
        raise error
    update_booking_status(
        connection,
        booking_id,
        status="google_confirmed",
        provider_event_id=event.get("id"),
    )
    update_lead_status(connection, lead_id, "booked")
    add_event(connection, conversation_id, "booking_confirmed", {
        "booking_id": booking_id, "provider": "google", "start_utc": slot.start_utc,
    })
    return booking_id


def cancel_google_booking(
    connection: sqlite3.Connection, settings: Settings, booking_id: int
) -> None:
    booking = connection.execute(
        "SELECT provider, provider_event_id, status, conversation_id FROM bookings WHERE id = ?", (booking_id,)
    ).fetchone()
    if booking is None or booking["provider"] != "google" or booking["status"] != "google_confirmed":
        raise CalendarError("Выберите подтверждённую запись Google Calendar.")
    if not booking["provider_event_id"]:
        raise CalendarError("У записи нет Google Event ID; её нельзя считать отменённой автоматически.")
    GoogleCalendarService(settings).delete_event(booking["provider_event_id"])
    update_booking_status(connection, booking_id, status="cancelled")
    add_event(connection, booking["conversation_id"], "booking_cancelled", {"booking_id": booking_id})


def reconcile_pending_google_booking(
    connection: sqlite3.Connection, settings: Settings, booking_id: int
) -> str:
    booking = connection.execute(
        "SELECT idempotency_key, lead_id, conversation_id, start_utc, provider, status FROM bookings WHERE id = ?", (booking_id,)
    ).fetchone()
    if booking is None or booking["provider"] != "google" or booking["status"] != "pending_external":
        raise CalendarError("Выберите запись Google со статусом pending_external.")
    event = GoogleCalendarService(settings).get_event(booking["idempotency_key"])
    if event is None:
        return "pending_external"
    if event.get("id") != booking["idempotency_key"] or event.get("status") == "cancelled":
        raise CalendarError("Google не подтвердил действующее событие для этой записи.")
    update_booking_status(connection, booking_id, status="google_confirmed", provider_event_id=event["id"])
    update_lead_status(connection, booking["lead_id"], "booked")
    add_event(connection, booking["conversation_id"], "booking_confirmed", {
        "booking_id": booking_id, "provider": "google", "start_utc": booking["start_utc"],
    })
    return "google_confirmed"

