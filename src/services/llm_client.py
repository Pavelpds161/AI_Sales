from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import ValidationError

from ..config import Settings
from ..models import AgentResponse, validate_agent_response


class LLMError(RuntimeError):
    """A safe, user-facing LLM error without secrets or response bodies."""


@dataclass(frozen=True)
class LLMResult:
    parsed: AgentResponse
    raw_payload: dict[str, Any]
    usage: dict[str, Any] | None
    duration_ms: int


def _parse_json_content(content: str) -> object:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LLMError("Модель вернула ответ не в формате JSON.") from exc


def parse_chat_completion_payload(payload: dict[str, Any]) -> tuple[AgentResponse, dict[str, Any] | None]:
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError("Ответ LLM не содержит ожидаемого сообщения.") from exc
    if not isinstance(content, str):
        raise LLMError("Ответ LLM имеет неподдерживаемый формат содержимого.")
    try:
        response = validate_agent_response(_parse_json_content(content))
    except ValidationError as exc:
        raise LLMError("Модель вернула JSON, не соответствующий контракту ответа.") from exc
    usage = payload.get("usage")
    return response, usage if isinstance(usage, dict) else None


class OpenAICompatibleClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def complete(self, messages: list[dict[str, str]]) -> LLMResult:
        if not self.settings.llm_configured:
            raise LLMError("LLM API не настроен. Проверьте URL, модель и API-ключ в .env.")

        url = self.settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        base_payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": messages,
            "temperature": self.settings.llm_temperature,
            "max_tokens": self.settings.llm_max_tokens,
            "response_format": {"type": "json_object"},
        }
        attempts = max(1, self.settings.llm_max_retries + 1)
        last_error: LLMError | None = None
        started = time.perf_counter()
        with httpx.Client(timeout=self.settings.llm_timeout_seconds) as client:
            for attempt in range(attempts):
                try:
                    response = client.post(url, headers=headers, json=base_payload)
                    if response.status_code == 400 and "response_format" in base_payload:
                        fallback_payload = dict(base_payload)
                        fallback_payload.pop("response_format", None)
                        response = client.post(url, headers=headers, json=fallback_payload)
                    if response.status_code >= 400:
                        retryable = response.status_code == 429 or response.status_code >= 500
                        if retryable and attempt + 1 < attempts:
                            time.sleep(min(0.5 * (2**attempt), 2.0))
                            continue
                        raise LLMError(f"LLM API вернул HTTP {response.status_code}.")
                    payload = response.json()
                    try:
                        parsed, usage = parse_chat_completion_payload(payload)
                    except LLMError:
                        if attempt + 1 < attempts:
                            base_payload = dict(base_payload)
                            base_payload.pop("response_format", None)
                            time.sleep(min(0.5 * (2**attempt), 2.0))
                            continue
                        raise
                    duration_ms = int((time.perf_counter() - started) * 1000)
                    return LLMResult(parsed, payload, usage, duration_ms)
                except httpx.TimeoutException as exc:
                    last_error = LLMError("Истекло время ожидания ответа LLM.")
                    if attempt + 1 < attempts:
                        time.sleep(min(0.5 * (2**attempt), 2.0))
                        continue
                    raise last_error from exc
                except httpx.RequestError as exc:
                    last_error = LLMError("Не удалось подключиться к LLM API.")
                    if attempt + 1 < attempts:
                        time.sleep(min(0.5 * (2**attempt), 2.0))
                        continue
                    raise last_error from exc
                except ValueError as exc:
                    if attempt + 1 < attempts:
                        base_payload = dict(base_payload)
                        base_payload.pop("response_format", None)
                        time.sleep(min(0.5 * (2**attempt), 2.0))
                        continue
                    raise LLMError("LLM API вернул некорректный JSON-ответ.") from exc
                except LLMError:
                    raise
        raise last_error or LLMError("Не удалось получить ответ LLM.")

