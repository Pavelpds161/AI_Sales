from __future__ import annotations

import json
import sqlite3
from typing import Any

from ..db import json_dumps, utc_now
from ..models import AgentResponse, dump_agent_response
from ..repositories.clients import create_client


MAX_HISTORY_MESSAGES = 20


def ensure_demo_conversation(connection: sqlite3.Connection, prompt_version_id: int) -> int:
    row = connection.execute(
        "SELECT id FROM clients WHERE display_name = ? AND deleted_at IS NULL LIMIT 1",
        ("Демо-клиент этап 5",),
    ).fetchone()
    now = utc_now()
    with connection:
        if row is None:
            cursor = connection.execute(
                "INSERT INTO clients(display_name, created_at, updated_at) VALUES (?, ?, ?)",
                ("Демо-клиент этап 5", now, now),
            )
            client_id = int(cursor.lastrowid)
        else:
            client_id = int(row["id"])
        conversation = connection.execute(
            """
            SELECT id FROM conversations
            WHERE client_id = ? AND status = 'open'
            ORDER BY updated_at DESC, id DESC LIMIT 1
            """,
            (client_id,),
        ).fetchone()
        if conversation is not None:
            return int(conversation["id"])
        cursor = connection.execute(
            """
            INSERT INTO conversations
                (client_id, prompt_version_id, title, funnel_stage, status, created_at, updated_at)
            VALUES (?, ?, ?, 'greeting', 'open', ?, ?)
            """,
            (client_id, prompt_version_id, "Демо-чат", now, now),
        )
        conversation_id = int(cursor.lastrowid)
        connection.execute(
            """
            INSERT INTO conversation_state
                (conversation_id, stage, intent, missing_fields_json, used_knowledge_ids_json, updated_at)
            VALUES (?, 'greeting', 'start', '[]', '[]', ?)
            """,
            (conversation_id, now),
        )
        return conversation_id


def create_new_demo_conversation(connection: sqlite3.Connection, prompt_version_id: int) -> int:
    now = utc_now()
    with connection:
        client = connection.execute(
            "SELECT id FROM clients WHERE display_name = ? AND deleted_at IS NULL LIMIT 1",
            ("Демо-клиент этап 5",),
        ).fetchone()
        if client is None:
            cursor = connection.execute(
                "INSERT INTO clients(display_name, created_at, updated_at) VALUES (?, ?, ?)",
                ("Демо-клиент этап 5", now, now),
            )
            client_id = int(cursor.lastrowid)
        else:
            client_id = int(client["id"])
        cursor = connection.execute(
            """
            INSERT INTO conversations
                (client_id, prompt_version_id, title, funnel_stage, status, created_at, updated_at)
            VALUES (?, ?, ?, 'greeting', 'open', ?, ?)
            """,
            (client_id, prompt_version_id, "Демо-чат", now, now),
        )
        conversation_id = int(cursor.lastrowid)
        connection.execute(
            """
            INSERT INTO conversation_state
                (conversation_id, stage, intent, missing_fields_json, used_knowledge_ids_json, updated_at)
            VALUES (?, 'greeting', 'start', '[]', '[]', ?)
            """,
            (conversation_id, now),
        )
        return conversation_id


def create_client_conversation(
    connection: sqlite3.Connection,
    *,
    client_id: int,
    prompt_version_id: int,
    title: str = "Новый чат",
) -> int:
    client = connection.execute(
        "SELECT id FROM clients WHERE id = ? AND deleted_at IS NULL", (client_id,)
    ).fetchone()
    if client is None:
        raise ValueError("Клиент не найден.")
    now = utc_now()
    with connection:
        cursor = connection.execute(
            """
            INSERT INTO conversations
                (client_id, prompt_version_id, title, funnel_stage, status, created_at, updated_at)
            VALUES (?, ?, ?, 'greeting', 'open', ?, ?)
            """,
            (client_id, prompt_version_id, title.strip() or "Новый чат", now, now),
        )
        conversation_id = int(cursor.lastrowid)
        connection.execute(
            """
            INSERT INTO conversation_state
                (conversation_id, stage, intent, missing_fields_json, used_knowledge_ids_json, updated_at)
            VALUES (?, 'greeting', 'start', '[]', '[]', ?)
            """,
            (conversation_id, now),
        )
    return conversation_id


