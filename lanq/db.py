import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admin_tokens (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quizzes (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'quiz' CHECK (type IN ('quiz', 'poll')),
    time_limit_seconds INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY,
    quiz_id INTEGER NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    text TEXT NOT NULL,
    options_json TEXT NOT NULL,
    correct_index INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_runs (
    id INTEGER PRIMARY KEY,
    type TEXT NOT NULL CHECK (type IN ('quiz', 'poll', 'qna')),
    template_id INTEGER,
    roster_id INTEGER REFERENCES rosters(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    config_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'ended')),
    started_at TEXT NOT NULL,
    ended_at TEXT
);

CREATE TABLE IF NOT EXISTS participants (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES activity_runs(id) ON DELETE CASCADE,
    student_id TEXT NOT NULL,
    name TEXT NOT NULL,
    joined_at TEXT NOT NULL,
    last_seen_at TEXT,
    submitted_at TEXT,
    shuffle_seed TEXT NOT NULL,
    question_order_json TEXT NOT NULL,
    option_orders_json TEXT NOT NULL,
    score INTEGER,
    auth_token TEXT UNIQUE,
    finalized_by TEXT
);

CREATE TABLE IF NOT EXISTS answers (
    participant_id INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL,
    chosen_index INTEGER NOT NULL,
    answered_at TEXT NOT NULL,
    PRIMARY KEY (participant_id, question_id)
);

CREATE TABLE IF NOT EXISTS poll_votes (
    run_id INTEGER NOT NULL REFERENCES activity_runs(id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL,
    option_index INTEGER NOT NULL,
    token TEXT NOT NULL,
    voted_at TEXT NOT NULL,
    PRIMARY KEY (run_id, question_id, token)
);

CREATE TABLE IF NOT EXISTS qna_submissions (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES activity_runs(id) ON DELETE CASCADE,
    device_token_hash TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    submitted_at TEXT NOT NULL,
    answered_at TEXT
);

CREATE INDEX IF NOT EXISTS qna_submissions_device
    ON qna_submissions (run_id, device_token_hash, id);

CREATE TABLE IF NOT EXISTS qna_likes (
    run_id INTEGER NOT NULL REFERENCES activity_runs(id) ON DELETE CASCADE,
    submission_id INTEGER NOT NULL REFERENCES qna_submissions(id) ON DELETE CASCADE,
    device_token_hash TEXT NOT NULL,
    liked_at TEXT NOT NULL,
    PRIMARY KEY (submission_id, device_token_hash)
);

CREATE INDEX IF NOT EXISTS qna_likes_run_device
    ON qna_likes (run_id, device_token_hash);

CREATE TABLE IF NOT EXISTS qna_blocks (
    run_id INTEGER NOT NULL REFERENCES activity_runs(id) ON DELETE CASCADE,
    device_token_hash TEXT NOT NULL,
    blocked_at TEXT NOT NULL,
    PRIMARY KEY (run_id, device_token_hash)
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    original_name TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    uploaded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rosters (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS roster_students (
    roster_id INTEGER NOT NULL REFERENCES rosters(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    student_id TEXT NOT NULL,
    student_id_key TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (roster_id, student_id_key),
    UNIQUE (roster_id, position)
);
"""


ONE_ACTIVE_RUN_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS one_active_activity_run
    ON activity_runs (status) WHERE status = 'active';
"""

LEGACY_SESSIONS_TO_ACTIVITY_RUNS = """
INSERT INTO activity_runs (
    id, type, template_id, title, config_json, status, started_at, ended_at
)
SELECT
    s.id,
    'quiz',
    s.quiz_id,
    COALESCE(json_extract(s.snapshot_json, '$.title'), 'Quiz'),
    s.snapshot_json,
    s.status,
    s.started_at,
    s.ended_at
FROM sessions s
WHERE NOT EXISTS (SELECT 1 FROM activity_runs ar WHERE ar.id = s.id);
"""

LEGACY_SESSIONS_REBUILD = """
CREATE TABLE sessions_migrated (
    id INTEGER PRIMARY KEY,
    quiz_id INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'ended')),
    started_at TEXT NOT NULL,
    ended_at TEXT
);
INSERT INTO sessions_migrated
    (id, quiz_id, snapshot_json, status, started_at, ended_at)
    SELECT id, quiz_id, snapshot_json, status, started_at, ended_at
    FROM sessions;
DROP TABLE sessions;
ALTER TABLE sessions_migrated RENAME TO sessions;
"""

PARTICIPANTS_REBUILD = """
CREATE TABLE participants_migrated (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES activity_runs(id) ON DELETE CASCADE,
    student_id TEXT NOT NULL,
    name TEXT NOT NULL,
    joined_at TEXT NOT NULL,
    last_seen_at TEXT,
    submitted_at TEXT,
    shuffle_seed TEXT NOT NULL,
    question_order_json TEXT NOT NULL,
    option_orders_json TEXT NOT NULL,
    score INTEGER,
    auth_token TEXT UNIQUE,
    finalized_by TEXT
);
INSERT INTO participants_migrated (
    id, session_id, student_id, name, joined_at, last_seen_at, submitted_at,
    shuffle_seed, question_order_json, option_orders_json, score, auth_token, finalized_by
)
SELECT
    id, session_id, student_id, name, joined_at, last_seen_at, submitted_at,
    shuffle_seed, question_order_json, option_orders_json, score, auth_token, finalized_by
FROM participants;
DROP TABLE participants;
ALTER TABLE participants_migrated RENAME TO participants;
"""


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info('{table}')").fetchall()}


def drop_sessions_quiz_reference(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, "sessions"):
        return
    foreign_keys = conn.execute("PRAGMA foreign_key_list('sessions')").fetchall()
    if not any(str(row[2]) == "quizzes" for row in foreign_keys):
        return
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript(LEGACY_SESSIONS_REBUILD)
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")


def _migrate_participants_add_finalized_by(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, "participants"):
        return
    if "finalized_by" in _columns(conn, "participants"):
        return
    conn.execute("ALTER TABLE participants ADD COLUMN finalized_by TEXT")


def _migrate_activity_runs_add_roster_id(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, "activity_runs"):
        return
    if "roster_id" in _columns(conn, "activity_runs"):
        return
    conn.execute(
        "ALTER TABLE activity_runs ADD COLUMN roster_id INTEGER "
        "REFERENCES rosters(id) ON DELETE SET NULL"
    )


def _migrate_participants_add_last_seen(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, "participants"):
        return
    if "last_seen_at" in _columns(conn, "participants"):
        return
    conn.execute("ALTER TABLE participants ADD COLUMN last_seen_at TEXT")


def _migrate_quizzes_add_type(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, "quizzes"):
        return
    if "type" in _columns(conn, "quizzes"):
        return
    conn.execute("ALTER TABLE quizzes ADD COLUMN type TEXT NOT NULL DEFAULT 'quiz'")


def _migrate_qna_submissions_add_answered(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, "qna_submissions"):
        return
    if "answered_at" in _columns(conn, "qna_submissions"):
        return
    conn.execute("ALTER TABLE qna_submissions ADD COLUMN answered_at TEXT")


def _migrate_qna_likes(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, "qna_likes"):
        return
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS qna_likes (
            run_id INTEGER NOT NULL REFERENCES activity_runs(id) ON DELETE CASCADE,
            submission_id INTEGER NOT NULL REFERENCES qna_submissions(id) ON DELETE CASCADE,
            device_token_hash TEXT NOT NULL,
            liked_at TEXT NOT NULL,
            PRIMARY KEY (submission_id, device_token_hash)
        );
        CREATE INDEX IF NOT EXISTS qna_likes_run_device
            ON qna_likes (run_id, device_token_hash);
        """
    )


def _migrate_sessions_to_activity_runs(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, "sessions"):
        return
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS activity_runs (
            id INTEGER PRIMARY KEY,
            type TEXT NOT NULL CHECK (type IN ('quiz', 'poll', 'qna')),
            template_id INTEGER,
            title TEXT NOT NULL,
            config_json TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('active', 'ended')),
            started_at TEXT NOT NULL,
            ended_at TEXT
        )
        """
    )
    conn.executescript(LEGACY_SESSIONS_TO_ACTIVITY_RUNS)
    conn.execute("DROP TABLE IF EXISTS sessions")
    conn.commit()


def _rebuild_participants_fk(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, "participants"):
        return
    foreign_keys = conn.execute("PRAGMA foreign_key_list('participants')").fetchall()
    refs = {str(row[2]) for row in foreign_keys}
    if refs == {"activity_runs"} or not refs:
        return
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript(PARTICIPANTS_REBUILD)
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        has_legacy_sessions = _table_exists(conn, "sessions")
        if has_legacy_sessions:
            # migrate old session-shaped DB before creating new schema shape
            drop_sessions_quiz_reference(conn)
            _migrate_participants_add_finalized_by(conn)
            _migrate_participants_add_last_seen(conn)
            _migrate_sessions_to_activity_runs(conn)
            _rebuild_participants_fk(conn)

        conn.executescript(SCHEMA)
        # idempotent migrations for DBs that already have new tables
        drop_sessions_quiz_reference(conn)
        _migrate_activity_runs_add_roster_id(conn)
        _migrate_quizzes_add_type(conn)
        _migrate_participants_add_finalized_by(conn)
        _migrate_participants_add_last_seen(conn)
        _migrate_qna_submissions_add_answered(conn)
        _migrate_qna_likes(conn)
        _migrate_sessions_to_activity_runs(conn)
        _rebuild_participants_fk(conn)
        conn.executescript(ONE_ACTIVE_RUN_INDEX)
        conn.execute("DROP INDEX IF EXISTS one_active_session")
        conn.commit()


@contextmanager
def connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    # FastAPI runs sync dependencies and endpoints on different threadpool threads.
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
