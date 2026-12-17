import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reformat.config import Settings
from reformat.jobs.cleanup import cleanup
from reformat.main import create_app
from reformat.storage.database import token_hash


@pytest.fixture
def app(tmp_path):
    return create_app(
        Settings(
            data_dir=tmp_path,
            frontend_dir=tmp_path / "absent",
            secure_cookies=False,
            cleanup_interval_seconds=3600,
        )
    )


def seed(app, client, status="succeeded", expires_at=None):
    client.post("/api/session")
    job_id = str(uuid4())
    with app.state.db.connect() as connection:
        connection.execute(
            "INSERT INTO jobs VALUES (?,?,?,?,?,?,?)",
            (
                job_id,
                token_hash(client.cookies["reformat_session"]),
                "image_to_image",
                status,
                time.time(),
                expires_at or time.time() + 3600,
                None,
            ),
        )
    app.state.storage.create(job_id)
    return job_id


def test_capabilities_are_honest(app):
    with TestClient(app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        capabilities = client.get("/api/capabilities").json()
        assert capabilities["uploads_enabled"]
        assert len(capabilities["operations"]) == 7
        assert {item["id"] for item in capabilities["operations"] if item["available"]} == {
            "image_to_image",
            "heic_to_image",
            "app_icons",
            "svg_to_image",
        }
        assert client.get("/api/jobs").status_code == 401
        client.post("/api/session")
        assert client.get("/api/jobs").json() == {"jobs": []}


def test_sessions_persist_across_restart(app):
    with TestClient(app) as client:
        job_id = seed(app, client)
        cookies = dict(client.cookies)
    with TestClient(app) as client:
        client.cookies.update(cookies)
        assert client.get("/api/jobs").json()["jobs"][0]["id"] == job_id
        client.post("/api/session")
        assert client.cookies["reformat_session"] == cookies["reformat_session"]


def test_ownership_and_delete(app):
    with TestClient(app) as client:
        job_id = seed(app, client)
        original = dict(client.cookies)
        client.cookies.clear()
        client.post("/api/session")
        assert client.get("/api/jobs").json() == {"jobs": []}
        for suffix in ("", "/download"):
            assert client.get(f"/api/jobs/{job_id}{suffix}").status_code == 404
        assert client.delete(f"/api/jobs/{job_id}").status_code == 404
        client.cookies.update(original)
        assert client.delete(f"/api/jobs/{job_id}").status_code == 204
        assert not app.state.storage.job_dir(job_id).exists()


def test_restart_marks_unfinished_jobs_interrupted(app):
    with TestClient(app) as client:
        job_id = seed(app, client, status="running")
        app.state.db.initialize()
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["status"] == "interrupted"


def test_expiration_removes_files_and_metadata(app):
    with TestClient(app) as client:
        job_id = seed(app, client, expires_at=time.time() - 10)
        assert client.get(f"/api/jobs/{job_id}").status_code == 404
        cleanup(app.state.db, app.state.storage)
        assert not app.state.storage.job_dir(job_id).exists()
        with app.state.db.connect() as connection:
            assert connection.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0


def test_settings_reject_invalid_limits():
    with pytest.raises(ValidationError):
        Settings(max_workers=0)


def test_storage_rejects_paths(app):
    with TestClient(app):
        with pytest.raises(ValueError):
            app.state.storage.job_dir("../../etc")
