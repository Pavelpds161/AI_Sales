from __future__ import annotations

import sqlite3

from ..db import utc_now


OPEN_LEAD_STATUSES = ("new", "qualifying", "interested", "booking_requested", "booked")


def list_leads(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT leads.*, clients.display_name, clients.email, clients.phone,
               courses.code AS course_code, courses.title AS course_title
        FROM leads
        JOIN clients ON clients.id = leads.client_id
        LEFT JOIN courses ON courses.id = leads.course_id
        ORDER BY leads.updated_at DESC, leads.id DESC
        """
    ).fetchall()


def update_lead_status(connection: sqlite3.Connection, lead_id: int, status: str) -> None:
    if status not in {"new", "qualifying", "interested", "booking_requested", "booked", "closed_lost"}:
        raise ValueError("Недопустимый статус лида.")
    lead = connection.execute("SELECT status FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if lead is None:
        raise ValueError("Заявка не найдена.")
    confirmed_booking = connection.execute(
        "SELECT id FROM bookings WHERE lead_id = ? AND status IN ('local_confirmed', 'google_confirmed') LIMIT 1",
        (lead_id,),
    ).fetchone()
    if status == "booked" and confirmed_booking is None:
        raise ValueError("Статус booked требует подтверждённой записи.")
    if lead["status"] == "booked" and confirmed_booking is not None and status != "booked":
        raise ValueError("Сначала отмените подтверждённую запись.")
    with connection:
        connection.execute(
            "UPDATE leads SET status = ?, updated_at = ? WHERE id = ?",
            (status, utc_now(), lead_id),
        )


def get_or_create_lead(
    connection: sqlite3.Connection,
    *,
    client_id: int,
    conversation_id: int,
    course_id: int | None,
    goal: str,
    status: str = "new",
    contact_confirmed: bool,
) -> tuple[int, bool]:
    if status not in {"new", "qualifying", "interested", "booking_requested", "booked", "closed_lost"}:
        raise ValueError("Недопустимый статус лида.")
    client = connection.execute(
        "SELECT email, phone, contact_confirmed FROM clients WHERE id = ? AND deleted_at IS NULL", (client_id,)
    ).fetchone()
    if client is None or not contact_confirmed or not client["contact_confirmed"] or not (client["email"] or client["phone"]):
        raise ValueError("Для лида нужен подтверждённый контакт клиента.")
    if not goal.strip():
        raise ValueError("Для лида нужна цель клиента.")
    related_chat = connection.execute(
        "SELECT id FROM conversations WHERE id = ? AND client_id = ?", (conversation_id, client_id)
    ).fetchone()
    if related_chat is None:
        raise ValueError("Беседа не принадлежит выбранному клиенту.")
    existing = connection.execute(
        """
        SELECT id, status FROM leads
        WHERE client_id = ?
          AND (course_id IS ? OR course_id = ?)
          AND status IN (?, ?, ?, ?, ?)
        ORDER BY id LIMIT 1
        """,
        (client_id, course_id, course_id, *OPEN_LEAD_STATUSES),
    ).fetchone()
    now = utc_now()
    with connection:
        if existing is not None:
            next_status = "booked" if existing["status"] == "booked" else status
            connection.execute(
                """
                UPDATE leads SET goal = ?, status = ?, contact_confirmed = ?, updated_at = ?
                WHERE id = ?
                """,
                (goal.strip(), next_status, int(contact_confirmed), now, existing["id"]),
            )
            return int(existing["id"]), False
        cursor = connection.execute(
            """
            INSERT INTO leads
                (client_id, conversation_id, course_id, goal, status, contact_confirmed, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (client_id, conversation_id, course_id, goal.strip(), status, int(contact_confirmed), now, now),
        )
    return int(cursor.lastrowid), True

