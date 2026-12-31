from __future__ import annotations

from pathlib import Path

from src.db import initialize_database
from src.repositories.knowledge import create_document
from src.repositories.prompts import get_active_prompt
from src.seed import seed_database
from src.services.context_builder import build_llm_context
from src.services.dialogue import add_message, create_new_demo_conversation


def test_context_uses_pinned_prompt_and_approved_knowledge_only(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    seed_database(connection, Path(__file__).resolve().parents[1])
    prompt = get_active_prompt(connection)
    conversation_id = create_new_demo_conversation(connection, prompt["id"])
    create_document(
        connection,
        filename="approved.txt",
        media_type="text/plain",
        digest="a",
        extracted_text="Одобренный факт",
        extraction_status="extracted",
    )
    connection.execute("UPDATE knowledge_documents SET is_approved = 1 WHERE sha256 = 'a'")
    create_document(
        connection,
        filename="unapproved.txt",
        media_type="text/plain",
        digest="b",
        extracted_text="Неодобренный факт",
        extraction_status="extracted",
    )
    add_message(connection, conversation_id, "user", "Хочу учить язык вечером")
    messages, metadata = build_llm_context(
        connection,
        conversation_id=conversation_id,
        app_timezone="Europe/Zurich",
    )
    assert messages[0]["content"] == prompt["content"]
    knowledge = messages[1]["content"]
    assert "Одобренный факт" in knowledge
    assert "Неодобренный факт" not in knowledge
    assert messages[-1]["content"] == "Хочу учить язык вечером"
    assert metadata["prompt_version_no"] == 1


def test_context_bounds_approved_documents_and_history(tmp_path: Path) -> None:
    connection = initialize_database(tmp_path / "app.db")
    seed_database(connection, Path(__file__).resolve().parents[1])
    prompt = get_active_prompt(connection)
    conversation_id = create_new_demo_conversation(connection, prompt["id"])
    create_document(
        connection, filename="large.txt", media_type="text/plain", digest="large",
        extracted_text="X" * 50000, extraction_status="extracted",
    )
    connection.execute("UPDATE knowledge_documents SET is_approved = 1 WHERE sha256 = 'large'")
    for index in range(21):
        add_message(connection, conversation_id, "user", f"message-{index} " + "Y" * 2000)
    messages, metadata = build_llm_context(
        connection, conversation_id=conversation_id, app_timezone="Europe/Zurich",
    )
    assert metadata["history_truncated"]
    assert metadata["document_context_truncated"]
    assert metadata["approved_document_ids"]
    assert messages[-1]["content"].startswith("message-20")
    assert sum(len(message["content"]) for message in messages[3:]) <= 24000
    assert messages[1]["content"].count("X") <= 12000