def list_client_conversations(connection: sqlite3.Connection, client_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT * FROM conversations WHERE client_id = ?
        ORDER BY updated_at DESC, id DESC
        """,
        (client_id,),
    ).fetchall()



def get_conversation(connection: sqlite3.Connection, conversation_id: int) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
    ).fetchone()


def list_messages(connection: sqlite3.Connection, conversation_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id", (conversation_id,)
    ).fetchall()


def add_message(
    connection: sqlite3.Connection,
    conversation_id: int,
    role: str,
    content: str,
    llm_request_id: int | None = None,
) -> int:
    if role not in {"user", "assistant"}:
        raise ValueError("Недопустимая роль сообщения.")
    now = utc_now()
    with connection:
        cursor = connection.execute(
            """
            INSERT INTO messages(conversation_id, role, content, created_at, llm_request_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (conversation_id, role, content, now, llm_request_id),
        )
        connection.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id)
        )
    return int(cursor.lastrowid)


def add_llm_request(
    connection: sqlite3.Connection,
    *,
    conversation_id: int,
    prompt_version_id: int,
    model: str,
    request_messages: list[dict[str, str]],
) -> int:
    with connection:
        cursor = connection.execute(
            """
            INSERT INTO llm_requests
                (conversation_id, prompt_version_id, model, request_messages_json, status, created_at)
            VALUES (?, ?, ?, ?, 'pending', ?)
            """,
            (conversation_id, prompt_version_id, model, json_dumps(request_messages), utc_now()),
        )
    return int(cursor.lastrowid)


def finish_llm_request(
    connection: sqlite3.Connection,
    request_id: int,
    *,
    response: AgentResponse | None = None,
    raw_payload: dict[str, Any] | None = None,
    usage: dict[str, Any] | None = None,
    duration_ms: int | None = None,
    status: str,
    error_text: str | None = None,
) -> None:
    response_payload = dump_agent_response(response) if response is not None else raw_payload
    with connection:
        connection.execute(
            """
            UPDATE llm_requests
            SET response_json = ?, usage_json = ?, duration_ms = ?, status = ?, error_text = ?
            WHERE id = ?
            """,
            (
                json_dumps(response_payload) if response_payload is not None else None,
                json_dumps(usage) if usage is not None else None,
                duration_ms,
                status,
                error_text,
                request_id,
            ),
        )


def save_agent_state(
    connection: sqlite3.Connection,
    conversation_id: int,
    response: AgentResponse,
    course_id: int | None,
) -> None:
    now = utc_now()
    with connection:
        connection.execute(
            """
            INSERT INTO conversation_state
                (conversation_id, stage, intent, recommended_course_id,
                 missing_fields_json, used_knowledge_ids_json, objection_type, summary, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(conversation_id) DO UPDATE SET
                stage = excluded.stage,
                intent = excluded.intent,
                recommended_course_id = excluded.recommended_course_id,
                missing_fields_json = excluded.missing_fields_json,
                used_knowledge_ids_json = excluded.used_knowledge_ids_json,
                objection_type = excluded.objection_type,
                summary = excluded.summary,
                updated_at = excluded.updated_at
            """,
            (
                conversation_id,
                response.stage,
                response.intent,
                course_id,
                json_dumps(response.missing_fields),
                json_dumps(response.knowledge_refs),
                response.objection_type,
                response.uncertainty_note,
                now,
            ),
        )
        connection.execute(
            "UPDATE conversations SET funnel_stage = ?, updated_at = ? WHERE id = ?",
            (response.stage, now, conversation_id),
        )


def add_events(connection: sqlite3.Connection, conversation_id: int, message_id: int, response: AgentResponse) -> None:
    event_types = set(response.events)
    if response.objection_type:
        event_types.add("objection_detected")
    if response.recommended_course_codes:
        event_types.add("course_recommended")
    if response.action.type == "request_booking":
        event_types.add("booking_requested")
    if response.action.type == "create_lead":
        event_types.add("lead_requested")
    if response.uncertainty_note:
        event_types.add("unknown_fact")
    with connection:
        for event_type in sorted(event_types):
            connection.execute(
                """
                INSERT INTO conversation_events(conversation_id, message_id, event_type, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (conversation_id, message_id, event_type, json_dumps(dump_agent_response(response)), utc_now()),
            )


def add_event(
    connection: sqlite3.Connection,
    conversation_id: int,
    event_type: str,
    payload: dict[str, Any],
    message_id: int | None = None,
) -> None:
    with connection:
        connection.execute(
            """
            INSERT INTO conversation_events(conversation_id, message_id, event_type, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (conversation_id, message_id, event_type, json_dumps(payload), utc_now()),
        )

