import sqlite3

from fastapi import APIRouter, Depends, HTTPException

from lanq.deps import get_db, require_admin
from lanq.polling import (
    NO_ACTIVE_POLL,
    PollResultsIn,
    poll_dashboard_payload,
    set_results_visible,
)
from lanq.quizzes import (
    QuizIn,
    fetch_quiz,
    validation_errors,
    validation_message,
)
from lanq.sessions import (
    ACTIVE_RUN_CONFLICT,
    active_session,
    fetch_session,
    session_payload,
    start_poll_run,
)
from lanq.validation import raise_validation

router = APIRouter(prefix="/api/admin/polls", dependencies=[Depends(require_admin)])


def ensure_valid_poll(body: QuizIn) -> None:
    raise_validation(validation_message("poll"), validation_errors(body, "poll"))


def questions_from_body(body: QuizIn) -> list[dict]:
    return [
        {
            "id": index,
            "text": question.text.strip(),
            "options": [option.text.strip() for option in question.options],
        }
        for index, question in enumerate(body.questions, start=1)
    ]


def questions_from_template(quiz: dict) -> list[dict]:
    return [
        {
            "id": int(question["id"]),
            "text": question["text"],
            "options": [option["text"] for option in question["options"]],
        }
        for question in quiz["questions"]
    ]


def start_poll(
    conn: sqlite3.Connection,
    *,
    title: str,
    questions: list[dict],
    template_id: int | None,
) -> dict:
    if active_session(conn) is not None:
        raise HTTPException(status_code=409, detail=ACTIVE_RUN_CONFLICT)
    try:
        run_id = start_poll_run(
            conn,
            title=title,
            questions=questions,
            template_id=template_id,
        )
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail=ACTIVE_RUN_CONFLICT) from None
    row = fetch_session(conn, run_id)
    assert row is not None
    return session_payload(row)


@router.post("/start", status_code=201)
def quick_start_poll(
    body: QuizIn, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    ensure_valid_poll(body)
    return start_poll(
        conn,
        title=body.title.strip(),
        questions=questions_from_body(body),
        template_id=None,
    )


@router.post("/{template_id}/start", status_code=201)
def start_saved_poll(
    template_id: int, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    quiz = fetch_quiz(conn, template_id)
    if quiz is None or quiz["type"] != "poll":
        raise HTTPException(status_code=404, detail="Poll not found")
    return start_poll(
        conn,
        title=quiz["title"],
        questions=questions_from_template(quiz),
        template_id=template_id,
    )


@router.post("/results")
def update_poll_results(
    body: PollResultsIn, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    active = active_session(conn)
    if active is None or str(active["type"]) != "poll":
        raise HTTPException(status_code=409, detail=NO_ACTIVE_POLL)
    set_results_visible(conn, active, body.visible)
    updated = fetch_session(conn, int(active["id"]))
    assert updated is not None
    return poll_dashboard_payload(conn, updated)
