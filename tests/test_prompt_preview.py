from __future__ import annotations

from pathlib import Path

from src.db import initialize_database
from src.repositories.knowledge import create_document
from src.seed import seed_database
from src.services.prompt_preview import build_prompt_preview


def test_preview_contains_active_courses_and_only_approved_documents(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    seed_database(connection, Path(__file__).resolve().parents[1])
    create_document(
        connection,
        filename="approved.txt",
        media_type="text/plain",
        digest="approved",
        extracted_text="Подтвержденный факт",
        extraction_status="extracted",
    )
    connection.execute("UPDATE knowledge_documents SET is_approved = 1 WHERE sha256 = 'approved'")
    create_document(
        connection,
        filename="unapproved.txt",
        media_type="text/plain",
        digest="unapproved",
        extracted_text="Неподтвержденный факт",
        extraction_status="extracted",
    )
    preview = build_prompt_preview(
        connection,
        prompt_content="Системные правила",
        app_timezone="Europe/Zurich",
    )
    assert len(preview) == 4
    knowledge = preview[1]["content"]
    assert "Подтвержденный факт" in knowledge
    assert "Неподтвержденный факт" not in knowledge
    assert '"code": "START"' in knowledge
    assert preview[2]["role"] == "system"
    assert preview[3]["content"].startswith("Здравствуйте!")

