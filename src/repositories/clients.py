from __future__ import annotations

import sqlite3
from typing import Any

from ..db import json_dumps, utc_now
from ..models import ExtractedFact


def list_clients(connection: sqlite3.Connection, include_deleted: bool = False) -> list[sqlite3.Row]:
    sql = "SELECT * FROM clients"
    if not include_deleted:
        sql += " WHERE deleted_at IS NULL"
    return connection.execute(sql + " ORDER BY updated_at DESC, id DESC").fetchall()


def get_client(connection: sqlite3.Connection, client_id: int) -> sqlite3.Row | None:
    return connection.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()


def create_client(
    connection: sqlite3.Connection,
    *,
    display_name: str,
    email: str | None = None,
    phone: str | None = None,
    contact_confirmed: bool = False,
) -> int:
    display_name = display_name.strip()
    if not display_name:
        raise ValueError("Имя клиента не может быть пустым.")
    now = utc_now()
    with connection:
        cursor = connection.execute(
            """
            INSERT INTO clients(display_name, email, phone, contact_confirmed, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (display_name, email.strip() if email else None, phone.strip() if phone else None,
             int(contact_confirmed and bool(email or phone)), now, now),
        )
    return int(cursor.lastrowid)


def update_client(
    connection: sqlite3.Connection,
    client_id: int,
    *,
    display_name: str,
    email: str | None,
    phone: str | None,
    contact_confirmed: bool = False,
) -> None:
    display_name = display_name.strip()
    if not display_name:
        raise ValueError("Имя клиента не может быть пустым.")
    with connection:
        connection.execute(
            """
            UPDATE clients SET display_name = ?, email = ?, phone = ?, contact_confirmed = ?, updated_at = ?
            WHERE id = ? AND deleted_at IS NULL
            """,
            (display_name, email.strip() if email else None, phone.strip() if phone else None,
             int(contact_confirmed and bool(email or phone)), utc_now(), client_id),
        )


def delete_client(connection: sqlite3.Connection, client_id: int) -> None:
    """Permanently remove the local client and cascaded conversations/logs/facts."""
    with connection:
        external = connection.execute(
            """
            SELECT id FROM bookings
            WHERE client_id = ? AND provider = 'google'
              AND status IN ('google_confirmed', 'pending_external') LIMIT 1
            """,
            (client_id,),
        ).fetchone()
        if external is not None:
            raise ValueError("Сначала отмените или разрешите внешнюю запись Google Calendar.")
        connection.execute("DELETE FROM clients WHERE id = ?", (client_id,))


def list_client_facts(connection: sqlite3.Connection, client_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT * FROM client_facts
        WHERE client_id = ? AND confirmed = 1
        ORDER BY fact_key
        """,
        (client_id,),
    ).fetchall()


def save_confirmed_facts(
    connection: sqlite3.Connection,
    *,
    client_id: int,
    facts: list[ExtractedFact],
    source_message_id: int,
) -> int:
    source = connection.execute(
        """
        SELECT messages.content FROM messages
        JOIN conversations ON conversations.id = messages.conversation_id
        WHERE messages.id = ? AND messages.role = 'user' AND conversations.client_id = ?
        """,
        (source_message_id, client_id),
    ).fetchone()
    if source is None:
        raise ValueError("Источник факта должен быть сообщением этого клиента.")
    source_text = source["content"].casefold()
    explicit_correction = any(word in source_text for word in (
        "исправ", "на самом деле", "передумал", "передумала", "теперь", "уже не", "неверно"
    ))
    saved = 0
    now = utc_now()
    with connection:
        for fact in facts:
            if not fact.confirmed:
                continue
            existing = connection.execute(
                "SELECT fact_value FROM client_facts WHERE client_id = ? AND fact_key = ? AND confirmed = 1",
                (client_id, fact.key),
            ).fetchone()
            if existing is not None and existing["fact_value"] != fact.value and not explicit_correction:
                continue
            connection.execute(
                """
                INSERT INTO client_facts
                    (client_id, fact_key, fact_value, confidence, source_message_id, confirmed, updated_at)
                VALUES (?, ?, ?, 'confirmed', ?, 1, ?)
                ON CONFLICT(client_id, fact_key) DO UPDATE SET
                    fact_value = excluded.fact_value,
                    confidence = 'confirmed',
                    source_message_id = excluded.source_message_id,
                    confirmed = 1,
                    updated_at = excluded.updated_at
                """,
                (client_id, fact.key, fact.value, source_message_id, now),
            )
            saved += 1
        if saved:
            connection.execute("UPDATE clients SET updated_at = ? WHERE id = ?", (now, client_id))
    return saved


def clear_client_facts(connection: sqlite3.Connection, client_id: int) -> None:
    with connection:
        connection.execute("DELETE FROM client_facts WHERE client_id = ?", (client_id,))

