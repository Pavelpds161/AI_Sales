from __future__ import annotations

import sqlite3
from typing import Any

from ..db import utc_now


COURSE_FIELDS = (
    "code",
    "title",
    "short_description",
    "description",
    "target_audience",
    "level",
    "format",
    "duration_weeks",
    "lessons_per_week",
    "group_size",
    "price_amount",
    "price_currency",
    "price_basis",
    "outcomes",
    "requirements",
    "limitations",
)


def list_courses(connection: sqlite3.Connection, include_inactive: bool = True) -> list[sqlite3.Row]:
    sql = "SELECT * FROM courses"
    params: tuple[Any, ...] = ()
    if not include_inactive:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY code"
    return connection.execute(sql, params).fetchall()


def get_course(connection: sqlite3.Connection, course_id: int) -> sqlite3.Row | None:
    return connection.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()


def _normalise_course(data: dict[str, Any]) -> dict[str, Any]:
    result = {field: data.get(field) for field in COURSE_FIELDS}
    result["code"] = str(result["code"] or "").strip().upper()
    result["title"] = str(result["title"] or "").strip()
    result["price_currency"] = str(result["price_currency"] or "").strip().upper() or None
    for field in ("short_description", "description", "target_audience", "level", "format", "group_size", "price_basis", "outcomes", "requirements", "limitations"):
        result[field] = str(result[field] or "").strip() or None
    for field in ("duration_weeks", "lessons_per_week"):
        value = result[field]
        result[field] = None if value in (None, "") else int(value)
    value = result["price_amount"]
    result["price_amount"] = None if value in (None, "") else float(value)
    return result


def validate_course(data: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    errors: list[str] = []
    try:
        result = _normalise_course(data)
    except (TypeError, ValueError):
        return None, ["Числовые поля курса должны содержать корректные значения."]
    if not result["code"]:
        errors.append("Укажите код курса.")
    if not result["title"]:
        errors.append("Укажите название курса.")
    for field, label in (("duration_weeks", "Длительность"), ("lessons_per_week", "Занятия в неделю")):
        value = result[field]
        if value is not None and value < 0:
            errors.append(f"{label}: значение не может быть отрицательным.")
    if result["price_amount"] is not None and result["price_amount"] < 0:
        errors.append("Цена не может быть отрицательной.")
    return (result if not errors else None), errors


def create_course(connection: sqlite3.Connection, data: dict[str, Any]) -> int:
    fields = _normalise_course(data)
    columns = ", ".join((*COURSE_FIELDS, "is_active", "is_demo", "source_label", "updated_at"))
    placeholders = ", ".join("?" for _ in range(len(COURSE_FIELDS) + 4))
    values = [fields[field] for field in COURSE_FIELDS]
    values.extend((1, 0, "Администратор", utc_now()))
    with connection:
        cursor = connection.execute(
            f"INSERT INTO courses ({columns}) VALUES ({placeholders})", values
        )
    return int(cursor.lastrowid)


def update_course(connection: sqlite3.Connection, course_id: int, data: dict[str, Any]) -> None:
    fields = _normalise_course(data)
    assignments = ", ".join(f"{field} = ?" for field in COURSE_FIELDS)
    values = [fields[field] for field in COURSE_FIELDS]
    values.extend((utc_now(), course_id))
    with connection:
        connection.execute(
            f"UPDATE courses SET {assignments}, updated_at = ? WHERE id = ?", values
        )


def set_course_active(connection: sqlite3.Connection, course_id: int, is_active: bool) -> None:
    with connection:
        connection.execute(
            "UPDATE courses SET is_active = ?, updated_at = ? WHERE id = ?",
            (int(is_active), utc_now(), course_id),
        )

