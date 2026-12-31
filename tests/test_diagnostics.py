from __future__ import annotations

import json
from pathlib import Path

from src.config import Settings
from src.db import initialize_database
from src.models import AgentResponse
from src.repositories.clients import create_client
from src.repositories.prompts import get_active_prompt
from src.seed import seed_database
from src.services.chat_service import handle_user_message
from src.services.diagnostics import (
    diagnostics_summary,
    list_diagnostic_events,
    list_diagnostic_requests,
    list_diagnostic_turns,
)
from src.services.dialogue import (
    add_event,
    add_llm_request,
    add_message,
    create_client_conversation,
    finish_llm_request,
)
from src.services.llm_client import LLMError, LLMResult
from src.utils.redaction import redact, redact_json_text


def make_settings(root: Path) -> Settings:
    return Settings(
        project_root=root,
        db_path=root / "app.db",
        llm_base_url="https://llm.example/v1",
        llm_api_key="real-api-key-must-never-be-displayed",
        llm_model="test-model",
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
    client_id = create_client(
        connection,
        display_name="Анна Иванова",
        email="anna@example.test",
        phone="+49 170 123 4567",
    )
    prompt = get_active_prompt(connection)
    conversation_id = create_client_conversation(
        connection,
        client_id=client_id,
        prompt_version_id=prompt["id"],
    )
    return connection, client_id, conversation_id, prompt["id"]


def test_redaction_masks_secrets_and_contacts() -> None:
    value = {
        "Authorization": "Bearer super-secret-token",
        "api_key": "real-api-key",
        "text": "Напишите на anna@example.test или +49 170 123 4567",
    }
    redacted = redact(value)
    assert "super-secret-token" not in str(redacted)
    assert "real-api-key" not in str(redacted)
    assert "anna@example.test" not in str(redacted)
    assert "+49 170 123 4567" not in str(redacted)
    assert redacted["Authorization"] == "<redacted>"
    assert "<phone-redacted>" in redacted["text"]

    json_text = redact_json_text(json.dumps({"prompt": "token=secret-value"}))
    assert json_text is not None
    assert "secret-value" not in json_text


def test_turn_diagnostics_redacts_fact_values(tmp_path: Path) -> None:
    connection, _, conversation_id, _ = prepare(tmp_path)
    add_event(connection, conversation_id, "agent_turn", {
        "stage": "discovery", "intent": "contact",
        "facts": [{"key": "goal", "value": "anna@example.test"}],
        "missing_fields": [], "knowledge_refs": [], "recommended_course_codes": [],
        "context": {"history_truncated": False},
    })
    turns = list_diagnostic_turns(connection)
    assert "anna@example.test" not in json.dumps(turns, ensure_ascii=False)
    assert turns[0]["stage"] == "discovery"


def test_diagnostics_returns_masked_requests_events_and_summary(tmp_path: Path) -> None:
    connection, client_id, conversation_id, prompt_id = prepare(tmp_path)
    request_id = add_llm_request(
        connection,
        conversation_id=conversation_id,
        prompt_version_id=prompt_id,
        model="test-model",
        request_messages=[
            {"role": "system", "content": "api_key=real-api-key Bearer bearer-secret"},
            {"role": "user", "content": "anna@example.test +49 170 123 4567"},
        ],
    )
    finish_llm_request(
        connection,
        request_id,
        raw_payload={"reply": "anna@example.test", "api_key": "real-api-key"},
        usage={"total_tokens": 4},
        duration_ms=12,
        status="success",
    )
    add_event(
        connection,
        conversation_id,
        "unknown_fact",
        {"email": "anna@example.test", "token": "event-secret"},
    )

    requests = list_diagnostic_requests(connection)
    events = list_diagnostic_events(connection)
    summary = diagnostics_summary(connection)
    request_text = json.dumps(requests, ensure_ascii=False)
    event_text = json.dumps(events, ensure_ascii=False)

    assert requests[0]["status"] == "success"
    assert "real-api-key" not in request_text
    assert "bearer-secret" not in request_text
    assert "anna@example.test" not in request_text
    assert "+49 170 123 4567" not in request_text
    assert "event-secret" not in event_text
    assert "anna@example.test" not in event_text
    assert events[0]["event_type"] == "unknown_fact"
    assert events[0]["client"] == "Анна Иванова"
    assert summary == {
        "llm_requests": 1,
        "llm_errors": 0,
        "events": 1,
        "unknown_facts": 1,
        "bookings": 0,
    }


def test_chat_llm_error_is_logged_without_fake_reply(tmp_path: Path, monkeypatch) -> None:
    connection, _, conversation_id, _ = prepare(tmp_path)

    def fail_complete(self, messages):
        raise LLMError("LLM API вернул HTTP 503.")

    monkeypatch.setattr(
        "src.services.chat_service.OpenAICompatibleClient.complete",
        fail_complete,
    )
    reply, error, _ = handle_user_message(
        connection,
        make_settings(tmp_path),
        conversation_id=conversation_id,
        user_text="У меня вопрос о курсе",
    )

    assert reply is None
    assert error == "LLM API вернул HTTP 503."
    assert connection.execute(
        "SELECT COUNT(*) FROM messages WHERE conversation_id = ? AND role = 'assistant'",
        (conversation_id,),
    ).fetchone()[0] == 0
    request = connection.execute(
        "SELECT status, error_text FROM llm_requests WHERE conversation_id = ?",
        (conversation_id,),
    ).fetchone()
    assert request["status"] == "error"
    assert request["error_text"] == "LLM API вернул HTTP 503."
    event = connection.execute(
        "SELECT event_type, payload_json FROM conversation_events WHERE conversation_id = ?",
        (conversation_id,),
    ).fetchone()
    assert event["event_type"] == "llm_error"
    assert "HTTP 503" in event["payload_json"]
    assert diagnostics_summary(connection)["llm_errors"] == 1


def test_chat_success_links_assistant_message_to_llm_request(tmp_path: Path, monkeypatch) -> None:
    connection, _, conversation_id, _ = prepare(tmp_path)
    response = AgentResponse(
        reply="Добрый день!",
        stage="greeting",
        intent="greet",
    )
    monkeypatch.setattr(
        "src.services.chat_service.OpenAICompatibleClient.complete",
        lambda self, messages: LLMResult(
            parsed=response,
            raw_payload={"choices": []},
            usage={"total_tokens": 8},
            duration_ms=3,
        ),
    )

    reply, error, _ = handle_user_message(
        connection,
        make_settings(tmp_path),
        conversation_id=conversation_id,
        user_text="Привет",
    )

    assert error is None
    assert reply is not None
    message = connection.execute(
        "SELECT role, content, llm_request_id FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT 1",
        (conversation_id,),
    ).fetchone()
    assert message["role"] == "assistant"
    assert message["content"] == "Добрый день!"
    assert message["llm_request_id"] is not None
    turns = list_diagnostic_turns(connection)
    assert len(turns) == 1
    assert turns[0]["stage"] == "greeting"
    assert turns[0]["intent"] == "greet"
    requests = list_diagnostic_requests(connection)
    assert requests[0]["prompt_version_no"] == 1
    assert requests[0]["context_chars"] > 0


def test_context_truncation_is_logged(tmp_path: Path, monkeypatch) -> None:
    connection, _, conversation_id, _ = prepare(tmp_path)
    for index in range(22):
        add_message(connection, conversation_id, "user", f"История {index}")
    monkeypatch.setattr(
        "src.services.chat_service.OpenAICompatibleClient.complete",
        lambda self, messages: LLMResult(
            parsed=AgentResponse(reply="Ответ", stage="discovery", intent="learn"),
            raw_payload={"choices": []}, usage=None, duration_ms=1,
        ),
    )
    _, error, _ = handle_user_message(connection, make_settings(tmp_path),
                                      conversation_id=conversation_id, user_text="Новый вопрос")
    assert error is None
    types = {row[0] for row in connection.execute(
        "SELECT event_type FROM conversation_events WHERE conversation_id = ?", (conversation_id,)
    )}
    assert "context_truncated" in types
    assert "agent_turn" in types
