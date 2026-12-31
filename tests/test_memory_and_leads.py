from __future__ import annotations

import json
from pathlib import Path
import pytest

from src.db import initialize_database
from src.models import ExtractedFact
from src.repositories.clients import (
    create_client,
    delete_client,
    list_client_facts,
    save_confirmed_facts,
)
from src.repositories.leads import get_or_create_lead, list_leads, update_lead_status
from src.repositories.prompts import get_active_prompt
from src.seed import seed_database
from src.services.context_builder import build_llm_context
from src.services.dialogue import add_message, create_client_conversation
from src.services.calendar_service import cancel_google_booking
from src.config import Settings


def test_facts_are_persistent_between_chats_and_isolated_between_clients(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    seed_database(connection, Path(__file__).resolve().parents[1])
    prompt = get_active_prompt(connection)
    client_a = create_client(connection, display_name="Анна")
    client_b = create_client(connection, display_name="Борис")
    chat_a1 = create_client_conversation(connection, client_id=client_a, prompt_version_id=prompt["id"])
    chat_a2 = create_client_conversation(connection, client_id=client_a, prompt_version_id=prompt["id"])
    chat_b1 = create_client_conversation(connection, client_id=client_b, prompt_version_id=prompt["id"])
    source_message = add_message(connection, chat_a1, "user", "Я начинающий и занимаюсь вечером")
    save_confirmed_facts(
        connection,
        client_id=client_a,
        facts=[
            ExtractedFact(key="spanish_level", value="A0", confirmed=True),
            ExtractedFact(key="schedule_preferences", value="вечером", confirmed=True),
        ],
        source_message_id=source_message,
    )
    context_a, metadata_a = build_llm_context(connection, conversation_id=chat_a2, app_timezone="Europe/Zurich")
    context_b, metadata_b = build_llm_context(connection, conversation_id=chat_b1, app_timezone="Europe/Zurich")
    runtime_a = json.loads(context_a[2]["content"].split("\n", 1)[1])
    runtime_b = json.loads(context_b[2]["content"].split("\n", 1)[1])
    assert {fact["fact_key"] for fact in runtime_a["client_facts"]} == {"spanish_level", "schedule_preferences"}
    assert runtime_a["previous_chat_summary"][0]["conversation_id"] == chat_a1
    assert runtime_b["client_facts"] == []
    assert runtime_b["previous_chat_summary"] == []
    assert metadata_a["client_id"] == client_a
    assert metadata_b["client_id"] == client_b


def test_confirmed_facts_only_and_lead_is_deduplicated(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    seed_database(connection, Path(__file__).resolve().parents[1])
    prompt = get_active_prompt(connection)
    client_id = create_client(connection, display_name="Вера", email="vera@example.test", contact_confirmed=True)
    conversation_id = create_client_conversation(connection, client_id=client_id, prompt_version_id=prompt["id"])
    source_message = add_message(connection, conversation_id, "user", "Мне нравится путешествовать")
    saved = save_confirmed_facts(
        connection,
        client_id=client_id,
        facts=[
            ExtractedFact(key="goal", value="путешествия", confirmed=True),
            ExtractedFact(key="budget", value="неизвестно", confirmed=False),
        ],
        source_message_id=source_message,
    )
    assert saved == 1
    assert len(list_client_facts(connection, client_id)) == 1
    course = connection.execute("SELECT id FROM courses WHERE code = 'TRAVEL'").fetchone()
    first_id, first_created = get_or_create_lead(
        connection,
        client_id=client_id,
        conversation_id=conversation_id,
        course_id=course["id"],
        goal="путешествия",
        contact_confirmed=True,
    )
    second_id, second_created = get_or_create_lead(
        connection,
        client_id=client_id,
        conversation_id=conversation_id,
        course_id=course["id"],
        goal="путешествия",
        contact_confirmed=True,
    )
    assert first_created is True
    assert second_id == first_id
    assert second_created is False
    assert len(list_leads(connection)) == 1


def test_client_deletion_cascades_local_memory_and_history(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    seed_database(connection, Path(__file__).resolve().parents[1])
    prompt = get_active_prompt(connection)
    client_id = create_client(connection, display_name="Удаляемый клиент", email="delete@example.test")
    conversation_id = create_client_conversation(connection, client_id=client_id, prompt_version_id=prompt["id"])
    message_id = add_message(connection, conversation_id, "user", "Удалить меня")
    save_confirmed_facts(
        connection,
        client_id=client_id,
        facts=[ExtractedFact(key="goal", value="тест", confirmed=True)],
        source_message_id=message_id,
    )
    request_id = connection.execute(
        """
        INSERT INTO llm_requests(conversation_id, prompt_version_id, model, request_messages_json, status, created_at)
        VALUES (?, ?, ?, ?, 'error', '2026-01-01T00:00:00Z')
        """,
        (conversation_id, prompt["id"], "test", "[]"),
    ).lastrowid
    connection.commit()
    delete_client(connection, client_id)
    assert connection.execute("SELECT COUNT(*) FROM clients WHERE id = ?", (client_id,)).fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM conversations WHERE id = ?", (conversation_id,)).fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM messages WHERE id = ?", (message_id,)).fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM client_facts WHERE client_id = ?", (client_id,)).fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM llm_requests WHERE id = ?", (request_id,)).fetchone()[0] == 0


def test_confirmed_fact_needs_own_source_and_explicit_correction(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    seed_database(connection, Path(__file__).resolve().parents[1])
    prompt = get_active_prompt(connection)
    first = create_client(connection, display_name="Анна")
    second = create_client(connection, display_name="Борис")
    first_chat = create_client_conversation(connection, client_id=first, prompt_version_id=prompt["id"])
    second_chat = create_client_conversation(connection, client_id=second, prompt_version_id=prompt["id"])
    source = add_message(connection, first_chat, "user", "Я начинающий")
    save_confirmed_facts(connection, client_id=first, facts=[
        ExtractedFact(key="spanish_level", value="начинающий", confirmed=True)
    ], source_message_id=source)
    guess = add_message(connection, first_chat, "user", "Расскажите о курсе")
    assert save_confirmed_facts(connection, client_id=first, facts=[
        ExtractedFact(key="spanish_level", value="продвинутый", confirmed=True)
    ], source_message_id=guess) == 0
    assert list_client_facts(connection, first)[0]["fact_value"] == "начинающий"
    with pytest.raises(ValueError, match="этого клиента"):
        save_confirmed_facts(connection, client_id=second, facts=[
            ExtractedFact(key="spanish_level", value="начинающий", confirmed=True)
        ], source_message_id=source)
    correction = add_message(connection, first_chat, "user", "Исправлю: теперь мой уровень продвинутый")
    assert save_confirmed_facts(connection, client_id=first, facts=[
        ExtractedFact(key="spanish_level", value="продвинутый", confirmed=True)
    ], source_message_id=correction) == 1
    assert list_client_facts(connection, first)[0]["fact_value"] == "продвинутый"


def test_lead_deduplicates_across_chats_and_requires_contact(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    seed_database(connection, Path(__file__).resolve().parents[1])
    prompt = get_active_prompt(connection)
    client_id = create_client(connection, display_name="Анна", email="anna@example.test", contact_confirmed=True)
    chat1 = create_client_conversation(connection, client_id=client_id, prompt_version_id=prompt["id"])
    chat2 = create_client_conversation(connection, client_id=client_id, prompt_version_id=prompt["id"])
    course_id = connection.execute("SELECT id FROM courses WHERE code = 'TRAVEL'").fetchone()[0]
    first_id, created = get_or_create_lead(connection, client_id=client_id, conversation_id=chat1,
                                           course_id=course_id, goal="поездка", contact_confirmed=True)
    second_id, created_again = get_or_create_lead(connection, client_id=client_id, conversation_id=chat2,
                                                  course_id=course_id, goal="поездка", contact_confirmed=True)
    assert created and not created_again and first_id == second_id
    with pytest.raises(ValueError, match="подтверждённой записи"):
        update_lead_status(connection, first_id, "booked")
    unconfirmed = create_client(connection, display_name="Неподтверждённый", email="unconfirmed@example.test")
    unconfirmed_chat = create_client_conversation(connection, client_id=unconfirmed, prompt_version_id=prompt["id"])
    with pytest.raises(ValueError, match="подтверждённый контакт"):
        get_or_create_lead(connection, client_id=unconfirmed, conversation_id=unconfirmed_chat,
                           course_id=course_id, goal="поездка", contact_confirmed=True)
    no_contact = create_client(connection, display_name="Без контакта")
    other_chat = create_client_conversation(connection, client_id=no_contact, prompt_version_id=prompt["id"])
    with pytest.raises(ValueError, match="контакт"):
        get_or_create_lead(connection, client_id=no_contact, conversation_id=other_chat,
                           course_id=course_id, goal="поездка", contact_confirmed=True)


def test_external_booking_blocks_client_deletion_until_google_cancel(tmp_path: Path, monkeypatch) -> None:
    connection = initialize_database(tmp_path / "app.db")
    seed_database(connection, Path(__file__).resolve().parents[1])
    prompt = get_active_prompt(connection)
    client_id = create_client(connection, display_name="Анна", email="anna@example.test", contact_confirmed=True)
    chat = create_client_conversation(connection, client_id=client_id, prompt_version_id=prompt["id"])
    lead_id, _ = get_or_create_lead(connection, client_id=client_id, conversation_id=chat,
                                    course_id=None, goal="консультация", contact_confirmed=True)
    connection.execute("""INSERT INTO bookings
        (lead_id, client_id, conversation_id, start_utc, end_utc, timezone, provider,
         provider_event_id, status, idempotency_key, created_at, updated_at)
        VALUES (?, ?, ?, '2027-01-01T10:00:00Z', '2027-01-01T10:30:00Z', 'Europe/Zurich',
                'google', 'event-1', 'google_confirmed', 'test-booking', '2026-01-01', '2026-01-01')""",
        (lead_id, client_id, chat))
    connection.commit()
    with pytest.raises(ValueError, match="внешнюю запись"):
        delete_client(connection, client_id)
    assert connection.execute("SELECT COUNT(*) FROM clients WHERE id = ?", (client_id,)).fetchone()[0] == 1
    called = []
    monkeypatch.setattr("src.services.calendar_service.GoogleCalendarService.delete_event",
                        lambda self, event_id: called.append(event_id))
    settings = Settings(
        project_root=tmp_path, db_path=tmp_path / "app.db", llm_base_url="", llm_api_key="",
        llm_model="", llm_timeout_seconds=2, llm_max_retries=0, llm_temperature=0.4,
        llm_max_tokens=100, app_timezone="Europe/Zurich", calendar_provider="google",
        google_calendar_id="primary", google_oauth_client_file=tmp_path / "client.json",
        google_oauth_token_file=tmp_path / "token.json", demo_allow_local_booking=True,
    )
    booking_id = connection.execute("SELECT id FROM bookings WHERE client_id = ?", (client_id,)).fetchone()[0]
    cancel_google_booking(connection, settings, booking_id)
    assert called == ["event-1"]
    assert connection.execute("SELECT status FROM bookings WHERE id = ?", (booking_id,)).fetchone()[0] == "cancelled"
    delete_client(connection, client_id)
    assert connection.execute("SELECT COUNT(*) FROM clients WHERE id = ?", (client_id,)).fetchone()[0] == 0

