from __future__ import annotations

from datetime import datetime, timedelta
from dataclasses import replace
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from src.config import Settings
from src.db import initialize_database
from src.repositories.clients import create_client
from src.repositories.leads import get_or_create_lead
from src.repositories.prompts import get_active_prompt
from src.repositories.settings import set_setting
from src.seed import seed_database
from src.services.calendar_service import book_slot, list_available_slots, reconcile_pending_google_booking
from src.services.local_calendar import CalendarError, ensure_local_slots
from src.services.google_calendar import GoogleCalendarService, GoogleCalendarInsertError
from src.services.dialogue import create_client_conversation


def make_settings(root: Path) -> Settings:
    return Settings(
        project_root=root,
        db_path=root / "app.db",
        llm_base_url="",
        llm_api_key="",
        llm_model="",
        llm_timeout_seconds=2,
        llm_max_retries=0,
        llm_temperature=0.4,
        llm_max_tokens=100,
        app_timezone="Europe/Zurich",
        calendar_provider="local",
        google_calendar_id="primary",
        google_oauth_client_file=root / "client.json",
        google_oauth_token_file=root / "token.json",
        demo_allow_local_booking=True,
    )


def prepare(tmp_path: Path):
    connection = initialize_database(tmp_path / "app.db")
    seed_database(connection, Path(__file__).resolve().parents[1])
    set_setting(
        connection,
        "calendar",
        {
            "workdays": ["mon"],
            "work_start": "10:00",
            "work_end": "12:00",
            "slot_duration_minutes": 30,
            "buffer_minutes": 0,
            "booking_horizon_days": 14,
        },
    )
    client_id = create_client(connection, display_name="Тестовый клиент", email="test@example.test", contact_confirmed=True)
    prompt = get_active_prompt(connection)
    conversation_id = create_client_conversation(connection, client_id=client_id, prompt_version_id=prompt["id"])
    course = connection.execute("SELECT id, title FROM courses WHERE code = 'TRAVEL'").fetchone()
    lead_id, _ = get_or_create_lead(
        connection,
        client_id=client_id,
        conversation_id=conversation_id,
        course_id=course["id"],
        goal="путешествия",
        status="booking_requested",
        contact_confirmed=True,
    )
    return connection, make_settings(tmp_path), client_id, conversation_id, lead_id, course


def test_local_slots_and_booking_are_idempotent(tmp_path: Path) -> None:
    connection, settings, client_id, conversation_id, lead_id, course = prepare(tmp_path)
    today = datetime.now(ZoneInfo(settings.app_timezone)).date()
    next_monday = today + timedelta(days=(7 - today.weekday()) % 7 or 7)
    ensure_local_slots(connection, timezone_name=settings.app_timezone, from_date=next_monday)
    slots = list_available_slots(connection, settings)
    assert slots
    booking_id = book_slot(
        connection,
        settings,
        lead_id=lead_id,
        client_id=client_id,
        conversation_id=conversation_id,
        slot=slots[0],
        client_name="Тестовый клиент",
        contact="test@example.test",
        course_title=course["title"],
        confirmed_by_client=True,
    )
    assert connection.execute("SELECT status FROM bookings WHERE id = ?", (booking_id,)).fetchone()[0] == "local_confirmed"
    # A second call with the same generated slot is rejected by the capacity/conflict check.
    with pytest.raises(CalendarError, match="занят|запись"):
        book_slot(
            connection,
            settings,
            lead_id=lead_id,
            client_id=client_id,
            conversation_id=conversation_id,
            slot=slots[0],
            client_name="Тестовый клиент",
            contact="test@example.test",
            course_title=course["title"],
            confirmed_by_client=True,
        )


def test_local_booking_requires_contact_and_explicit_slot_exists(tmp_path: Path) -> None:
    connection, settings, client_id, conversation_id, lead_id, course = prepare(tmp_path)
    today = datetime.now(ZoneInfo(settings.app_timezone)).date()
    next_monday = today + timedelta(days=(7 - today.weekday()) % 7 or 7)
    ensure_local_slots(connection, timezone_name=settings.app_timezone, from_date=next_monday)
    slots = list_available_slots(connection, settings)
    with pytest.raises(CalendarError, match="имя и один контакт"):
        book_slot(
            connection,
            settings,
            lead_id=lead_id,
            client_id=client_id,
            conversation_id=conversation_id,
            slot=slots[0],
            client_name="",
            contact="",
            course_title=course["title"],
            confirmed_by_client=True,
        )


