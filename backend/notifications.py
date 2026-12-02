"""Account-scoped notifications created in the originating transaction."""


def emit(conn, student_id: int, event_type: str, entity_id: int) -> None:
    conn.execute(
        """INSERT INTO notifications (student_id, event_type, entity_id) VALUES (?, ?, ?)
           ON CONFLICT (student_id, event_type, entity_id) DO NOTHING""",
        (student_id, event_type, entity_id),
    )


def list_for_student(conn, student_id: int, *, limit: int, offset: int):
    return conn.execute(
        """SELECT notification_id, event_type, entity_id, created_at, read_at
           FROM notifications WHERE student_id = ?
           ORDER BY notification_id DESC LIMIT ? OFFSET ?""",
        (student_id, limit, offset),
    ).fetchall()


def mark_read(conn, student_id: int, notification_id: int) -> None:
    conn.execute(
        """UPDATE notifications SET read_at = CURRENT_TIMESTAMP
           WHERE student_id = ? AND notification_id = ? AND read_at IS NULL""",
        (student_id, notification_id),
    )
