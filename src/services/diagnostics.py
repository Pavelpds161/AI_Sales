from __future__ import annotations

import json

import sqlite3
from typing import Any

from ..utils.redaction import redact, redact_json_text


def _context_chars(value: str | None) -> int:
    try:
        messages = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        return 0
    if not isinstance(messages, list):
        return 0
    return sum(len(item.get("content", "")) for item in messages
               if isinstance(item, dict) and isinstance(item.get("content", ""), str))


def list_diagnostic_events(connection: sqlite3.Connection, limit: int = 200) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT events.id, events.conversation_id, events.message_id, events.event_type,
               events.payload_json, events.created_at, clients.display_name
        FROM conversation_events AS events
        JOIN conversations ON conversations.id = events.conversation_id
        JOIN clients ON clients.id = conversations.client_id
        ORDER BY events.id DESC LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "conversation_id": row["conversation_id"],
            "message_id": row["message_id"],
            "event_type": row["event_type"],
            "payload": redact_json_text(row["payload_json"]),
            "created_at": row["created_at"],
            "client": redact(row["display_name"]),
        }
        for row in rows
    ]


def list_diagnostic_requests(
    connection: sqlite3.Connection,
    *,
    conversation_id: int | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    if conversation_id is None:
        rows = connection.execute(
            """
            SELECT r.id, r.conversation_id, r.prompt_version_id, p.version_no,
                   r.model, r.request_messages_json, r.response_json, r.usage_json,
                   r.duration_ms, r.status, r.error_text, r.created_at
            FROM llm_requests AS r JOIN prompt_versions AS p ON p.id = r.prompt_version_id
            ORDER BY r.id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
    else:
        rows = connection.execute(
            """
            SELECT r.id, r.conversation_id, r.prompt_version_id, p.version_no,
                   r.model, r.request_messages_json, r.response_json, r.usage_json,
                   r.duration_ms, r.status, r.error_text, r.created_at
            FROM llm_requests AS r JOIN prompt_versions AS p ON p.id = r.prompt_version_id
            WHERE r.conversation_id = ? ORDER BY r.id DESC LIMIT ?
            """,
            (conversation_id, limit),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "conversation_id": row["conversation_id"],
            "prompt_version_id": row["prompt_version_id"],
            "prompt_version_no": row["version_no"],
            "model": row["model"],
            "context_chars": _context_chars(row["request_messages_json"]),
            "request_messages": redact_json_text(row["request_messages_json"]),
            "response": redact_json_text(row["response_json"]),
            "usage": redact_json_text(row["usage_json"]),
            "duration_ms": row["duration_ms"],
            "status": row["status"],
            "error": redact(row["error_text"]),
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def list_diagnostic_turns(connection: sqlite3.Connection, limit: int = 200) -> list[dict[str, Any]]:
    rows = connection.execute(
        """SELECT e.id, e.conversation_id, e.message_id, e.payload_json, e.created_at,
                  c.display_name FROM conversation_events AS e
           JOIN conversations AS v ON v.id = e.conversation_id
           JOIN clients AS c ON c.id = v.client_id
           WHERE e.event_type = 'agent_turn' ORDER BY e.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()
    result = []
    for row in rows:
        payload = json.loads(row["payload_json"] or "{}")
        result.append({
            "id": row["id"], "conversation_id": row["conversation_id"],
            "message_id": row["message_id"], "client": redact(row["display_name"]),
            "stage": payload.get("stage"), "intent": payload.get("intent"),
            "facts": redact(payload.get("facts", [])),
            "missing_fields": payload.get("missing_fields", []),
            "knowledge_refs": payload.get("knowledge_refs", []),
            "recommended_course_codes": payload.get("recommended_course_codes", []),
            "context": payload.get("context", {}), "created_at": row["created_at"],
        })
    return result


def diagnostics_summary(connection: sqlite3.Connection) -> dict[str, int]:
    def count(sql: str) -> int:
        return int(connection.execute(sql).fetchone()[0])

    return {
        "llm_requests": count("SELECT COUNT(*) FROM llm_requests"),
        "llm_errors": count("SELECT COUNT(*) FROM llm_requests WHERE status = 'error'"),
        "events": count("SELECT COUNT(*) FROM conversation_events"),
        "unknown_facts": count(
            "SELECT COUNT(*) FROM conversation_events WHERE event_type = 'unknown_fact'"
        ),
        "bookings": count("SELECT COUNT(*) FROM bookings"),
    }

