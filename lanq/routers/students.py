import secrets
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from lanq.deps import (
    PARTICIPANT_COOKIE,
    POLL_COOKIE,
    get_db,
    set_browser_cookie,
)
from lanq.polling import (
    ALREADY_VOTED,
    NO_ACTIVE_POLL,
    POLL_VOTE_VALIDATION_FAILED,
    PollVoteIn,
    cast_vote,
    ended_poll_for_token,
    has_voted,
    poll_payload,
    poll_run_for_student,
    vote_errors,
)
from lanq.qna import (
    NO_ACTIVE_QNA,
    QNA_CLOSED,
    QNA_DEVICE_BLOCKED,
    QNA_DEVICE_COOKIE,
    QNA_QUESTION_VALIDATION_FAILED,
    QNA_RUN_ENDED,
    QNA_SELF_LIKE,
    QNA_SUBMISSION_NOT_FOUND,
    QuestionIn,
    cooldown_remaining,
    create_submission,
    hash_device_token,
    is_device_blocked,
    like_submission,
    question_errors,
    student_board_payload,
    submissions_open as qna_submissions_open,
    unlike_submission,
)
from lanq.sessions import active_session, fetch_session, snapshot_of
from lanq.students import (
    ALREADY_SUBMITTED,
    ANSWER_VALIDATION_FAILED,
    DUPLICATE_STUDENT_ID,
    ID_NOT_ON_ROSTER,
    JOIN_VALIDATION_FAILED,
    LEFT_LAN,
    NOT_IN_RUNNING_QUIZ,
    NOT_JOINED,
    NO_ACTIVE_QUIZ,
    SESSION_ENDED,
    AnswerIn,
    JoinIn,
    answer_errors,
    create_participant,
    finalize_and_grade,
    game_state,
    has_attempt_with_id,
    is_same_attempt,
    join_errors,
    participant_by_token,
    participant_option_orders,
    quiz_payload,
    roster_student_id,
    save_answer,
    student_state,
)
from lanq.validation import validation_detail

router = APIRouter(prefix="/api/student")


def game_state_error(state: str) -> None:
    if state == "submitted":
        raise HTTPException(status_code=409, detail=ALREADY_SUBMITTED)
    if state in ("ended", "expired"):
        raise HTTPException(status_code=409, detail=SESSION_ENDED)
    if state == "left":
        raise HTTPException(status_code=409, detail=LEFT_LAN)
    raise HTTPException(status_code=409, detail=NOT_IN_RUNNING_QUIZ)


def require_open_qna(
    conn: sqlite3.Connection, run_id: int | None = None
) -> sqlite3.Row:
    run = (
        fetch_session(conn, run_id) if run_id is not None else active_session(conn)
    )
    if (
        run is None
        or str(run["type"]) != "qna"
        or str(run["status"]) != "active"
    ):
        raise HTTPException(status_code=409, detail=NO_ACTIVE_QNA)
    if not qna_submissions_open(run):
        raise HTTPException(status_code=409, detail=QNA_CLOSED)
    return run


def joined_game_state(
    request: Request, conn: sqlite3.Connection
) -> tuple[sqlite3.Row, sqlite3.Row | None, str]:
    token = request.cookies.get(PARTICIPANT_COOKIE)
    participant = participant_by_token(conn, token)
    if participant is None:
        raise HTTPException(status_code=401, detail=NOT_JOINED)
    active = active_session(conn)
    return participant, active, game_state(conn, active, participant)


@router.get("/state")
def get_state(
    request: Request, conn: sqlite3.Connection = Depends(get_db)
) -> dict[str, str | int]:
    poll_token = request.cookies.get(POLL_COOKIE)
    active = active_session(conn)
    if active is not None and str(active["type"]) == "qna":
        state = "qna" if qna_submissions_open(active) else "qna_closed"
        return {"state": state}
    if active is not None and str(active["type"]) == "poll":
        state = "voted" if has_voted(conn, int(active["id"]), poll_token) else "poll"
        return {"state": state}
    if active is None and ended_poll_for_token(conn, poll_token) is not None:
        return {"state": "poll_ended"}

    token = request.cookies.get(PARTICIPANT_COOKIE)
    participant = participant_by_token(conn, token)
    state = student_state(conn, token)
    result: dict[str, str | int] = {"state": state}
    if state == "submitted" and participant is not None:
        session = fetch_session(conn, int(participant["session_id"]))
        snapshot = snapshot_of(session) if session is not None else {"questions": []}
        result["score"] = int(participant["score"] or 0)
        result["question_count"] = len(snapshot["questions"])
    return result


