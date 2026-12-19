import csv
import io
from typing import TypedDict

ROSTER_VALIDATION_FAILED = "Roster validation failed"
MAX_ROSTER_BYTES = 1_000_000
MAX_ROSTER_CHARS = MAX_ROSTER_BYTES
MAX_ROSTER_IDS = 10_000
MAX_ROSTER_NAME_LENGTH = 100


class RosterStudent(TypedDict):
    student_id: str
    name: str


class RosterError(ValueError):
    def __init__(self, errors: list[dict[str, str]]) -> None:
        super().__init__(ROSTER_VALIDATION_FAILED)
        self.errors = errors


def validate_roster_name(name: str) -> str:
    value = name.strip()
    errors: list[dict[str, str]] = []
    if not value:
        errors.append({"field": "name", "message": "Name must not be empty"})
    elif len(value) > MAX_ROSTER_NAME_LENGTH:
        errors.append(
            {
                "field": "name",
                "message": (
                    "Name must be at most "
                    f"{MAX_ROSTER_NAME_LENGTH} characters"
                ),
            }
        )
    if errors:
        raise RosterError(errors)
    return value


def parse_roster(csv_text: str) -> list[str]:
    errors: list[dict[str, str]] = []
    if not csv_text.strip():
        raise RosterError(
            [{"field": "csv_text", "message": "CSV must not be empty"}]
        )
    if len(csv_text) > MAX_ROSTER_CHARS:
        raise RosterError(
            [{"field": "csv_text", "message": "CSV is too large"}]
        )
    try:
        rows = list(csv.reader(io.StringIO(csv_text.lstrip("\ufeff")), strict=True))
    except csv.Error:
        raise RosterError(
            [{"field": "csv_text", "message": "CSV could not be parsed"}]
        ) from None

    student_ids: list[str] = []
    seen: set[str] = set()
    for row_number, row in enumerate(rows, start=1):
        if not any(cell.strip() for cell in row):
            continue
        value = row[0].strip()
        if row_number == 1 and value.casefold() in ("id", "student_id"):
            continue
        if not value:
            errors.append(
                {
                    "field": "csv_text",
                    "message": f"Row {row_number}: student ID is empty",
                }
            )
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        student_ids.append(value)
        if len(student_ids) > MAX_ROSTER_IDS:
            errors.append(
                {
                    "field": "csv_text",
                    "message": f"Too many student IDs (max {MAX_ROSTER_IDS})",
                }
            )
            break

    if not student_ids and not errors:
        errors.append(
            {"field": "csv_text", "message": "CSV has no student IDs"}
        )
    if errors:
        raise RosterError(errors)
    return student_ids


def _header_name(value: str) -> str:
    return "".join(
        character for character in value.casefold() if character.isalnum()
    )


def parse_roster_students(csv_text: str) -> list[RosterStudent]:
    """Parse ID-only or ID/name CSV, accepting recognized optional headers."""
    errors: list[dict[str, str]] = []
    if not csv_text.strip():
        raise RosterError(
            [{"field": "csv_text", "message": "CSV must not be empty"}]
        )
    try:
        byte_count = len(csv_text.encode("utf-8"))
    except UnicodeEncodeError:
        byte_count = MAX_ROSTER_BYTES + 1
    if byte_count > MAX_ROSTER_BYTES:
        raise RosterError(
            [{"field": "csv_text", "message": "CSV is too large (max 1 MB)"}]
        )

    reader = csv.reader(
        io.StringIO(csv_text.lstrip("\ufeff"), newline=""), strict=True
    )
    try:
        first_row = next(reader)
    except StopIteration:
        raise RosterError(
            [{"field": "csv_text", "message": "CSV must not be empty"}]
        ) from None
    except csv.Error:
        raise RosterError(
            [{"field": "csv_text", "message": "Row 1: CSV could not be parsed"}]
        ) from None

    recognized_headers = {"id", "studentid", "name"}
    header_names = [_header_name(cell.strip()) for cell in first_row]
    has_header = any(name in recognized_headers for name in header_names)
    id_column = 0
    name_column: int | None = 1
    data_rows = [(1, first_row)]

    if has_header:
        data_rows = []
        seen_headers: set[str] = set()
        id_columns: list[int] = []
        name_columns: list[int] = []
        for index, name in enumerate(header_names):
            if not name:
                errors.append(
                    {
                        "field": "csv_text",
                        "message": f"Row 1: column {index + 1} has no header",
                    }
                )
            elif name not in recognized_headers:
                errors.append(
                    {
                        "field": "csv_text",
                        "message": (
                            "Row 1: unsupported column header: "
                            f"{first_row[index].strip()}"
                        ),
                    }
                )
            elif name in seen_headers:
                errors.append(
                    {
                        "field": "csv_text",
                        "message": (
                            "Row 1: repeated column header: "
                            f"{first_row[index].strip()}"
                        ),
                    }
                )
            else:
                seen_headers.add(name)
                if name in {"id", "studentid"}:
                    id_columns.append(index)
                elif name == "name":
                    name_columns.append(index)
        if len(id_columns) > 1:
            errors.append(
                {
                    "field": "csv_text",
                    "message": "Row 1: include only one student ID column",
                }
            )
        if not id_columns:
            errors.append(
                {"field": "csv_text", "message": "Row 1: a student ID column is required"}
            )
        id_column = id_columns[0] if id_columns else 0
        name_column = name_columns[0] if name_columns else None
        if errors:
            raise RosterError(errors)

    try:
        for row_number, row in enumerate(reader, start=2):
            data_rows.append((row_number, row))
    except csv.Error:
        errors.append(
            {
                "field": "csv_text",
                "message": f"Row {reader.line_num}: CSV could not be parsed",
            }
        )

    students: list[RosterStudent] = []
    seen: set[str] = set()
    for row_number, row in data_rows:
        if not any(cell.strip() for cell in row):
            continue
        if len(row) > len(first_row) and has_header:
            errors.append(
                {
                    "field": "csv_text",
                    "message": f"Row {row_number}: too many columns",
                }
            )
            continue
        if not has_header and len(row) > 2:
            errors.append(
                {
                    "field": "csv_text",
                    "message": (
                        f"Row {row_number}: expected an ID and optional name"
                    ),
                }
            )
            continue
        if id_column >= len(row) or not row[id_column].strip():
            errors.append(
                {
                    "field": "csv_text",
                    "message": f"Row {row_number}: student ID is empty",
                }
            )
            continue
        value = row[id_column].strip()
        key = value.casefold()
        if key in seen:
            continue
        if len(students) >= MAX_ROSTER_IDS:
            errors.append(
                {
                    "field": "csv_text",
                    "message": f"Row {row_number}: too many student IDs (max {MAX_ROSTER_IDS})",
                }
            )
            continue
        seen.add(key)
        name = (
            row[name_column].strip()
            if name_column is not None and name_column < len(row)
            else ""
        )
        students.append({"student_id": value, "name": name})

    if not students and not errors:
        errors.append(
            {"field": "csv_text", "message": "CSV has no student IDs"}
        )
    if errors:
        raise RosterError(errors)
    return students
