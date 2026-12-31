from __future__ import annotations

import json
from pathlib import Path

from .db import sha256_text, utc_now


def seed_database(connection, project_root: Path) -> dict[str, int]:
    seed_dir = project_root / "seed"
    prompt_path = seed_dir / "system_prompt.txt"
    courses_path = seed_dir / "courses.json"
    prompt = prompt_path.read_text(encoding="utf-8")
    courses = json.loads(courses_path.read_text(encoding="utf-8"))

    with connection:
        prompt_row = connection.execute(
            "SELECT id FROM prompt_versions WHERE version_no = ?", (1,)
        ).fetchone()
        if prompt_row is None:
            has_active = connection.execute(
                "SELECT 1 FROM prompt_versions WHERE is_active = 1 LIMIT 1"
            ).fetchone()
            connection.execute(
                """
                INSERT INTO prompt_versions
                    (version_no, title, content, notes, sha256, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    1,
                    "Демо-промпт Hola Claro",
                    prompt,
                    "Исходная версия из технического задания",
                    sha256_text(prompt),
                    0 if has_active else 1,
                    utc_now(),
                ),
            )

        inserted_courses = 0
        for course in courses:
            exists = connection.execute(
                "SELECT 1 FROM courses WHERE code = ?", (course["code"],)
            ).fetchone()
            if exists is not None:
                continue
            connection.execute(
                """
                INSERT INTO courses (
                    code, title, short_description, description, target_audience, level,
                    format, duration_weeks, lessons_per_week, group_size, price_amount,
                    price_currency, price_basis, outcomes, requirements, limitations,
                    is_active, is_demo, source_label, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    course["code"],
                    course["title"],
                    course["short_description"],
                    course["description"],
                    course["target_audience"],
                    course["level"],
                    course["format"],
                    course.get("duration_weeks"),
                    course.get("lessons_per_week"),
                    course.get("group_size"),
                    course.get("price_amount"),
                    course.get("price_currency"),
                    course.get("price_basis"),
                    course["outcomes"],
                    course["requirements"],
                    course["limitations"],
                    1,
                    1,
                    "ТЗ, демонстрационные данные",
                    utc_now(),
                ),
            )
            inserted_courses += 1
    return {"courses_inserted": inserted_courses, "prompt_seeded": int(prompt_row is None)}

