from __future__ import annotations

import sqlite3
from pathlib import Path

from src.db import initialize_database
from src.repositories.courses import (
    create_course,
    get_course,
    set_course_active,
    update_course,
    validate_course,
)
from src.repositories.knowledge import create_document, list_documents, set_document_state
from src.repositories.prompts import (
    activate_prompt_version,
    create_prompt_version,
    get_active_prompt,
    list_prompt_versions,
)
from src.seed import seed_database


def test_database_schema_and_seed_are_idempotent(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    project_root = Path(__file__).resolve().parents[1]

    first = seed_database(connection, project_root)
    second = seed_database(connection, project_root)

    assert first == {"courses_inserted": 5, "prompt_seeded": 1}
    assert second == {"courses_inserted": 0, "prompt_seeded": 0}
    assert connection.execute("SELECT COUNT(*) FROM courses").fetchone()[0] == 5
    assert connection.execute("SELECT COUNT(*) FROM prompt_versions").fetchone()[0] == 1
    assert connection.execute(
        "SELECT COUNT(*) FROM prompt_versions WHERE is_active = 1"
    ).fetchone()[0] == 1
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 2
    connection.close()
    reopened = initialize_database(tmp_path / "app.db")
    assert reopened.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 2


def test_foreign_keys_are_enforced(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    try:
        connection.execute(
            "INSERT INTO conversations(client_id, prompt_version_id) VALUES (?, ?)",
            (999, 999),
        )
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("foreign key constraints are not enforced")


def test_course_crud_and_active_state(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    data = {
        "code": "custom",
        "title": "Курс для теста",
        "short_description": "Коротко",
        "description": "Подробно",
        "target_audience": "Все",
        "level": "A1",
        "format": "онлайн",
        "duration_weeks": 4,
        "lessons_per_week": 2,
        "group_size": "до 4",
        "price_amount": 1000,
        "price_currency": "rub",
        "price_basis": "за курс",
        "outcomes": "Результат",
        "requirements": "Нет",
        "limitations": "Нет",
    }
    valid, errors = validate_course(data)
    assert not errors
    course_id = create_course(connection, valid)
    assert get_course(connection, course_id)["code"] == "CUSTOM"
    valid["title"] = "Обновлённый курс"
    update_course(connection, course_id, valid)
    assert get_course(connection, course_id)["title"] == "Обновлённый курс"
    set_course_active(connection, course_id, False)
    assert get_course(connection, course_id)["is_active"] == 0


def test_knowledge_document_requires_explicit_approval(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    document_id = create_document(
        connection,
        filename="facts.txt",
        media_type="text/plain",
        digest="abc",
        extracted_text="Тест",
        extraction_status="extracted",
    )
    assert list_documents(connection)[0]["is_approved"] == 0
    set_document_state(connection, document_id, is_approved=True, is_active=False)
    document = list_documents(connection)[0]
    assert document["is_approved"] == 1
    assert document["is_active"] == 0


def test_prompt_versions_are_immutable_and_activation_is_unique(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    seed_database(connection, Path(__file__).resolve().parents[1])
    first = get_active_prompt(connection)
    version_id = create_prompt_version(
        connection,
        title="Тестовая версия",
        content=first["content"] + "\nДополнение для теста.",
        notes="Проверка",
    )
    assert len(list_prompt_versions(connection)) == 2
    assert get_active_prompt(connection)["id"] == first["id"]
    activate_prompt_version(connection, version_id)
    assert get_active_prompt(connection)["id"] == version_id
    assert connection.execute(
        "SELECT COUNT(*) FROM prompt_versions WHERE is_active = 1"
    ).fetchone()[0] == 1
    assert connection.execute(
        "SELECT content FROM prompt_versions WHERE id = ?", (first["id"],)
    ).fetchone()[0] == first["content"]