@router.get("/qna")
def get_qna(
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    active = active_session(conn)
    if active is None or str(active["type"]) != "qna":
        raise HTTPException(status_code=409, detail=NO_ACTIVE_QNA)
    token = request.cookies.get(QNA_DEVICE_COOKIE)
    if token is None:
        token = secrets.token_urlsafe(32)
        set_browser_cookie(response, QNA_DEVICE_COOKIE, token)
    return student_board_payload(conn, active, hash_device_token(token))


@router.post("/qna/submit", status_code=201)
def post_qna_question(
    body: QuestionIn,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    active = require_open_qna(conn)
    errors = question_errors(body)
    if errors:
        raise HTTPException(
            status_code=422,
            detail=validation_detail(QNA_QUESTION_VALIDATION_FAILED, errors),
        )
    # Serialize the close/block/cooldown checks and the insert so two
    # concurrent submits from one device cannot both slip through the
    # 15-second window, and a teacher closing or stopping the board while
    # this request was validating stays authoritative.
    conn.execute("BEGIN IMMEDIATE")
    active = require_open_qna(conn, int(active["id"]))
    token = request.cookies.get(QNA_DEVICE_COOKIE)
    new_token = token is None
    if token is None:
        token = secrets.token_urlsafe(32)
    token_hash = hash_device_token(token)
    if is_device_blocked(conn, int(active["id"]), token_hash):
        raise HTTPException(status_code=403, detail=QNA_DEVICE_BLOCKED)
    remaining = cooldown_remaining(conn, int(active["id"]), token_hash)
    if remaining > 0:
        seconds = "second" if remaining == 1 else "seconds"
        raise HTTPException(
            status_code=429,
            detail=f"Please wait {remaining} {seconds} before asking another question.",
            headers={"Retry-After": str(remaining)},
        )
    submission = create_submission(
        conn,
        int(active["id"]),
        token_hash,
        body.text,
        body.name,
    )
    if new_token:
        set_browser_cookie(response, QNA_DEVICE_COOKIE, token)
    return {
        "submitted": True,
        "id": submission["id"],
        "submitted_at": submission["submitted_at"],
    }


def require_active_qna(conn: sqlite3.Connection) -> sqlite3.Row:
    active = active_session(conn)
    if active is None or str(active["type"]) != "qna":
        raise HTTPException(status_code=409, detail=NO_ACTIVE_QNA)
    return active


def qna_device_hash(request: Request, response: Response) -> str:
    token = request.cookies.get(QNA_DEVICE_COOKIE)
    if token is None:
        token = secrets.token_urlsafe(32)
        set_browser_cookie(response, QNA_DEVICE_COOKIE, token)
    return hash_device_token(token)


@router.post("/qna/submissions/{submission_id}/like")
def post_qna_like(
    submission_id: int,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    run = require_active_qna(conn)
    token_hash = qna_device_hash(request, response)
    try:
        return like_submission(conn, run, submission_id, token_hash)
    except ValueError:
        raise HTTPException(status_code=409, detail=QNA_RUN_ENDED) from None
    except LookupError:
        raise HTTPException(status_code=404, detail=QNA_SUBMISSION_NOT_FOUND) from None
    except PermissionError:
        raise HTTPException(status_code=409, detail=QNA_SELF_LIKE) from None
    except RuntimeError:
        raise HTTPException(status_code=403, detail=QNA_DEVICE_BLOCKED) from None


@router.post("/qna/submissions/{submission_id}/unlike")
def post_qna_unlike(
    submission_id: int,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    run = require_active_qna(conn)
    token_hash = qna_device_hash(request, response)
    try:
        return unlike_submission(conn, run, submission_id, token_hash)
    except ValueError:
        raise HTTPException(status_code=409, detail=QNA_RUN_ENDED) from None
    except LookupError:
        raise HTTPException(status_code=404, detail=QNA_SUBMISSION_NOT_FOUND) from None
    except RuntimeError:
        raise HTTPException(status_code=403, detail=QNA_DEVICE_BLOCKED) from None


@router.get("/poll")
def get_poll(
    request: Request, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    poll_token = request.cookies.get(POLL_COOKIE)
    run = poll_run_for_student(conn, poll_token)
    if run is None:
        raise HTTPException(status_code=409, detail=NO_ACTIVE_POLL)
    return poll_payload(conn, run, poll_token)


@router.post("/poll/vote", status_code=201)
def post_poll_vote(
    body: PollVoteIn,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    active = active_session(conn)
    if active is None or str(active["type"]) != "poll":
        raise HTTPException(status_code=409, detail=NO_ACTIVE_POLL)
    poll_token = request.cookies.get(POLL_COOKIE)
    errors = vote_errors(snapshot_of(active), body.answers)
    if errors:
        raise HTTPException(
            status_code=422,
            detail=validation_detail(POLL_VOTE_VALIDATION_FAILED, errors),
        )
    token = poll_token or secrets.token_urlsafe(32)
    try:
        cast_vote(conn, active, token, body.answers)
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail=ALREADY_VOTED) from None
    if poll_token is None:
        set_browser_cookie(response, POLL_COOKIE, token)
    return poll_payload(conn, active, token)


@router.post("/join", status_code=201, response_model=None)
def post_join(
    body: JoinIn,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, str] | JSONResponse:
    errors = join_errors(body)
    if errors:
        raise HTTPException(
            status_code=422,
            detail=validation_detail(JOIN_VALIDATION_FAILED, errors),
        )
    active = active_session(conn)
    if active is None:
        raise HTTPException(status_code=409, detail=NO_ACTIVE_QUIZ)

    token = request.cookies.get(PARTICIPANT_COOKIE)
    entered_id = body.student_id.strip()
    session_id = int(active["id"])
    participant = participant_by_token(conn, token)
    student_id = roster_student_id(conn, active, entered_id)
    if student_id is None:
        if (
            participant is None
            or int(participant["session_id"]) != session_id
            or str(participant["student_id"]).casefold() != entered_id.casefold()
        ):
            raise HTTPException(status_code=403, detail=ID_NOT_ON_ROSTER)
        student_id = str(participant["student_id"])
    name = body.name.strip()
    if participant is not None:
        state = game_state(conn, active, participant)
        if state == "left":
            raise HTTPException(status_code=409, detail=LEFT_LAN)
        if is_same_attempt(participant, session_id, student_id, name):
            return JSONResponse(content={"state": state})
    if has_attempt_with_id(conn, session_id, student_id):
        raise HTTPException(status_code=409, detail=DUPLICATE_STUDENT_ID)

    new_token = create_participant(
        conn, session_id, snapshot_of(active), student_id, name
    )
    set_browser_cookie(response, PARTICIPANT_COOKIE, new_token)
    return {"state": "quiz"}


@router.get("/quiz")
def get_quiz(
    request: Request, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    participant, active, state = joined_game_state(request, conn)
    if state != "quiz":
        game_state_error(state)
    assert active is not None
    return quiz_payload(conn, active, participant)


@router.post("/answer")
def post_answer(
    body: AnswerIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, bool]:
    participant, active, state = joined_game_state(request, conn)
    if state != "quiz":
        game_state_error(state)
    assert active is not None
    option_orders = participant_option_orders(participant)
    errors = answer_errors(
        snapshot_of(active), option_orders, body.question_id, body.position
    )
    if errors:
        raise HTTPException(
            status_code=422,
            detail=validation_detail(ANSWER_VALIDATION_FAILED, errors),
        )
    save_answer(
        conn, participant, option_orders, body.question_id, body.position
    )
    return {"saved": True}


@router.post("/submit")
def post_submit(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, str | int]:
    participant, active, state = joined_game_state(request, conn)
    if state == "submitted":
        session = fetch_session(conn, int(participant["session_id"]))
        snapshot = snapshot_of(session) if session is not None else {"questions": []}
        return {
            "state": "submitted",
            "score": int(participant["score"] or 0),
            "question_count": len(snapshot["questions"]),
        }
    if state != "quiz":
        game_state_error(state)
    assert active is not None
    snapshot = snapshot_of(active)
    score = finalize_and_grade(conn, participant, snapshot)
    return {"state": "submitted", "score": score, "question_count": len(snapshot["questions"])}
