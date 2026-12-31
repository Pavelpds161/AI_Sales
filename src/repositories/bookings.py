from __future__ import annotations

import sqlite3
from typing import Any

from ..db import utc_now


CONFIRMED_BOOKING_STATUSES = ("local_confirmed", "google_confirmed", "pending_external")


def list_bookings(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT bookings.*, clients.display_name, clients.email, clients.phone,
               leads.goal, courses.code AS course_code, courses.title AS course_title
        FROM bookings
        JOIN clients ON clients.id = bookings.client_id
        JOIN leads ON leads.id = bookings.lead_id
        LEFT JOIN courses ON courses.id = leads.course_id
        ORDER BY bookings.start_utc DESC, bookings.id DESC
        """
    ).fetchall()


def get_booking(connection: sqlite3.Connection, booking_id: int) -> sqlite3.Row | None:
    return connection.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()


def update_booking_status(
    connection: sqlite3.Connection,
    booking_id: int,
    *,
    status: str,
    provider_event_id: str | None = None,
    error_text: str | None = None,
) -> None:
    with connection:
        connection.execute(
            """
            UPDATE bookings
            SET status = ?, provider_event_id = COALESCE(?, provider_event_id),
                error_text = ?, updated_at = ?
            WHERE id = ?
            """,
            (status, provider_event_id, error_text, utc_now(), booking_id),
        )

