import csv
import io
from typing import TypedDict

from pydantic import BaseModel

from lanq.quizzes import MAX_OPTIONS, MIN_OPTIONS

QUIZ_IMPORT_FAILED = "Quiz import failed"
MAX_QUIZ_CSV_BYTES = 1_000_000
MAX_QUIZ_QUESTIONS = 500
OPTION_LETTERS = "abcdef"[:MAX_OPTIONS]
HEADER_ROW = 1

QUIZ_CSV_TEMPLATE = (
    "question,option_a,option_b,option_c,option_d,option_e,option_f,"
    "correct_answer\n"
    "Capital of France?,London,Paris,Berlin,Madrid,,,b\n"
)

REQUIRED_COLUMNS = {"question", "correctanswer"}
OPTION_COLUMNS = {f"option{letter}" for letter in OPTION_LETTERS}
KNOWN_COLUMNS = REQUIRED_COLUMNS | OPTION_COLUMNS


def normalized_option_column(letter: str) -> str:
    return f"option{letter}"


class ParsedOption(TypedDict):
    text: str
    correct: bool


class ParsedQuestion(TypedDict):
    text: str
    options: list[ParsedOption]


class QuizImportProblem(TypedDict):
    row: int
    message: str


class QuizImportIn(BaseModel):
    csv_text: str


class QuizImportError(ValueError):
    def __init__(self, errors: list[QuizImportProblem]) -> None:
        super().__init__(QUIZ_IMPORT_FAILED)
        self.errors = errors


def problem(row: int, message: str) -> QuizImportProblem:
    return {"row": row, "message": message}


def normalize_header(name: str) -> str:
    return "".join(name.split()).replace("_", "").casefold()


def parse_quiz_csv(csv_text: str) -> list[ParsedQuestion]:
    errors: list[QuizImportProblem] = []
    text = csv_text.lstrip("\ufeff")
    if len(text.encode("utf-8")) > MAX_QUIZ_CSV_BYTES:
        raise QuizImportError(
            [problem(HEADER_ROW, "CSV is too large (max 1 MB)")]
        )
    if not text.strip():
        raise QuizImportError(
            [problem(HEADER_ROW, "CSV must not be empty")]
        )

    reader = csv.reader(io.StringIO(text), strict=True)
    try:
        header = next(reader)
    except StopIteration:
        raise QuizImportError(
            [problem(HEADER_ROW, "CSV must not be empty")]
        ) from None
    except csv.Error:
        raise QuizImportError(
            [problem(HEADER_ROW, "CSV could not be parsed")]
        ) from None

    columns: dict[str, int] = {}
    unnamed_columns: list[int] = []
    for index, cell in enumerate(header):
        name = normalize_header(cell)
        if not name:
            unnamed_columns.append(index)
            continue
        if name not in KNOWN_COLUMNS:
            errors.append(
                problem(HEADER_ROW, f"Unknown column: {cell.strip()}")
            )
            continue
        if name in columns:
            errors.append(
                problem(HEADER_ROW, f"Repeated column: {cell.strip()}")
            )
            continue
        columns[name] = index

    for name in ("question", "correctanswer"):
        if name in columns:
            continue
        display = "correct_answer" if name == "correctanswer" else name
        errors.append(
            problem(HEADER_ROW, f"Missing required column: {display}")
        )

    option_letters = [
        letter for letter in OPTION_LETTERS
        if normalized_option_column(letter) in columns
    ]
    option_columns_are_valid = (
        MIN_OPTIONS <= len(option_letters) <= MAX_OPTIONS
        and option_letters == list(OPTION_LETTERS[: len(option_letters)])
    )
    if not option_letters:
        errors.append(
            problem(
                HEADER_ROW,
                "At least two option columns are required:"
                " option_a and option_b",
            )
        )
    elif not option_columns_are_valid:
        errors.append(
            problem(
                HEADER_ROW,
                "Option columns must be a contiguous run from option_a"
                " through option_N, with at least option_a and option_b",
            )
        )

    def value(row: list[str], name: str) -> str:
        index = columns.get(name)
        if index is None or index >= len(row):
            return ""
        return row[index]

    questions: list[ParsedQuestion] = []
    nonblank_rows = 0
    too_many_reported = False
    try:
        for row_number, row in enumerate(reader, start=2):
            if not any(cell.strip() for cell in row):
                continue
            nonblank_rows += 1
            if nonblank_rows > MAX_QUIZ_QUESTIONS:
                if not too_many_reported:
                    errors.append(
                        problem(
                            row_number,
                            f"Too many questions (max {MAX_QUIZ_QUESTIONS})",
                        )
                    )
                    too_many_reported = True
            errors_before_row = len(errors)
            extra = row[len(header) :]
            if any(cell.strip() for cell in extra):
                errors.append(problem(row_number, "Too many cells"))
            if any(
                index < len(row) and row[index].strip()
                for index in unnamed_columns
            ):
                errors.append(
                    problem(row_number, "Data in a column without a header")
                )

            question_text = ""
            if "question" in columns:
                question_text = value(row, "question").strip()
                if not question_text:
                    errors.append(
                        problem(row_number, "Question text is empty")
                    )

            answer_letter: str | None = None
            options: list[ParsedOption] = []
            if option_columns_are_valid:
                present_options = [
                    (letter, value(row, normalized_option_column(letter)).strip())
                    for letter in option_letters
                ]
                nonblank_options = [
                    (letter, option_text)
                    for letter, option_text in present_options
                    if option_text
                ]
                if len(nonblank_options) < MIN_OPTIONS:
                    errors.append(
                        problem(
                            row_number,
                            "A question must have between"
                            f" {MIN_OPTIONS} and {MAX_OPTIONS}"
                            " non-empty options",
                        )
                    )
                if "correctanswer" in columns:
                    answer = value(row, "correctanswer").strip().casefold()
                    if len(answer) != 1 or answer not in option_letters:
                        errors.append(
                            problem(
                                row_number,
                                "correct_answer must be a single letter that"
                                " matches an option column",
                            )
                        )
                    elif not value(row, normalized_option_column(answer)).strip():
                        errors.append(
                            problem(
                                row_number,
                                "correct_answer points at an empty option",
                            )
                        )
                    else:
                        answer_letter = answer
                options = [
                    {"text": option_text, "correct": letter == answer_letter}
                    for letter, option_text in nonblank_options
                ]

            if len(errors) == errors_before_row:
                questions.append({"text": question_text, "options": options})
    except csv.Error:
        errors.append(problem(reader.line_num, "CSV could not be parsed"))

    if not nonblank_rows:
        errors.append(problem(HEADER_ROW, "CSV has no questions"))
    if errors:
        raise QuizImportError(errors)
    return questions
