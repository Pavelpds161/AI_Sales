from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


SCHEMA_VERSION = 2


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def get_connection(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Streamlit caches the bootstrap resource and may execute reruns in a
    # different script thread. The connection is still serialized by SQLite's
    # WAL/busy timeout settings and short repository transactions.
    connection = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


def _migration_1(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS prompt_versions (
            id INTEGER PRIMARY KEY,
            version_no INTEGER UNIQUE NOT NULL,
            title TEXT,
            content TEXT NOT NULL,
            notes TEXT,
            sha256 TEXT,
            is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
            created_at TEXT NOT NULL
        );

        CREATE UNIQUE INDEX IF NOT EXISTS ux_prompt_versions_one_active
            ON prompt_versions (is_active) WHERE is_active = 1;

        CREATE TABLE IF NOT EXISTS courses (
            id INTEGER PRIMARY KEY,
            code TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            short_description TEXT,
            description TEXT,
            target_audience TEXT,
            level TEXT,
            format TEXT,
            duration_weeks INTEGER,
            lessons_per_week INTEGER,
            group_size TEXT,
            price_amount NUMERIC,
            price_currency TEXT,
            price_basis TEXT,
            outcomes TEXT,
            requirements TEXT,
            limitations TEXT,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            is_demo INTEGER NOT NULL DEFAULT 1 CHECK (is_demo IN (0, 1)),
            source_label TEXT,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS knowledge_documents (
            id INTEGER PRIMARY KEY,
            filename TEXT,
            media_type TEXT,
            sha256 TEXT,
            extracted_text TEXT,
            is_approved INTEGER NOT NULL DEFAULT 0 CHECK (is_approved IN (0, 1)),
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            extraction_status TEXT,
            error_text TEXT,
            uploaded_at TEXT
        );

        CREATE TABLE IF NOT EXISTS clients (
            id INTEGER PRIMARY KEY,
            display_name TEXT,
            email TEXT,
            phone TEXT,
            created_at TEXT,
            updated_at TEXT,
            deleted_at TEXT
        );

        CREATE TABLE IF NOT EXISTS client_facts (
            id INTEGER PRIMARY KEY,
            client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
            fact_key TEXT NOT NULL,
            fact_value TEXT NOT NULL,
            confidence TEXT,
            source_message_id INTEGER,
            confirmed INTEGER NOT NULL DEFAULT 0 CHECK (confirmed IN (0, 1)),
            updated_at TEXT,
            UNIQUE(client_id, fact_key)
        );

        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY,
            client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
            prompt_version_id INTEGER NOT NULL REFERENCES prompt_versions(id),
            title TEXT,
            funnel_stage TEXT,
            status TEXT,
            created_at TEXT,
            updated_at TEXT,
            closed_at TEXT
        );

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
            content TEXT NOT NULL,
            created_at TEXT,
            llm_request_id INTEGER
        );

        CREATE TABLE IF NOT EXISTS llm_requests (
            id INTEGER PRIMARY KEY,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            prompt_version_id INTEGER NOT NULL REFERENCES prompt_versions(id),
            model TEXT,
            request_messages_json TEXT,
            response_json TEXT,
            usage_json TEXT,
            duration_ms INTEGER,
            status TEXT,
            error_text TEXT,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS conversation_state (
            conversation_id INTEGER PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
            stage TEXT,
            intent TEXT,
            recommended_course_id INTEGER REFERENCES courses(id),
            missing_fields_json TEXT,
            used_knowledge_ids_json TEXT,
            objection_type TEXT,
            summary TEXT,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS conversation_events (
            id INTEGER PRIMARY KEY,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL,
            event_type TEXT NOT NULL,
            payload_json TEXT,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS leads (
            id INTEGER PRIMARY KEY,
            client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            course_id INTEGER REFERENCES courses(id),
            goal TEXT,
            status TEXT,
            contact_confirmed INTEGER NOT NULL DEFAULT 0 CHECK (contact_confirmed IN (0, 1)),
            created_at TEXT,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS calendar_slots (
            id INTEGER PRIMARY KEY,
            start_utc TEXT NOT NULL,
            end_utc TEXT NOT NULL,
            capacity INTEGER NOT NULL DEFAULT 1,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            source TEXT NOT NULL DEFAULT 'local',
            created_at TEXT,
            UNIQUE(start_utc, end_utc, source)
        );

        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY,
            lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
            client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            slot_id INTEGER REFERENCES calendar_slots(id),
            start_utc TEXT NOT NULL,
            end_utc TEXT NOT NULL,
            timezone TEXT NOT NULL,
            provider TEXT,
            provider_event_id TEXT,
            status TEXT,
            idempotency_key TEXT UNIQUE NOT NULL,
            error_text TEXT,
            created_at TEXT,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value_json TEXT,
            updated_at TEXT
        );

        CREATE INDEX IF NOT EXISTS ix_messages_conversation_created
            ON messages(conversation_id, created_at);
        CREATE INDEX IF NOT EXISTS ix_conversations_client_updated
            ON conversations(client_id, updated_at);
        CREATE INDEX IF NOT EXISTS ix_client_facts_client
            ON client_facts(client_id);
        CREATE INDEX IF NOT EXISTS ix_bookings_start_status
            ON bookings(start_utc, status);
        CREATE INDEX IF NOT EXISTS ix_events_conversation_created
            ON conversation_events(conversation_id, created_at);
        CREATE INDEX IF NOT EXISTS ix_documents_active_approved
            ON knowledge_documents(is_active, is_approved);
        """
    )


def initialize_database(db_path: Path) -> sqlite3.Connection:
    connection = get_connection(db_path)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    applied = {row[0] for row in connection.execute("SELECT version FROM schema_migrations")}
    if 1 not in applied:
        with connection:
            _migration_1(connection)
            connection.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (1, utc_now()),
            )
    if 2 not in applied:
        with connection:
            connection.execute(
                "ALTER TABLE clients ADD COLUMN contact_confirmed INTEGER NOT NULL DEFAULT 0 CHECK (contact_confirmed IN (0, 1))"
            )
            connection.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (2, ?)", (utc_now(),)
            )
    return connection


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def rows_as_dicts(rows: Iterator[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]

