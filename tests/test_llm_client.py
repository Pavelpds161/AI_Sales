from __future__ import annotations

import httpx
from dataclasses import replace
import json

from src.config import Settings
from src.services.llm_client import OpenAICompatibleClient


def settings() -> Settings:
    from pathlib import Path

    root = Path.cwd()
    return Settings(
        project_root=root,
        db_path=root / "data" / "test.db",
        llm_base_url="https://llm.example/v1",
        llm_api_key="secret-test-key",
        llm_model="test-model",
        llm_timeout_seconds=2,
        llm_max_retries=0,
        llm_temperature=0.4,
        llm_max_tokens=100,
        app_timezone="Europe/Zurich",
        calendar_provider="local",
        google_calendar_id="primary",
        google_oauth_client_file=root / "client.json",
        google_oauth_token_file=root / "token.json",
        demo_allow_local_booking=True,
    )


def test_client_posts_compatible_json_and_parses_response(monkeypatch) -> None:
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("authorization")
        captured["payload"] = request.read()
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": (
                                '{"reply":"Добрый день!","stage":"greeting",'
                                '"intent":"greet","facts":[],"missing_fields":[],"recommended_course_codes":[],'
                                '"knowledge_refs":[],"objection_type":null,"events":[],"action":'
                                '{"type":"none","arguments":{}},"uncertainty_note":null}'
                            )
                        }
                    }
                ],
                "usage": {"total_tokens": 12},
            },
        )

    transport = httpx.MockTransport(handler)
    original_client = httpx.Client

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return original_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", patched_client)
    result = OpenAICompatibleClient(settings()).complete([{"role": "user", "content": "Привет"}])
    assert captured["url"] == "https://llm.example/v1/chat/completions"
    assert captured["authorization"] == "Bearer secret-test-key"
    assert result.parsed.reply == "Добрый день!"
    assert result.usage == {"total_tokens": 12}


def test_invalid_model_json_gets_one_bounded_retry(monkeypatch) -> None:
    payloads = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        content = "not json" if len(payloads) == 1 else json.dumps({
            "reply": "Ответ", "stage": "greeting", "intent": "greet",
        })
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    transport = httpx.MockTransport(handler)
    original_client = httpx.Client

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return original_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", patched_client)
    monkeypatch.setattr("src.services.llm_client.time.sleep", lambda _: None)
    result = OpenAICompatibleClient(replace(settings(), llm_max_retries=1)).complete(
        [{"role": "user", "content": "Привет"}]
    )
    assert result.parsed.reply == "Ответ"
    assert len(payloads) == 2
    assert "response_format" in payloads[0]
    assert "response_format" not in payloads[1]