def test_google_mode_does_not_fallback_to_local(tmp_path: Path, monkeypatch) -> None:
    connection, settings, client_id, conversation_id, lead_id, course = prepare(tmp_path)
    google_settings = Settings(
        **{
            **settings.__dict__,
            "calendar_provider": "google",
            "google_oauth_client_file": tmp_path / "missing_credentials.json",
        }
    )
    from src.services import calendar_service

    monkeypatch.setattr(
        calendar_service.GoogleCalendarService,
        "freebusy",
        lambda self, **kwargs: (_ for _ in ()).throw(CalendarError("OAuth-файл Google не найден.")),
    )
    slot = type("Slot", (), {"slot_id": None, "start_utc": "2026-11-09T09:00:00Z", "end_utc": "2026-11-09T09:30:00Z"})()
    with pytest.raises(CalendarError, match="OAuth"):
        book_slot(
            connection,
            google_settings,
            lead_id=lead_id,
            client_id=client_id,
            conversation_id=conversation_id,
            slot=slot,
            client_name="Тестовый клиент",
            contact="test@example.test",
            course_title=course["title"],
            confirmed_by_client=True,
        )
    assert connection.execute("SELECT COUNT(*) FROM bookings").fetchone()[0] == 0


def test_booking_requires_explicit_confirmation(tmp_path: Path) -> None:
    connection, settings, client_id, conversation_id, lead_id, course = prepare(tmp_path)
    with pytest.raises(CalendarError, match="явное подтверждение"):
        book_slot(connection, settings, lead_id=lead_id, client_id=client_id,
                  conversation_id=conversation_id, slot=type("Slot", (), {"slot_id": 1})(),
                  client_name="Тестовый клиент", contact="test@example.test",
                  course_title=course["title"])
    assert connection.execute("SELECT COUNT(*) FROM bookings").fetchone()[0] == 0


def test_google_booking_confirms_only_returned_event(tmp_path: Path, monkeypatch) -> None:
    connection, settings, client_id, conversation_id, lead_id, course = prepare(tmp_path)
    google_settings = replace(settings, calendar_provider="google")
    set_setting(connection, "calendar", {
        "workdays": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
        "work_start": "10:00", "work_end": "11:00", "slot_duration_minutes": 30,
        "buffer_minutes": 10, "booking_horizon_days": 2,
    })
    monkeypatch.setattr("src.services.calendar_service.GoogleCalendarService.freebusy",
                        lambda self, **kwargs: [])
    created_ids = []
    def create_event(self, **kwargs):
        created_ids.append(kwargs["event_id"])
        return {"id": kwargs["event_id"]}
    monkeypatch.setattr("src.services.calendar_service.GoogleCalendarService.create_event", create_event)
    slot = list_available_slots(connection, google_settings)[0]
    booking_id = book_slot(connection, google_settings, lead_id=lead_id, client_id=client_id,
                           conversation_id=conversation_id, slot=slot, client_name="Тестовый клиент",
                           contact="test@example.test", course_title=course["title"],
                           confirmed_by_client=True)
    booking = connection.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    assert booking["status"] == "google_confirmed"
    assert booking["provider_event_id"] == created_ids[0] == booking["idempotency_key"]
    with pytest.raises(CalendarError):
        book_slot(connection, google_settings, lead_id=lead_id, client_id=client_id,
                  conversation_id=conversation_id, slot=slot, client_name="Тестовый клиент",
                  contact="test@example.test", course_title=course["title"], confirmed_by_client=True)
    assert connection.execute("SELECT COUNT(*) FROM bookings").fetchone()[0] == 1


