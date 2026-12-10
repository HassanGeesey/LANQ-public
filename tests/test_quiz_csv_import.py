import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lanq.quiz_import import (
    QuizImportError,
    QuizImportProblem,
    parse_quiz_csv,
)

BOM = "\ufeff"


def test_parser_reads_quoted_cells_commas_and_newlines() -> None:
    csv_text = (
        BOM
        + "question,option_a,option_b,option_c,option_d,correct_answer\r\n"
        + '"Capital of France, really?","London, UK",Paris,Berlin,Madrid,b\r\n'
        + '"A question\nwith a newline",first,second,,,a\r\n'
    )

    questions = parse_quiz_csv(csv_text)

    assert questions == [
        {
            "text": "Capital of France, really?",
            "options": [
                {"text": "London, UK", "correct": False},
                {"text": "Paris", "correct": True},
                {"text": "Berlin", "correct": False},
                {"text": "Madrid", "correct": False},
            ],
        },
        {
            "text": "A question\nwith a newline",
            "options": [
                {"text": "first", "correct": True},
                {"text": "second", "correct": False},
            ],
        },
    ]


def test_parser_keeps_answer_letters_mapped_when_option_cells_are_blank() -> None:
    csv_text = (
        "question,option_a,option_b,option_c,correct_answer\n"
        "Pick the middle one,first,,third,c\n"
    )

    assert parse_quiz_csv(csv_text) == [
        {
            "text": "Pick the middle one",
            "options": [
                {"text": "first", "correct": False},
                {"text": "third", "correct": True},
            ],
        }
    ]


def test_parser_supports_two_option_questions() -> None:
    csv_text = (
        "question,option_a,option_b,correct_answer\n"
        "2 + 2?,3,4,b\n"
    )

    assert parse_quiz_csv(csv_text) == [
        {
            "text": "2 + 2?",
            "options": [
                {"text": "3", "correct": False},
                {"text": "4", "correct": True},
            ],
        }
    ]


def test_parser_supports_six_options_in_column_order() -> None:
    csv_text = (
        "correct_answer,option_f,question,option_c,option_a,option_e,"
        "option_b,option_d\n"
        "f,F,Pick the last one,C,A,E,B,D\n"
    )

    assert parse_quiz_csv(csv_text) == [
        {
            "text": "Pick the last one",
            "options": [
                {"text": "A", "correct": False},
                {"text": "B", "correct": False},
                {"text": "C", "correct": False},
                {"text": "D", "correct": False},
                {"text": "E", "correct": False},
                {"text": "F", "correct": True},
            ],
        }
    ]


def test_parser_matches_header_names_case_and_space_insensitively() -> None:
    csv_text = (
        " Question , Option A , OPTION B , Correct Answer \n"
        "Pick one,first,second,a\n"
    )

    assert parse_quiz_csv(csv_text) == [
        {
            "text": "Pick one",
            "options": [
                {"text": "first", "correct": True},
                {"text": "second", "correct": False},
            ],
        }
    ]


def test_parser_rejects_a_file_that_violates_the_contract() -> None:
    with pytest.raises(QuizImportError):
        parse_quiz_csv("question,correct_answer\nNo options here,a\n")


def problems(csv_text: str) -> list[QuizImportProblem]:
    with pytest.raises(QuizImportError) as excinfo:
        parse_quiz_csv(csv_text)
    return excinfo.value.errors


def test_parser_ignores_trailing_empty_header_cells() -> None:
    csv_text = (
        "question,option_a,option_b,correct_answer,,,\n"
        "2 + 2?,3,4,b,,\n"
    )

    assert parse_quiz_csv(csv_text) == [
        {
            "text": "2 + 2?",
            "options": [
                {"text": "3", "correct": False},
                {"text": "4", "correct": True},
            ],
        }
    ]


def test_parser_rejects_unknown_columns_on_the_header_row() -> None:
    assert problems(
        "question,option_a,option_b,correct_answer,difficulty\n"
        "Q,first,second,a,easy\n"
    ) == [{"row": 1, "message": "Unknown column: difficulty"}]


def test_parser_reports_every_missing_required_column() -> None:
    assert problems("option_a,option_b\nfirst,second\n") == [
        {"row": 1, "message": "Missing required column: question"},
        {"row": 1, "message": "Missing required column: correct_answer"},
    ]


def test_parser_rejects_data_in_a_column_without_a_header() -> None:
    assert problems(
        "question,option_a,option_b,correct_answer,\n"
        "Q,first,second,a,stray\n"
    ) == [
        {
            "row": 2,
            "message": "Data in a column without a header",
        }
    ]


def test_parser_rejects_a_gap_in_the_option_columns() -> None:
    assert problems(
        "question,option_a,option_c,correct_answer\nQ,first,third,a\n"
    ) == [
        {
            "row": 1,
            "message": (
                "Option columns must be a contiguous run from option_a"
                " through option_N, with at least option_a and option_b"
            ),
        }
    ]


