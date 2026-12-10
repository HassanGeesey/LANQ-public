import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from lanq.deps import get_db, require_admin
from lanq.qna import (
    NO_ACTIVE_QNA,
    QNA_SUBMISSION_NOT_FOUND,
    AnsweredIn,
    SubmissionsOpenIn,
    block_device,
    delete_submission,
    fetch_submission,
    qna_dashboard_payload,
    set_submission_answered,
    set_submissions_open,
    start_qna_run,
)
from lanq.sessions import (
    ACTIVE_RUN_CONFLICT,
    active_session,
    fetch_session,
    session_payload,
)

router = APIRouter(prefix="/api/admin/qna", dependencies=[Depends(require_admin)])


class StartQnaIn(BaseModel):
    title: str = ""


def require_active_qna(conn: sqlite3.Connection) -> sqlite3.Row:
    active = active_session(conn)
    if active is None or str(active["type"]) != "qna":
        raise HTTPException(status_code=409, detail=NO_ACTIVE_QNA)
    return active


def require_submission(
    conn: sqlite3.Connection, run_id: int, submission_id: int
) -> sqlite3.Row:
    row = fetch_submission(conn, run_id, submission_id)
    if row is None:
        raise HTTPException(status_code=404, detail=QNA_SUBMISSION_NOT_FOUND)
    return row


def board_payload(conn: sqlite3.Connection, run_id: int) -> dict:
    """Answer from a freshly fetched run row so responses never go stale."""
    run = fetch_session(conn, run_id)
    assert run is not None
    return qna_dashboard_payload(conn, run)


@router.post("/start", status_code=201)
def start_qna(
    body: StartQnaIn, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    if active_session(conn) is not None:
        raise HTTPException(status_code=409, detail=ACTIVE_RUN_CONFLICT)
    try:
        run_id = start_qna_run(conn, body.title)
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail=ACTIVE_RUN_CONFLICT) from None
    row = fetch_session(conn, run_id)
    assert row is not None
    return session_payload(row)


@router.post("/submissions")
def update_qna_submissions_open(
    body: SubmissionsOpenIn, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    run = require_active_qna(conn)
    set_submissions_open(conn, run, body.open)
    return board_payload(conn, int(run["id"]))


@router.post("/submissions/{submission_id}/answered")
def mark_submission_answered(
    submission_id: int,
    body: AnsweredIn,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    run = require_active_qna(conn)
    require_submission(conn, int(run["id"]), submission_id)
    set_submission_answered(conn, int(run["id"]), submission_id, body.answered)
    return board_payload(conn, int(run["id"]))


@router.delete("/submissions/{submission_id}")
def remove_submission(
    submission_id: int, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    run = require_active_qna(conn)
    require_submission(conn, int(run["id"]), submission_id)
    delete_submission(conn, int(run["id"]), submission_id)
    return board_payload(conn, int(run["id"]))


@router.post("/submissions/{submission_id}/block")
def block_submission_device(
    submission_id: int, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    run = require_active_qna(conn)
    submission = require_submission(conn, int(run["id"]), submission_id)
    block_device(conn, int(run["id"]), str(submission["device_token_hash"]))
    return board_payload(conn, int(run["id"]))
