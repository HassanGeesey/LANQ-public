import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from lanq.deps import get_db, require_admin
from lanq.roster import (
    ROSTER_VALIDATION_FAILED,
    RosterError,
    RosterStudent,
    parse_roster_students,
    validate_roster_name,
)
from lanq.roster_storage import (
    Roster,
    create_roster,
    delete_roster,
    fetch_roster,
    list_rosters,
    update_roster,
)
from lanq.validation import validation_detail

router = APIRouter(
    prefix="/api/admin/rosters", dependencies=[Depends(require_admin)]
)


class RosterCreate(BaseModel):
    name: str
    csv_text: str


class RosterUpdate(BaseModel):
    name: str | None = None
    csv_text: str | None = None


class RosterPreview(BaseModel):
    csv_text: str


def validated_name(name: str) -> str:
    try:
        return validate_roster_name(name)
    except RosterError as exc:
        raise HTTPException(
            status_code=422,
            detail=validation_detail(ROSTER_VALIDATION_FAILED, exc.errors),
        ) from None


def parsed_students(csv_text: str) -> list[RosterStudent]:
    try:
        return parse_roster_students(csv_text)
    except RosterError as exc:
        raise HTTPException(
            status_code=422,
            detail=validation_detail(ROSTER_VALIDATION_FAILED, exc.errors),
        ) from None


def require_roster(conn: sqlite3.Connection, roster_id: int) -> Roster:
    roster = fetch_roster(conn, roster_id)
    if roster is None:
        raise HTTPException(status_code=404, detail="Roster not found")
    return roster


@router.get("")
def get_rosters(conn: sqlite3.Connection = Depends(get_db)) -> list[Roster]:
    return list_rosters(conn)


@router.post("", status_code=201)
def post_roster(
    body: RosterCreate, conn: sqlite3.Connection = Depends(get_db)
) -> Roster:
    name = validated_name(body.name)
    students = parsed_students(body.csv_text)
    roster_id = create_roster(conn, name, students)
    roster = fetch_roster(conn, roster_id)
    assert roster is not None
    return roster


@router.post("/preview")
def preview_roster(body: RosterPreview) -> dict[str, list[RosterStudent]]:
    return {"students": parsed_students(body.csv_text)}


@router.get("/{roster_id}")
def get_roster(
    roster_id: int, conn: sqlite3.Connection = Depends(get_db)
) -> Roster:
    return require_roster(conn, roster_id)


@router.put("/{roster_id}")
def put_roster(
    roster_id: int,
    body: RosterCreate,
    conn: sqlite3.Connection = Depends(get_db),
) -> Roster:
    require_roster(conn, roster_id)
    name = validated_name(body.name)
    students = parsed_students(body.csv_text)
    update_roster(conn, roster_id, name, students)
    roster = fetch_roster(conn, roster_id)
    assert roster is not None
    return roster


@router.patch("/{roster_id}")
def patch_roster(
    roster_id: int,
    body: RosterUpdate,
    conn: sqlite3.Connection = Depends(get_db),
) -> Roster:
    require_roster(conn, roster_id)
    if body.name is None and body.csv_text is None:
        raise HTTPException(
            status_code=422,
            detail=validation_detail(
                ROSTER_VALIDATION_FAILED,
                [{"field": "body", "message": "At least one field is required"}],
            ),
        )
    name = validated_name(body.name) if body.name is not None else None
    students = (
        parsed_students(body.csv_text) if body.csv_text is not None else None
    )
    update_roster(conn, roster_id, name, students)
    roster = fetch_roster(conn, roster_id)
    assert roster is not None
    return roster


@router.delete("/{roster_id}")
def remove_roster(
    roster_id: int, conn: sqlite3.Connection = Depends(get_db)
) -> dict[str, bool]:
    require_roster(conn, roster_id)
    if conn.execute(
        "SELECT 1 FROM activity_runs WHERE roster_id = ? AND status = 'active'",
        (roster_id,),
    ).fetchone():
        raise HTTPException(
            status_code=409,
            detail="Stop the quiz using this roster before deleting it",
        )
    delete_roster(conn, roster_id)
    return {"ok": True}
