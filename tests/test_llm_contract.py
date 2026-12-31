from __future__ import annotations

import pytest

from src.models import AgentResponse
from src.services.llm_client import LLMError, parse_chat_completion_payload


def valid_payload() -> dict:
    return {
        "choices": [
            {
                "message": {
                    "content": (
                        '{"reply":"Помогу выбрать программу.","stage":"discovery",'
                        '"intent":"learn_for_travel","facts":[],"missing_fields":[],'
                        '"recommended_course_codes":["TRAVEL"],"knowledge_refs":["course:TRAVEL"],'
                        '"objection_type":null,"events":[],"action":{"type":"none","arguments":{}},'
                        '"uncertainty_note":null}'
                    )
                }
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 30},
    }


def test_chat_completion_is_validated_into_contract() -> None:
    result, usage = parse_chat_completion_payload(valid_payload())
    assert isinstance(result, AgentResponse)
    assert result.stage == "discovery"
    assert result.recommended_course_codes == ["TRAVEL"]
    assert usage == {"prompt_tokens": 100, "completion_tokens": 30}


def test_markdown_json_is_accepted() -> None:
    payload = valid_payload()
    payload["choices"][0]["message"]["content"] = "```json\n" + payload["choices"][0]["message"]["content"] + "\n```"
    result, _ = parse_chat_completion_payload(payload)
    assert result.reply == "Помогу выбрать программу."


def test_missing_fields_can_contain_qualification_keys() -> None:
    payload = valid_payload()
    payload["choices"][0]["message"]["content"] = payload["choices"][0]["message"]["content"].replace(
        '"missing_fields":[]', '"missing_fields":["work_focus"]'
    )
    result, _ = parse_chat_completion_payload(payload)
    assert result.missing_fields == ["work_focus"]


def test_invalid_contract_is_rejected() -> None:
    payload = valid_payload()
    payload["choices"][0]["message"]["content"] = '{"reply":"Ответ","stage":"invalid"}'
    with pytest.raises(LLMError, match="контракту"):
        parse_chat_completion_payload(payload)