def test_parser_rejects_a_single_option_column() -> None:
    assert problems(
        "question,option_a,correct_answer\nQ,first,a\n"
    ) == [
        {
            "row": 1,
            "message": (
                "Option columns must be a contiguous run from option_a"
                " through option_N, with at least option_a and option_b"
            ),
        }
    ]


def test_parser_rejects_a_repeated_column() -> None:
    assert problems(
        "question,option_a,option_b,correct_answer,question\n"
        "Q,first,second,a,Again\n"
    ) == [{"row": 1, "message": "Repeated column: question"}]


def test_parser_trims_and_folds_the_correct_answer() -> None:
    assert parse_quiz_csv(
        "question,option_a,option_b,option_c,correct_answer\n"
        "Pick the middle,first,second,third,  B  \n"
    )[0]["options"] == [
        {"text": "first", "correct": False},
        {"text": "second", "correct": True},
        {"text": "third", "correct": False},
    ]


@pytest.mark.parametrize("answer", ["", "2", "b2", "option_b", "d"])
def test_parser_rejects_invalid_correct_answers(answer: str) -> None:
    assert problems(
        "question,option_a,option_b,option_c,correct_answer\n"
        f"Pick one,first,second,third,{answer}\n"
    ) == [
        {
            "row": 2,
            "message": (
                "correct_answer must be a single letter that matches an"
                " option column"
            ),
        }
    ]


def test_parser_rejects_a_correct_answer_that_points_at_a_blank_option() -> None:
    assert problems(
        "question,option_a,option_b,option_c,correct_answer\n"
        "Pick the middle,first,,third,b\n"
    ) == [{"row": 2, "message": "correct_answer points at an empty option"}]


def test_parser_rejects_an_empty_question() -> None:
    assert problems(
        "question,option_a,option_b,correct_answer\n,a,b,a\n"
    ) == [{"row": 2, "message": "Question text is empty"}]


def test_parser_rejects_a_question_with_fewer_than_two_options() -> None:
    assert problems(
        "question,option_a,option_b,correct_answer\nOnly one,answer,,a\n"
    ) == [
        {
            "row": 2,
            "message": (
                "A question must have between 2 and 6 non-empty options"
            ),
        }
    ]


def test_parser_skips_fully_blank_rows() -> None:
    csv_text = (
        "question,option_a,option_b,correct_answer\n"
        "\n"
        "First,3,4,b\n"
        ",,,\n"
        "Second,5,6,a\n"
    )

    assert [question["text"] for question in parse_quiz_csv(csv_text)] == [
        "First",
        "Second",
    ]


def test_parser_rejects_a_file_with_no_questions() -> None:
    assert problems(
        "question,option_a,option_b,correct_answer\n\n,,\n"
    ) == [{"row": 1, "message": "CSV has no questions"}]


def test_parser_rejects_csv_text_over_one_megabyte() -> None:
    assert problems("x" * 1_000_001) == [
        {"row": 1, "message": "CSV is too large (max 1 MB)"}
    ]


def test_parser_measures_the_size_limit_in_utf8_bytes() -> None:
    assert problems("é" * 500_001) == [
        {"row": 1, "message": "CSV is too large (max 1 MB)"}
    ]


def test_parser_accepts_five_hundred_questions() -> None:
    rows = "\n".join(f"Q{index},a,b,a" for index in range(500))

    questions = parse_quiz_csv(
        "question,option_a,option_b,correct_answer\n" + rows + "\n"
    )

    assert len(questions) == 500


def test_parser_rejects_more_than_five_hundred_questions() -> None:
    rows = "\n".join(f"Q{index},a,b,a" for index in range(501))

    assert problems(
        "question,option_a,option_b,correct_answer\n" + rows + "\n"
    ) == [{"row": 502, "message": "Too many questions (max 500)"}]


def test_parser_still_reports_row_errors_past_the_question_limit() -> None:
    rows = [f"Q{index},a,b,a" for index in range(500)]
    rows += [",a,b,a", "Bad answer,a,b,z"]

    assert problems(
        "question,option_a,option_b,correct_answer\n" + "\n".join(rows) + "\n"
    ) == [
        {"row": 502, "message": "Too many questions (max 500)"},
        {"row": 502, "message": "Question text is empty"},
        {
            "row": 503,
            "message": (
                "correct_answer must be a single letter that matches an"
                " option column"
            ),
        },
    ]


