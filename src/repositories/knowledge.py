from __future__ import annotations

import hashlib
import sqlite3
from typing import Any

from ..db import utc_now


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def find_by_hash(connection: sqlite3.Connection, digest: str) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT * FROM knowledge_documents WHERE sha256 = ? ORDER BY id DESC LIMIT 1",
        (digest,),
    ).fetchone()


def create_document(
    connection: sqlite3.Connection,
    *,
    filename: str,
    media_type: str,
    digest: str,
    extracted_text: str,
    extraction_status: str,
    error_text: str | None = None,
) -> int:
    with connection:
        cursor = connection.execute(
            """
            INSERT INTO knowledge_documents
                (filename, media_type, sha256, extracted_text, is_approved, is_active,
                 extraction_status, error_text, uploaded_at)
            VALUES (?, ?, ?, ?, 0, 1, ?, ?, ?)
            """,
            (filename, media_type, digest, extracted_text, extraction_status, error_text, utc_now()),
        )
    return int(cursor.lastrowid)


def list_documents(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT * FROM knowledge_documents ORDER BY uploaded_at DESC, id DESC"
    ).fetchall()


def set_document_state(
    connection: sqlite3.Connection,
    document_id: int,
    *,
    is_approved: bool | None = None,
    is_active: bool | None = None,
) -> None:
    assignments: list[str] = []
    values: list[Any] = []
    if is_approved is not None:
        assignments.append("is_approved = ?")
        values.append(int(is_approved))
    if is_active is not None:
        assignments.append("is_active = ?")
        values.append(int(is_active))
    if not assignments:
        return
    values.append(document_id)
    with connection:
        connection.execute(
            f"UPDATE knowledge_documents SET {', '.join(assignments)} WHERE id = ?", values
        )

