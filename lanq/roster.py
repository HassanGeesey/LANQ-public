import csv
import io

ROSTER_VALIDATION_FAILED = "Roster validation failed"
MAX_ROSTER_CHARS = 1_000_000
MAX_ROSTER_IDS = 10_000


class RosterError(ValueError):
    def __init__(self, errors: list[dict[str, str]]) -> None:
        super().__init__(ROSTER_VALIDATION_FAILED)
        self.errors = errors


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
