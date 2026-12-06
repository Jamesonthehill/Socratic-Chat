"""Platform persistence, migrations, and cross-worker attempt serialization."""
from contextlib import contextmanager
from pathlib import Path

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app import db


@contextmanager
def connection():
    with db.get_connection(row_factory=dict_row) as conn:
        yield conn


def migrate():
    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(716340001)")
        conn.execute("CREATE TABLE IF NOT EXISTS migrations_platform (name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ DEFAULT now())")
        for path in sorted((Path(__file__).parent / "migrations").glob("*.sql")):
            if not conn.execute("SELECT 1 FROM migrations_platform WHERE name = %s", (path.name,)).fetchone():
                conn.execute(path.read_text())
                conn.execute("INSERT INTO migrations_platform(name) VALUES (%s)", (path.name,))


def save_attempt(conn, attempt):
    saved = conn.execute("""UPDATE assignment_attempts_platform SET status=%s, engine_state=%s, messages=%s,
        result=%s, processed_requests=%s, updated_at=now(),
        completed_at=CASE WHEN %s='completed' THEN coalesce(completed_at, now()) ELSE NULL END
        WHERE id=%s RETURNING completed_at""", (attempt["status"], Jsonb(attempt["engine_state"]), Jsonb(attempt["messages"]),
        Jsonb(attempt["result"]), Jsonb(attempt["processed_requests"]), attempt["status"], attempt["id"])).fetchone()
    if saved is not None:
        attempt["completed_at"] = saved["completed_at"]


def sharing_preference(conn, student_id, *, lock=False):
    query = """SELECT allowed, recorded_at, notice_version, notice
        FROM socratic_sharing_preferences_platform WHERE student_id=%s"""
    return conn.execute(query + (" FOR UPDATE" if lock else ""), (student_id,)).fetchone()


def save_sharing_preference(conn, student_id, *, allowed, notice_version, notice):
    return conn.execute("""INSERT INTO socratic_sharing_preferences_platform
        (student_id, allowed, notice_version, notice) VALUES (%s, %s, %s, %s)
        ON CONFLICT (student_id) DO UPDATE SET allowed=EXCLUDED.allowed, recorded_at=now(),
            notice_version=EXCLUDED.notice_version, notice=EXCLUDED.notice
        RETURNING allowed, recorded_at, notice_version, notice""",
        (student_id, allowed, notice_version, notice)).fetchone()


@contextmanager
def locked_attempt(assignment_id, student_id):
    # A transaction-scoped lock works across workers, including first-time starts.
    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{assignment_id}:{student_id}",))
        attempt = conn.execute("SELECT * FROM assignment_attempts_platform WHERE assignment_id=%s AND student_id=%s FOR UPDATE",
                               (assignment_id, student_id)).fetchone()
        yield conn, attempt
