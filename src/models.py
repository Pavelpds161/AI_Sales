from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


FactKey = Literal[
    "goal",
    "spanish_level",
    "preferred_format",
    "schedule_preferences",
    "budget",
    "deadline",
    "learning_obstacles",
    "preferred_course",
]
Stage = Literal["greeting", "discovery", "presentation", "objection", "closing", "booked", "other"]
ObjectionType = Literal["price", "time", "confidence", "comparison", "other"]
EventType = Literal[
    "objection_detected",
    "course_recommended",
    "lead_requested",
    "booking_requested",
    "unknown_fact",
]
ActionType = Literal["none", "propose_slots", "create_lead", "request_booking"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExtractedFact(StrictModel):
    key: FactKey
    value: str = Field(min_length=1, max_length=1000)
    confirmed: bool = False


class AgentAction(StrictModel):
    type: ActionType = "none"
    arguments: dict[str, Any] = Field(default_factory=dict)


class AgentResponse(StrictModel):
    reply: str = Field(min_length=1, max_length=10_000)
    stage: Stage
    intent: str = Field(min_length=1, max_length=200)
    facts: list[ExtractedFact] = Field(default_factory=list)
    # Unlike extracted facts, missing fields may describe a short-term
    # qualification detail that is not persisted as client memory (for
    # example, ``work_focus``). The prompt deliberately allows such keys.
    missing_fields: list[str] = Field(default_factory=list)
    recommended_course_codes: list[str] = Field(default_factory=list)
    knowledge_refs: list[str] = Field(default_factory=list)
    objection_type: ObjectionType | None = None
    events: list[EventType] = Field(default_factory=list)
    action: AgentAction = Field(default_factory=AgentAction)
    uncertainty_note: str | None = None


class CalendarSettings(StrictModel):
    workdays: list[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]] = Field(min_length=1)
    work_start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    work_end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    slot_duration_minutes: int = Field(ge=5, le=120)
    buffer_minutes: int = Field(ge=0, le=60)
    booking_horizon_days: int = Field(ge=1, le=90)

    @model_validator(mode="after")
    def valid_hours(self):
        if self.work_end <= self.work_start:
            raise ValueError("Конец рабочего дня должен быть позже начала.")
        return self


def validate_agent_response(payload: object) -> AgentResponse:
    if hasattr(AgentResponse, "model_validate"):
        return AgentResponse.model_validate(payload)
    return AgentResponse.parse_obj(payload)


def dump_agent_response(response: AgentResponse) -> dict:
    if hasattr(response, "model_dump"):
        return response.model_dump(mode="json")
    return response.dict()

