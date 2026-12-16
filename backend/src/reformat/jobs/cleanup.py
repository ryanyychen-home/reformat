import time

from reformat.storage.database import Database
from reformat.storage.files import JobStorage


def cleanup(db: Database, storage: JobStorage, *, active_ids: set[str] | None = None):
    now = time.time()
    with db.connect() as connection:
        rows = connection.execute(
            """SELECT jobs.id FROM jobs JOIN sessions ON jobs.owner_hash=sessions.token_hash
               WHERE (jobs.expires_at<=? OR sessions.expires_at<=?)
                 AND jobs.status NOT IN ('queued','running')""",
            (now, now),
        ).fetchall()
        # Delete files before metadata so a failed disk operation can be retried.
        for row in rows:
            if row[0] in (active_ids or set()):
                continue
            storage.delete(row[0])
            connection.execute("DELETE FROM jobs WHERE id=?", (row[0],))
        connection.execute(
            "DELETE FROM sessions WHERE expires_at<=? AND token_hash NOT IN "
            "(SELECT owner_hash FROM jobs)",
            (now,),
        )

    downloads = storage.root.parent / "downloads"
    if downloads.exists():
        for file in downloads.iterdir():
            if file.stat().st_mtime <= now - 3600:
                file.unlink(missing_ok=True)

    # Reconcile directories left behind by a crash before metadata was committed.
    with db.connect() as connection:
        known = {row[0] for row in connection.execute("SELECT id FROM jobs")}
    for directory in storage.root.iterdir():
        if (
            directory.is_dir()
            and directory.name not in known
            and directory.stat().st_mtime < now - 3600
        ):
            try:
                storage.delete(directory.name)
            except ValueError:
                continue
