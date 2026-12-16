import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from reformat.schemas import Job


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        try:
            with connection:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA foreign_keys=ON")
                yield connection
        finally:
            connection.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, expires_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    owner_hash TEXT NOT NULL REFERENCES sessions(token_hash) ON DELETE CASCADE,
                    operation TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN
                        ('queued','running','succeeded','partial','failed','cancelled','interrupted')),
                    created_at REAL NOT NULL, expires_at REAL NOT NULL, error TEXT
                );
                CREATE TABLE IF NOT EXISTS job_details (
                    job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
                    details TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS jobs_owner ON jobs(owner_hash, created_at DESC);
                CREATE INDEX IF NOT EXISTS jobs_expiry ON jobs(expires_at);
            """)
            connection.execute(
                "UPDATE jobs SET status='interrupted', error=? "
                "WHERE status IN ('queued','running')",
                ("Server restarted; retry the job to continue.",),
            )

    def session(self, token: str | None) -> float | None:
        if not token or len(token) > 256:
            return None
        with self.connect() as connection:
            row = connection.execute(
                "SELECT expires_at FROM sessions WHERE token_hash=? AND expires_at>?",
                (token_hash(token), time.time()),
            ).fetchone()
        return row[0] if row else None

    def create_session(self, token: str, expires_at: float):
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO sessions VALUES (?, ?)", (token_hash(token), expires_at)
            )

    def jobs(self, owner: str) -> list[Job]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM jobs WHERE owner_hash=? AND expires_at>? ORDER BY created_at DESC",
                (owner, time.time()),
            ).fetchall()
        return [self._job(row) for row in rows]

    def get_job(self, job_id: str, owner: str, *, include_expired=False) -> Job | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM jobs WHERE id=? AND owner_hash=? AND (expires_at>? OR ?)",
                (job_id, owner, time.time(), include_expired),
            ).fetchone()
        return self._job(row) if row else None

    def _job(self, row: sqlite3.Row) -> Job:
        with self.connect() as connection:
            details = connection.execute(
                "SELECT details FROM job_details WHERE job_id=?", (row["id"],)
            ).fetchone()
        return Job.model_validate({**dict(row), **(json.loads(details[0]) if details else {})})

    def update(self, job_id: str, *, status: str, error: str | None = None, **details):
        with self.connect() as connection:
            current = connection.execute(
                "SELECT details FROM job_details WHERE job_id=?", (job_id,)
            ).fetchone()
            value = json.loads(current[0]) if current else {}
            value.update(details)
            connection.execute(
                "UPDATE jobs SET status=?,error=? WHERE id=?", (status, error, job_id)
            )
            connection.execute(
                "INSERT INTO job_details VALUES (?,?) ON CONFLICT(job_id) "
                "DO UPDATE SET details=excluded.details",
                (job_id, json.dumps(value)),
            )
