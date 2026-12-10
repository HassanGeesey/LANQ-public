import csv
import io
import re
import sqlite3

from lanq.dashboard import answers_by_participant, roster_entries
from lanq.polling import tally_for_run
from lanq.qna import submissions_for_run
from lanq.sessions import snapshot_of


def _slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug or "session"


def export_filename(session: sqlite3.Row) -> str:
    title = str(snapshot_of(session)["title"])
    return f"session-{int(session['id'])}-{_slugify(title)}.csv"


def poll_csv_text(conn: sqlite3.Connection, session: sqlite3.Row) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Question", "Option", "Votes"])
    for question in tally_for_run(conn, session):
        for option in question["options"]:
            writer.writerow(
                [question["text"], option["text"], option["count"]]
            )
    return buffer.getvalue()


def qna_csv_text(conn: sqlite3.Connection, session: sqlite3.Row) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Device", "Name", "Question", "Submitted"])
    for submission in submissions_for_run(conn, int(session["id"])):
        writer.writerow(
            [
                submission["device_reference"],
                submission["name"] or "",
                submission["text"],
                submission["submitted_at"],
            ]
        )
    return buffer.getvalue()


def csv_text(conn: sqlite3.Connection, session: sqlite3.Row) -> str:
    if str(session["type"]) == "poll":
        return poll_csv_text(conn, session)
    if str(session["type"]) == "qna":
        return qna_csv_text(conn, session)
    snapshot = snapshot_of(session)
    questions = snapshot["questions"]
    answers = answers_by_participant(conn, int(session["id"]))
    roster = roster_entries(conn, session, answers)
    chosen_by_question = {
        participant_id: dict(saved)
        for participant_id, saved in answers.items()
    }

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    header = ["ID", "Name", "Score", "Submitted"]
    header += [str(question["text"]) for question in questions]
    writer.writerow(header)

    for entry in roster:
        if entry["status"] == "left":
            continue
        chosen = chosen_by_question.get(int(entry["id"]), {})
        row = [
            str(entry["student_id"]),
            str(entry["name"]),
            entry["score"] if entry["score"] is not None else "",
            str(entry["submitted_at"]) if entry["submitted_at"] is not None else "",
        ]
        for question in questions:
            canonical_index = chosen.get(int(question["id"]))
            options = [str(option) for option in question["options"]]
            if canonical_index is not None and 0 <= canonical_index < len(options):
                row.append(options[canonical_index])
            else:
                row.append("")
        writer.writerow(row)
    return buffer.getvalue()