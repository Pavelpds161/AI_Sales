from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import Settings
from .local_calendar import CalendarError


SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.freebusy",
]


class GoogleCalendarInsertError(CalendarError):
    def __init__(self, message: str, *, outcome_uncertain: bool) -> None:
        super().__init__(message)
        self.outcome_uncertain = outcome_uncertain


class GoogleCalendarService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _service(self):
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise CalendarError("Google Calendar-зависимости не установлены. Выполните setup.bat.") from exc
        token_path = self.settings.google_oauth_token_file
        credentials_path = self.settings.google_oauth_client_file
        credentials = None
        if token_path.exists():
            credentials = Credentials.from_authorized_user_file(str(token_path), SCOPES)
        if credentials and credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
            token_path.write_text(credentials.to_json(), encoding="utf-8")
        if not credentials or not credentials.valid:
            if not credentials_path.exists():
                raise CalendarError(
                    f"OAuth-файл Google не найден: {credentials_path}. Режим google не может переключиться в local."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), SCOPES)
            credentials = flow.run_local_server(port=0)
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(credentials.to_json(), encoding="utf-8")
        return build("calendar", "v3", credentials=credentials, cache_discovery=False)

    def freebusy(self, *, start_utc: str, end_utc: str) -> list[dict[str, str]]:
        service = self._service()
        try:
            response = service.freebusy().query(
                body={
                    "timeMin": start_utc,
                    "timeMax": end_utc,
                    "items": [{"id": self.settings.google_calendar_id}],
                }
            ).execute()
            calendar = response.get("calendars", {}).get(self.settings.google_calendar_id)
            if not isinstance(calendar, dict) or calendar.get("errors"):
                raise CalendarError("Google FreeBusy не подтвердил доступность выбранного календаря.")
            return calendar.get("busy", [])
        except CalendarError:
            raise
        except Exception as exc:
            raise CalendarError(f"Ошибка Google FreeBusy: {exc.__class__.__name__}.") from exc

    def create_event(
        self,
        *,
        start_utc: str,
        end_utc: str,
        timezone_name: str,
        summary: str,
        description: str,
        attendee_email: str | None = None,
        event_id: str | None = None,
    ) -> dict[str, Any]:
        service = self._service()
        body: dict[str, Any] = {
            "summary": summary,
            "description": description,
            "start": {"dateTime": start_utc, "timeZone": timezone_name},
            "end": {"dateTime": end_utc, "timeZone": timezone_name},
        }
        if event_id:
            body["id"] = event_id
            body["extendedProperties"] = {"private": {"hola_claro_booking_id": event_id}}
        if attendee_email:
            body["attendees"] = [{"email": attendee_email}]
        try:
            return service.events().insert(
                calendarId=self.settings.google_calendar_id,
                body=body,
                sendUpdates="all" if attendee_email else "none",
            ).execute()
        except Exception as exc:
            status = getattr(getattr(exc, "resp", None), "status", None)
            outcome_uncertain = not isinstance(status, int) or status in {408, 409, 429} or status >= 500
            raise GoogleCalendarInsertError(
                f"Ошибка создания события Google: {exc.__class__.__name__}.",
                outcome_uncertain=outcome_uncertain,
            ) from exc

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        service = self._service()
        try:
            return service.events().get(calendarId=self.settings.google_calendar_id, eventId=event_id).execute()
        except Exception as exc:
            if getattr(getattr(exc, "resp", None), "status", None) == 404:
                return None
            raise CalendarError(f"Ошибка проверки события Google: {exc.__class__.__name__}.") from exc

    def delete_event(self, event_id: str) -> None:
        service = self._service()
        try:
            service.events().delete(
                calendarId=self.settings.google_calendar_id,
                eventId=event_id,
                sendUpdates="all",
            ).execute()
        except Exception as exc:
            raise CalendarError(f"Ошибка отмены события Google: {exc.__class__.__name__}.") from exc

