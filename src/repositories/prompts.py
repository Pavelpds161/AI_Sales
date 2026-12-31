from __future__ import annotations

import sqlite3
from typing import Any

from ..db import sha256_text, utc_now


def list_prompt_versions(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT * FROM prompt_versions ORDER BY version_no DESC"
    ).fetchall()


def get_prompt_version(connection: sqlite3.Connection, version_id: int) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT * FROM prompt_versions WHERE id = ?", (version_id,)
    ).fetchone()


def get_active_prompt(connection: sqlite3.Connection) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT * FROM prompt_versions WHERE is_active = 1 LIMIT 1"
    ).fetchone()


def get_prompt_by_version_no(connection: sqlite3.Connection, version_no: int) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT * FROM prompt_versions WHERE version_no = ?", (version_no,)
    ).fetchone()


def next_version_no(connection: sqlite3.Connection) -> int:
    row = connection.execute("SELECT COALESCE(MAX(version_no), 0) + 1 FROM prompt_versions").fetchone()
    return int(row[0])


def create_prompt_version(
    connection: sqlite3.Connection,
    *,
    title: str,
    content: str,
    notes: str = "",
    activate: bool = False,
) -> int:
    content = content.strip()
    if not content:
        raise ValueError("Текст промпта не может быть пустым.")
    title = title.strip() or "Без названия"
    with connection:
        if activate:
            connection.execute("UPDATE prompt_versions SET is_active = 0 WHERE is_active = 1")
        cursor = connection.execute(
            """
            INSERT INTO prompt_versions
                (version_no, title, content, notes, sha256, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                next_version_no(connection),
                title,
                content,
                notes.strip() or None,
                sha256_text(content),
                int(activate),
                utc_now(),
            ),
        )
    return int(cursor.lastrowid)


def activate_prompt_version(connection: sqlite3.Connection, version_id: int) -> None:
    with connection:
        exists = connection.execute(
            "SELECT 1 FROM prompt_versions WHERE id = ?", (version_id,)
        ).fetchone()
        if exists is None:
            raise ValueError("Версия промпта не найдена.")
        connection.execute("UPDATE prompt_versions SET is_active = 0 WHERE is_active = 1")
        connection.execute(
            "UPDATE prompt_versions SET is_active = 1 WHERE id = ?", (version_id,)
        )


def previous_prompt_version(connection: sqlite3.Connection) -> sqlite3.Row | None:
    active = get_active_prompt(connection)
    if active is None:
        return None
    return connection.execute(
        """
        SELECT * FROM prompt_versions
        WHERE version_no < ?
        ORDER BY version_no DESC LIMIT 1
        """,
        (active["version_no"],),
    ).fetchone()