def test_parser_reports_every_problem_in_one_attempt() -> None:
    csv_text = (
        "question,option_a,option_b,option_c,correct_answer\n"
        "Valid,a,b,c,a\n"
        ",a,b,c,b\n"
        "Only one,a,,,a\n"
        "Bad answer,a,b,c,2\n"
        "Points at blank,a,,c,b\n"
        "\n"
        "Too few cells,a,b,c\n"
    )

    assert problems(csv_text) == [
        {"row": 3, "message": "Question text is empty"},
        {
            "row": 4,
            "message": (
                "A question must have between 2 and 6 non-empty options"
            ),
        },
        {
            "row": 5,
            "message": (
                "correct_answer must be a single letter that matches an"
                " option column"
            ),
        },
        {"row": 6, "message": "correct_answer points at an empty option"},
        {
            "row": 8,
            "message": (
                "correct_answer must be a single letter that matches an"
                " option column"
            ),
        },
    ]


def test_import_preview_requires_admin_authentication(client: TestClient) -> None:
    response = client.post(
        "/api/admin/quizzes/import/preview",
        json={"csv_text": "question,option_a,option_b,correct_answer\nQ,a,b,a\n"},
    )
    assert response.status_code == 401

    client.cookies.set("lanq_session", "not-a-real-token")
    response = client.post(
        "/api/admin/quizzes/import/preview",
        json={"csv_text": "question,option_a,option_b,correct_answer\nQ,a,b,a\n"},
    )
    assert response.status_code == 401


def test_import_preview_returns_questions_without_saving_anything(
    admin_client: TestClient, db_path: Path
) -> None:
    csv_text = (
        "question,option_a,option_b,option_c,correct_answer\n"
        "Capital of France?,London,Paris,Berlin,b\n"
        "2 + 2?,3,4,5,b\n"
    )
    with sqlite3.connect(db_path) as conn:
        before_quizzes = conn.execute("SELECT COUNT(*) FROM quizzes").fetchone()[0]
        before_questions = conn.execute(
            "SELECT COUNT(*) FROM questions"
        ).fetchone()[0]

    response = admin_client.post(
        "/api/admin/quizzes/import/preview", json={"csv_text": csv_text}
    )

    assert response.status_code == 200
    assert response.json() == {
        "questions": [
            {
                "text": "Capital of France?",
                "options": [
                    {"text": "London", "correct": False},
                    {"text": "Paris", "correct": True},
                    {"text": "Berlin", "correct": False},
                ],
            },
            {
                "text": "2 + 2?",
                "options": [
                    {"text": "3", "correct": False},
                    {"text": "4", "correct": True},
                    {"text": "5", "correct": False},
                ],
            },
        ]
    }
    assert admin_client.get("/api/admin/quizzes").json() == []

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM quizzes").fetchone()[0] == (
            before_quizzes
        )
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == (
            before_questions
        )


def test_import_preview_rejects_an_invalid_file_with_row_level_errors(
    admin_client: TestClient,
) -> None:
    csv_text = (
        "question,option_a,option_b,correct_answer\n"
        "Fine,a,b,a\n"
        ",a,b,a\n"
        "Bad answer,a,b,z\n"
    )

    response = admin_client.post(
        "/api/admin/quizzes/import/preview", json={"csv_text": csv_text}
    )

    assert response.status_code == 422
    assert response.json() == {
        "detail": {
            "message": "Quiz import failed",
            "errors": [
                {"row": 3, "message": "Question text is empty"},
                {
                    "row": 4,
                    "message": (
                        "correct_answer must be a single letter that matches"
                        " an option column"
                    ),
                },
            ],
        }
    }
    assert admin_client.get("/api/admin/quizzes").json() == []


def test_template_download_is_a_utf8_csv_with_one_example_question(
    admin_client: TestClient,
) -> None:
    response = admin_client.get("/api/admin/quizzes/import/template")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    text = response.content.decode("utf-8")
    lines = text.strip().splitlines()
    assert lines[0] == (
        "question,option_a,option_b,option_c,option_d,option_e,option_f,"
        "correct_answer"
    )
    assert len(lines) == 2
    parsed = parse_quiz_csv(text)
    assert len(parsed) == 1
    assert len(parsed[0]["options"]) == 4
    assert any(option["correct"] for option in parsed[0]["options"])


def test_admin_page_exposes_quiz_csv_import_controls(client: TestClient) -> None:
    response = client.get("/admin")

    assert response.status_code == 200
    for element_id in (
        "quiz-import-controls",
        "import-csv-button",
        "download-csv-template-button",
        "quiz-csv-file",
        "quiz-import-error",
    ):
        assert f'id="{element_id}"' in response.text, element_id


def test_admin_script_lists_every_import_problem_with_its_row(
    client: TestClient,
) -> None:
    script = client.get("/static/js/admin.js")

    assert script.status_code == 200
    assert "showQuizImportErrors(err.errors)" in script.text
    assert "error.row" in script.text
    assert "Row ${row}: ${message}" in script.text
