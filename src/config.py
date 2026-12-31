from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _project_path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _env_value(*names: str, default: str = "") -> str:
    for name in names:
        value = os.getenv(name)
        if value is not None and value.strip() != "":
            return value.strip()
    return default


@dataclass(frozen=True)
class Settings:
    project_root: Path
    db_path: Path
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_timeout_seconds: int
    llm_max_retries: int
    llm_temperature: float
    llm_max_tokens: int
    app_timezone: str
    calendar_provider: str
    google_calendar_id: str
    google_oauth_client_file: Path
    google_oauth_token_file: Path
    demo_allow_local_booking: bool

    @property
    def llm_configured(self) -> bool:
        return bool(
            self.llm_api_key
            and self.llm_api_key != "replace_me"
            and self.llm_base_url
            and "example-llm-provider.test" not in self.llm_base_url
            and self.llm_model
            and self.llm_model != "replace_model"
        )


def load_settings() -> Settings:
    return Settings(
        project_root=PROJECT_ROOT,
        db_path=_project_path(os.getenv("APP_DB_PATH", "data/app.db")),
        llm_base_url=_env_value("LLM_BASE_URL", "VSELLM_BASE_URL"),
        llm_api_key=_env_value("LLM_API_KEY", "VSELLM_API_KEY"),
        llm_model=_env_value("LLM_MODEL", "VSELLM_MODEL"),
        llm_timeout_seconds=_env_int("LLM_TIMEOUT_SECONDS", 45),
        llm_max_retries=_env_int("LLM_MAX_RETRIES", 2),
        llm_temperature=_env_float("LLM_TEMPERATURE", 0.4),
        llm_max_tokens=_env_int("LLM_MAX_TOKENS", 1200),
        app_timezone=os.getenv("APP_TIMEZONE", "Europe/Zurich"),
        calendar_provider=os.getenv("CALENDAR_PROVIDER", "local").lower(),
        google_calendar_id=os.getenv("GOOGLE_CALENDAR_ID", "primary"),
        google_oauth_client_file=_project_path(
            os.getenv("GOOGLE_OAUTH_CLIENT_FILE", "secrets/google_credentials.json")
        ),
        google_oauth_token_file=_project_path(
            os.getenv("GOOGLE_OAUTH_TOKEN_FILE", "secrets/google_token.json")
        ),
        demo_allow_local_booking=_env_bool("DEMO_ALLOW_LOCAL_BOOKING", True),
    )

