import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Response

from lanq.deps import get_db, require_admin
from lanq.quiz_import import (
    QUIZ_CSV_TEMPLATE,
    QUIZ_IMPORT_FAILED,
    QuizImportError,
    QuizImportIn,
    parse_quiz_csv,
)
from lanq.quizzes import (
    TEMPLATE_TYPES,
    QuizIn,
    QuizUpdate,
    create_quiz,
    fetch_quiz,
    list_quizzes,
    remove_quiz,
    replace_quiz,
    update_errors,
    validation_errors,
    validation_message,
)
from lanq.sessions import QUIZ_LOCKED, quiz_is_locked
from lanq.students import preview_quiz_payload
from lanq.validation import raise_validation, validation_detail

router = APIRouter(
    prefix="/api/admin/quizzes", dependencies=[Depends(require_admin)]
)


def ensure_valid(errors: list[dict[str, str]], template_type: str) -> None:
    raise_validation(validation_message(template_type), errors)


def require_editable(conn: sqlite3.Connection, quiz_id: int) -> None:
    if fetch_quiz(conn, quiz_id) is None:
        raise HTTPException(status_code=404, detail="Quiz not found")
    if quiz_is_locked(conn, quiz_id):
        raise HTTPException(status_code=409, detail=QUIZ_LOCKED)


@router.get("")
def get_quizzes(
    type: str | None = None, conn: sqlite3.Connection = Depends(get_db)
) -> list[dict]:
    if type is not None and type not in TEMPLATE_TYPES:
        raise HTTPException(status_code=422, detail="Invalid type filter")
    return list_quizzes(conn, type)


@router.post("", status_code=201)
def post_quiz(
    body: QuizIn, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    ensure_valid(validation_errors(body), body.type)
    quiz_id = create_quiz(conn, body)
    quiz = fetch_quiz(conn, quiz_id)
    assert quiz is not None
    return quiz


@router.post("/import/preview")
def preview_quiz_import(body: QuizImportIn) -> dict:
    try:
        questions = parse_quiz_csv(body.csv_text)
    except QuizImportError as exc:
        raise HTTPException(
            status_code=422,
            detail=validation_detail(QUIZ_IMPORT_FAILED, exc.errors),
        ) from None
    return {"questions": questions}


@router.get("/import/template")
def download_quiz_template() -> Response:
    return Response(
        content=QUIZ_CSV_TEMPLATE,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                'attachment; filename="quiz-csv-template.csv"'
            )
        },
    )


@router.get("/{quiz_id}")
def get_quiz(quiz_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    quiz = fetch_quiz(conn, quiz_id)
    if quiz is None:
        raise HTTPException(status_code=404, detail="Quiz not found")
    return quiz


@router.get("/{quiz_id}/preview")
def preview_quiz(quiz_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    quiz = fetch_quiz(conn, quiz_id)
    if quiz is None:
        raise HTTPException(status_code=404, detail="Quiz not found")
    if quiz["type"] == "poll":
        raise HTTPException(status_code=409, detail="Polls do not have a quiz preview")
    snapshot = {
        "title": quiz["title"],
        "time_limit_seconds": quiz["time_limit_seconds"],
        "questions": [
            {
                "id": int(question["id"]),
                "text": question["text"],
                "options": [option["text"] for option in question["options"]],
                "correct_index": next(
                    index
                    for index, option in enumerate(question["options"])
                    if option["correct"]
                ),
            }
            for question in quiz["questions"]
        ],
    }
    return preview_quiz_payload(snapshot)


@router.put("/{quiz_id}")
def put_quiz(
    quiz_id: int, body: QuizUpdate, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    require_editable(conn, quiz_id)
    ensure_valid(update_errors(conn, quiz_id, body), body.type)
    replace_quiz(conn, quiz_id, body)
    quiz = fetch_quiz(conn, quiz_id)
    assert quiz is not None
    return quiz


@router.delete("/{quiz_id}")
def delete_quiz(
    quiz_id: int, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    require_editable(conn, quiz_id)
    remove_quiz(conn, quiz_id)
    return {"ok": True}
