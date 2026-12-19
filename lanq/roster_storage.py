import sqlite3
from typing import TypedDict

from lanq.clock import utcnow
from lanq.roster import RosterStudent


class Roster(TypedDict):
    id: int
    name: str
    created_at: str
    updated_at: str
    students: list[RosterStudent]


def roster_students(
    conn: sqlite3.Connection, roster_id: int
) -> list[RosterStudent]:
    rows = conn.execute(
        "SELECT student_id, name FROM roster_students "
        "WHERE roster_id = ? ORDER BY position",
        (roster_id,),
    ).fetchall()
    return [
        {"student_id": str(row["student_id"]), "name": str(row["name"])}
        for row in rows
    ]


def fetch_roster(conn: sqlite3.Connection, roster_id: int) -> Roster | None:
    row = conn.execute(
        "SELECT id, name, created_at, updated_at FROM rosters WHERE id = ?",
        (roster_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
        "students": roster_students(conn, roster_id),
    }


def list_rosters(conn: sqlite3.Connection) -> list[Roster]:
    rows = conn.execute(
        "SELECT id, name, created_at, updated_at FROM rosters "
        "ORDER BY name COLLATE NOCASE, id"
    ).fetchall()
    return [
        {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "students": roster_students(conn, int(row["id"])),
        }
        for row in rows
    ]


def _insert_students(
    conn: sqlite3.Connection, roster_id: int, students: list[RosterStudent]
) -> None:
    conn.executemany(
        "INSERT INTO roster_students "
        "(roster_id, position, student_id, student_id_key, name) "
        "VALUES (?, ?, ?, ?, ?)",
        [
            (
                roster_id,
                position,
                student["student_id"],
                student["student_id"].casefold(),
                student["name"],
            )
            for position, student in enumerate(students)
        ],
    )


def create_roster(
    conn: sqlite3.Connection, name: str, students: list[RosterStudent]
) -> int:
    now = utcnow()
    cursor = conn.execute(
        "INSERT INTO rosters (name, created_at, updated_at) VALUES (?, ?, ?)",
        (name, now, now),
    )
    assert cursor.lastrowid is not None
    roster_id = cursor.lastrowid
    _insert_students(conn, roster_id, students)
    return roster_id


def update_roster(
    conn: sqlite3.Connection,
    roster_id: int,
    name: str | None,
    students: list[RosterStudent] | None,
) -> None:
    if name is not None:
        conn.execute(
            "UPDATE rosters SET name = ?, updated_at = ? WHERE id = ?",
            (name, utcnow(), roster_id),
        )
    elif students is not None:
        conn.execute(
            "UPDATE rosters SET updated_at = ? WHERE id = ?",
            (utcnow(), roster_id),
        )
    if students is not None:
        conn.execute("DELETE FROM roster_students WHERE roster_id = ?", (roster_id,))
        _insert_students(conn, roster_id, students)


def delete_roster(conn: sqlite3.Connection, roster_id: int) -> None:
    conn.execute("DELETE FROM rosters WHERE id = ?", (roster_id,))