def test_ambiguous_google_insert_stays_pending_until_reconciled(tmp_path: Path, monkeypatch) -> None:
    connection, settings, client_id, conversation_id, lead_id, course = prepare(tmp_path)
    google_settings = replace(settings, calendar_provider="google")
    set_setting(connection, "calendar", {
        "workdays": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
        "work_start": "10:00", "work_end": "11:00", "slot_duration_minutes": 30,
        "buffer_minutes": 0, "booking_horizon_days": 2,
    })
    monkeypatch.setattr("src.services.calendar_service.GoogleCalendarService.freebusy",
                        lambda self, **kwargs: [])
    monkeypatch.setattr("src.services.calendar_service.GoogleCalendarService.create_event",
                        lambda self, **kwargs: (_ for _ in ()).throw(CalendarError("timeout")))
    monkeypatch.setattr("src.services.calendar_service.GoogleCalendarService.get_event",
                        lambda self, event_id: None)
    slot = list_available_slots(connection, google_settings)[0]
    with pytest.raises(CalendarError, match="ожидает проверки"):
        book_slot(connection, google_settings, lead_id=lead_id, client_id=client_id,
                  conversation_id=conversation_id, slot=slot, client_name="Тестовый клиент",
                  contact="test@example.test", course_title=course["title"],
                  confirmed_by_client=True)
    booking = connection.execute("SELECT * FROM bookings").fetchone()
    assert booking["status"] == "pending_external" and booking["provider_event_id"] is None
    monkeypatch.setattr("src.services.calendar_service.GoogleCalendarService.get_event",
                        lambda self, event_id: {"id": event_id, "status": "confirmed"})
    assert reconcile_pending_google_booking(connection, google_settings, booking["id"]) == "google_confirmed"
    assert connection.execute("SELECT status FROM bookings WHERE id = ?", (booking["id"],)).fetchone()[0] == "google_confirmed"


def test_google_freebusy_embedded_error_is_not_treated_as_empty(tmp_path: Path, monkeypatch) -> None:
    service = GoogleCalendarService(replace(make_settings(tmp_path), calendar_provider="google"))
    class Request:
        def execute(self):
            return {"calendars": {"primary": {"errors": [{"reason": "notFound"}], "busy": []}}}
    class FreeBusy:
        def query(self, **kwargs):
            return Request()
    class FakeService:
        def freebusy(self):
            return FreeBusy()
    monkeypatch.setattr(service, "_service", lambda: FakeService())
    with pytest.raises(CalendarError, match="не подтвердил доступность"):
        service.freebusy(start_utc="2027-01-01T10:00:00Z", end_utc="2027-01-01T11:00:00Z")


def test_definite_google_rejection_is_failed_not_confirmed(tmp_path: Path, monkeypatch) -> None:
    connection, settings, client_id, conversation_id, lead_id, course = prepare(tmp_path)
    google_settings = replace(settings, calendar_provider="google")
    set_setting(connection, "calendar", {
        "workdays": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
        "work_start": "10:00", "work_end": "11:00", "slot_duration_minutes": 30,
        "buffer_minutes": 0, "booking_horizon_days": 2,
    })
    monkeypatch.setattr("src.services.calendar_service.GoogleCalendarService.freebusy",
                        lambda self, **kwargs: [])
    monkeypatch.setattr("src.services.calendar_service.GoogleCalendarService.create_event",
                        lambda self, **kwargs: (_ for _ in ()).throw(
                            GoogleCalendarInsertError("HTTP 403", outcome_uncertain=False)))
    monkeypatch.setattr("src.services.calendar_service.GoogleCalendarService.get_event",
                        lambda self, event_id: None)
    slot = list_available_slots(connection, google_settings)[0]
    with pytest.raises(CalendarError, match="HTTP 403"):
        book_slot(connection, google_settings, lead_id=lead_id, client_id=client_id,
                  conversation_id=conversation_id, slot=slot, client_name="Тестовый клиент",
                  contact="test@example.test", course_title=course["title"],
                  confirmed_by_client=True)
    assert connection.execute("SELECT status FROM bookings").fetchone()[0] == "failed"


def test_invalid_calendar_settings_are_rejected(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    with pytest.raises(ValueError):
        set_setting(connection, "calendar", {
            "workdays": ["mon"], "work_start": "18:00", "work_end": "10:00",
            "slot_duration_minutes": 30, "buffer_minutes": 10, "booking_horizon_days": 30,
        })

