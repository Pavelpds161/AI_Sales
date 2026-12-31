from __future__ import annotations

import sqlite3

from ..config import Settings
from ..models import AgentResponse
from ..repositories.clients import save_confirmed_facts
from ..repositories.leads import get_or_create_lead
from .context_builder import build_llm_context
from .dialogue import (
    add_event,
    add_events,
    add_llm_request,
    add_message,
    finish_llm_request,
    get_conversation,
    save_agent_state,
)
from .llm_client import OpenAICompatibleClient


def handle_user_message(
    connection: sqlite3.Connection,
    settings: Settings,
    *,
    conversation_id: int,
    user_text: str,
) -> tuple[AgentResponse | None, str | None, dict[str, object]]:
    user_text = user_text.strip()
    if not user_text:
        return None, "Введите сообщение.", {}
    conversation = get_conversation(connection, conversation_id)
    if conversation is None:
        return None, "Беседа не найдена.", {}
    user_message_id = add_message(connection, conversation_id, "user", user_text)
    try:
        messages, metadata = build_llm_context(
            connection,
            conversation_id=conversation_id,
            app_timezone=settings.app_timezone,
            settings=settings,
        )
        request_id = add_llm_request(
            connection,
            conversation_id=conversation_id,
            prompt_version_id=conversation["prompt_version_id"],
            model=settings.llm_model,
            request_messages=messages,
        )
        result = OpenAICompatibleClient(settings).complete(messages)
        allowed_codes = set(metadata["active_course_codes"])
        result.parsed.recommended_course_codes = [
            code for code in result.parsed.recommended_course_codes if code in allowed_codes
        ]
        allowed_refs = {f"course:{code}" for code in allowed_codes}
        allowed_refs.update(f"doc:{doc_id}" for doc_id in metadata["approved_document_ids"])
        result.parsed.knowledge_refs = [
            ref for ref in result.parsed.knowledge_refs if ref in allowed_refs
        ]
        course_id = None
        if result.parsed.recommended_course_codes:
            course = connection.execute(
                "SELECT id FROM courses WHERE code = ? AND is_active = 1",
                (result.parsed.recommended_course_codes[0],),
            ).fetchone()
            course_id = int(course["id"]) if course else None
        finish_llm_request(
            connection,
            request_id,
            response=result.parsed,
            raw_payload=result.raw_payload,
            usage=result.usage,
            duration_ms=result.duration_ms,
            status="success",
        )
        assistant_message_id = add_message(
            connection, conversation_id, "assistant", result.parsed.reply, llm_request_id=request_id
        )
        save_confirmed_facts(
            connection,
            client_id=conversation["client_id"],
            facts=result.parsed.facts,
            source_message_id=user_message_id,
        )
        lead_id = None
        lead_created = False
        if result.parsed.action.type == "create_lead":
            client = connection.execute(
                "SELECT display_name, email, phone, contact_confirmed FROM clients WHERE id = ?", (conversation["client_id"],)
            ).fetchone()
            has_contact = bool(client and client["contact_confirmed"] and (client["email"] or client["phone"]))
            goal_fact = next((fact.value for fact in result.parsed.facts if fact.key == "goal" and fact.confirmed), None)
            stored_goal = connection.execute(
                "SELECT fact_value FROM client_facts WHERE client_id = ? AND fact_key = 'goal' AND confirmed = 1",
                (conversation["client_id"],),
            ).fetchone()
            goal = goal_fact or (stored_goal["fact_value"] if stored_goal else "")
            if has_contact and course_id is not None and goal:
                lead_id, lead_created = get_or_create_lead(
                    connection,
                    client_id=conversation["client_id"],
                    conversation_id=conversation_id,
                    course_id=course_id,
                    goal=goal,
                    status="interested",
                    contact_confirmed=True,
                )
            else:
                metadata["lead_not_created"] = "Для лида нужны имя, контакт, подтверждённая цель и курс из каталога."
        prior_state = connection.execute(
            "SELECT stage FROM conversation_state WHERE conversation_id = ?", (conversation_id,)
        ).fetchone()
        save_agent_state(connection, conversation_id, result.parsed, course_id)
        add_events(connection, conversation_id, assistant_message_id, result.parsed)
        add_event(
            connection, conversation_id, "agent_turn",
            {
                "stage": result.parsed.stage,
                "intent": result.parsed.intent,
                "facts": [fact.model_dump() for fact in result.parsed.facts],
                "missing_fields": result.parsed.missing_fields,
                "knowledge_refs": result.parsed.knowledge_refs,
                "recommended_course_codes": result.parsed.recommended_course_codes,
                "context": {
                    "history_truncated": metadata["history_truncated"],
                    "document_context_truncated": metadata["document_context_truncated"],
                    "approved_document_ids": metadata["approved_document_ids"],
                },
            },
            message_id=assistant_message_id,
        )
        if metadata["history_truncated"] or metadata["document_context_truncated"]:
            add_event(connection, conversation_id, "context_truncated", {
                "history": metadata["history_truncated"],
                "documents": metadata["document_context_truncated"],
            }, message_id=assistant_message_id)
        if prior_state is not None and prior_state["stage"] != result.parsed.stage:
            add_event(connection, conversation_id, "stage_changed", {
                "from": prior_state["stage"], "to": result.parsed.stage,
            }, message_id=assistant_message_id)
        if lead_created:
            add_event(connection, conversation_id, "lead_created", {"lead_id": lead_id},
                      message_id=assistant_message_id)
        metadata["duration_ms"] = result.duration_ms
        metadata["usage"] = result.usage
        metadata["saved_fact_keys"] = [fact.key for fact in result.parsed.facts if fact.confirmed]
        metadata["lead_id"] = lead_id
        metadata["lead_created"] = lead_created
        return result.parsed, None, metadata
    except Exception as exc:
        error_text = str(exc)
        if "request_id" in locals():
            finish_llm_request(connection, request_id, status="error", error_text=error_text)
        add_event(connection, conversation_id, "llm_error", {"error": error_text})
        return None, error_text, metadata if "metadata" in locals() else {}

