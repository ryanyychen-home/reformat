import io
import threading
import time
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from reformat.config import Settings
from reformat.conversions.codecs import supported_outputs
from reformat.conversions.image_to_image import convert_file
from reformat.jobs.process import ProcessRunner
from reformat.main import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(
        Settings(
            data_dir=tmp_path,
            frontend_dir=tmp_path / "absent",
            secure_cookies=False,
            max_requests_per_minute=10000,
        )
    )
    with TestClient(app) as client:
        client.post("/api/session")
        yield client


def pixels(format="PNG", mode="RGB", color="red", **options):
    buffer = io.BytesIO()
    with Image.new(mode, (16, 12), color) as image:
        image.save(buffer, format=format, **options)
    return buffer.getvalue()


def upload(client, content=None, name="photo.png"):
    response = client.post(
        "/api/images",
        content=content if content is not None else pixels(),
        headers={"X-Filename": name},
    )
    assert response.status_code == 202, response.text
    return response.json()["id"]


def finished(client, job_id):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200, response.text
        job = response.json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.04)
    pytest.fail("Worker did not finish before test deadline")


@pytest.mark.parametrize("target", ["jpg", "png", "webp", "avif", "heic", "tiff", "bmp"])
def test_real_conversion_and_download(client, target):
    if target not in supported_outputs():
        pytest.skip(f"Runtime cannot encode {target}")
    job_id = upload(client, name="misleading.not-an-image")
    inspected = finished(client, job_id)
    assert inspected["status"] == "succeeded", inspected
    assert inspected["image"]["format"] == "png"
    assert target in inspected["image"]["outputs"]
    response = client.post(f"/api/jobs/{job_id}/convert", json={"output_format": target})
    assert response.status_code == 202, response.text
    result = finished(client, job_id)
    assert result["status"] == "succeeded", result
    assert result["output"]["size"] > 0
    download = client.get(f"/api/jobs/{job_id}/download")
    assert download.status_code == 200
    assert "attachment" in download.headers["content-disposition"]
    assert download.headers["x-content-type-options"] == "nosniff"
    with Image.open(io.BytesIO(download.content)) as converted:
        converted.load()
        assert converted.size == (16, 12)
    assert list((client.app.state.settings.data_dir / "downloads").iterdir()) == []
    after = client.get(f"/api/jobs/{job_id}").json()
    assert after["output"] is None
    assert after["downloaded_at"] is not None
    assert (client.app.state.storage.job_dir(job_id) / "uploads/source").exists()
    assert list((client.app.state.storage.job_dir(job_id) / "outputs").iterdir()) == []


def test_invalid_and_animated_inputs(client):
    invalid = upload(client, b"<svg><script>bad()</script></svg>", "looks-safe.jpg")
    valid = upload(client)
    assert finished(client, invalid)["status"] == "failed"
    assert finished(client, valid)["status"] == "succeeded"
    buffer = io.BytesIO()
    with Image.new("RGB", (16, 12), "red") as first, Image.new("RGB", (16, 12), "blue") as second:
        first.save(buffer, format="PNG", save_all=True, append_images=[second])
    animated = finished(client, upload(client, buffer.getvalue()))
    assert animated["status"] == "failed"
    assert "multi-page" in animated["error"]


def test_download_and_conversion_ownership(client):
    job_id = upload(client)
    finished(client, job_id)
    original = dict(client.cookies)
    client.cookies.clear()
    assert client.post("/api/images", content=pixels()).status_code == 401
    client.post("/api/session")
    assert client.get(f"/api/jobs/{job_id}/download").status_code == 404
    assert (
        client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "jpg"}).status_code == 404
    )
    assert client.post("/api/downloads", json={"job_ids": [job_id]}).status_code == 404
    assert client.post(f"/api/jobs/{job_id}/retry").status_code == 404
    client.cookies.update(original)


def test_zip_with_mixed_inputs_and_duplicate_names(client):
    ids = [upload(client, pixels("PNG"), "same.png"), upload(client, pixels("JPEG"), "same.png")]
    for job_id in ids:
        assert finished(client, job_id)["status"] == "succeeded"
        assert (
            client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "png"}).status_code
            == 202
        )
    for job_id in ids:
        assert finished(client, job_id)["output"]
    response = client.post("/api/downloads", json={"job_ids": ids})
    assert response.status_code == 200
    assert all(client.get(f"/api/jobs/{job_id}").json()["output"] is None for job_id in ids)
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == ["01-same.png", "02-same.png"]
        for name in archive.namelist():
            with Image.open(io.BytesIO(archive.read(name))) as image:
                assert image.size == (16, 12)


def test_upload_limits_and_cross_origin(client):
    settings = client.app.state.settings
    settings.max_upload_bytes = 10
    assert client.post("/api/images", content=b"x" * 11).status_code == 413
    assert client.post("/api/images", content=iter([b"123456", b"78901"])).status_code == 413
    assert client.post("/api/images", content=b"").status_code == 400
    assert client.get("/api/jobs").json()["jobs"] == []
    assert list(client.app.state.storage.root.iterdir()) == []
    assert (
        client.post(
            "/api/images", content=b"x", headers={"Origin": "https://evil.example"}
        ).status_code
        == 403
    )
    settings.max_uploads_per_minute = 1
    assert client.post("/api/images", content=b"x").status_code == 429


def test_pixel_limit_and_unsupported_output(client):
    client.app.state.settings.max_decoded_pixels = 100
    job = finished(client, upload(client))
    assert job["status"] == "failed"
    assert "pixel" in job["error"]
    client.app.state.settings.max_decoded_pixels = 1000
    job_id = upload(client)
    finished(client, job_id)
    assert (
        client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "pdf"}).status_code == 422
    )
    assert (
        client.post(
            f"/api/jobs/{job_id}/convert", json={"output_format": "jpg", "quality": 0}
        ).status_code
        == 422
    )


def test_orientation_transparency_and_metadata(tmp_path, monkeypatch):
    # convert_file normally runs in a child; restore its Pillow limit in this direct test.
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", Image.MAX_IMAGE_PIXELS)
    (tmp_path / "uploads").mkdir()
    (tmp_path / "outputs").mkdir()
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "private metadata"
    (tmp_path / "uploads/source").write_bytes(pixels(mode="RGBA", color=(0, 0, 0, 0), exif=exif))
    result = convert_file(
        tmp_path,
        {"output_format": "jpg", "quality": 90},
        {"max_decoded_pixels": 1000, "max_output_bytes": 10000},
        ["jpg"],
    )
    with Image.open(tmp_path / "outputs" / result["output"]["filename"]) as image:
        assert image.size == (12, 16)
        assert image.getpixel((0, 0)) == (255, 255, 255)
        assert not image.getexif()


def test_output_limit(client):
    job_id = upload(client)
    finished(client, job_id)
    client.app.state.settings.max_output_bytes = 100
    client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "bmp"})
    job = finished(client, job_id)
    assert job["status"] == "failed", job
    assert not job["output"]
    assert list((client.app.state.storage.job_dir(job_id) / "outputs").iterdir()) == []


def test_capacity_and_cancel_queued(client):
    # Hold the dispatch lock only for quick synchronous metadata setup.
    client.app.state.settings.max_session_jobs = 1
    job_id = upload(client)
    assert client.post("/api/images", content=pixels()).status_code == 429
    finished(client, job_id)
    with client.app.state.service.lock:
        client.app.state.db.update(job_id, status="queued")
        client.app.state.service.cancel(job_id)
    assert client.get(f"/api/jobs/{job_id}").json()["status"] == "cancelled"
    assert client.post(f"/api/jobs/{job_id}/retry").status_code == 202
    assert finished(client, job_id)["status"] == "succeeded"


def do_nothing():
    pass


def test_runner_bounds_children():
    runner = ProcessRunner(1)
    cancel = threading.Event()
    try:
        futures = [runner.submit(do_nothing, timeout=5, cancel=cancel) for _ in range(2)]
        assert all(future.result(timeout=10) == "succeeded" for future in futures)
    finally:
        runner.close()


@pytest.mark.parametrize("source", ["JPEG", "WEBP", "AVIF", "HEIF", "TIFF", "BMP"])
def test_supported_input_detection(client, source):
    from reformat.conversions.codecs import DETECTED

    if DETECTED[source] not in supported_outputs():
        pytest.skip(f"No fixture encoder for {source}")
    job_id = upload(client, pixels(source), "wrong-extension.png")
    inspected = finished(client, job_id)
    assert inspected["status"] == "succeeded", inspected
    assert inspected["image"]["format"] == DETECTED[source]
    client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "png"})
    assert finished(client, job_id)["status"] == "succeeded"


def test_json_body_limit(client):
    response = client.post(
        "/api/downloads", content=b" " * 65537, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413


def test_expired_active_job_waits_for_worker_before_cleanup(client):
    from reformat.jobs.cleanup import cleanup

    job_id = upload(client)
    finished(client, job_id)
    service = client.app.state.service
    with service.lock:
        with service.db.connect() as connection:
            connection.execute("UPDATE jobs SET expires_at=? WHERE id=?", (time.time() - 1, job_id))
        cleanup(service.db, service.storage, active_ids={job_id})
        assert service.storage.job_dir(job_id).exists()
        cleanup(service.db, service.storage)
        assert not service.storage.job_dir(job_id).exists()
    assert client.get(f"/api/jobs/{job_id}/download").status_code == 404


def test_disk_and_session_quotas(client):
    settings = client.app.state.settings
    settings.max_session_bytes = 1
    assert client.post("/api/images", content=pixels()).status_code == 429
    settings.max_session_bytes = 400 * 1024 * 1024
    settings.min_free_disk_bytes = 10**18
    assert client.post("/api/images", content=pixels()).status_code == 507
    assert client.get("/api/jobs").json() == {"jobs": []}


def converted_job(client):
    job_id = upload(client)
    finished(client, job_id)
    client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "png"})
    assert finished(client, job_id)["output"]
    return job_id


def snapshot_response(client, job_id):
    from starlette.requests import Request

    from reformat.api.images import snapshot
    from reformat.storage.database import token_hash

    scope = {
        "type": "http",
        "method": "GET",
        "path": f"/api/jobs/{job_id}/download",
        "headers": [],
        "app": client.app,
        "asgi": {"spec_version": "2.4"},
    }
    response = snapshot(
        Request(scope), token_hash(client.cookies["reformat_session"]), [job_id], False
    )
    return scope, response


def send_response(scope, response, *, interrupt=False):
    import asyncio

    from reformat.api.downloads import DownloadCompletionMiddleware

    async def send(message):
        if interrupt and message["type"] == "http.response.body":
            raise OSError("Simulated client disconnect")

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    asyncio.run(DownloadCompletionMiddleware(response)(scope, receive, send))


def test_interrupted_download_keeps_output(client):
    job_id = converted_job(client)
    scope, response = snapshot_response(client, job_id)
    with pytest.raises(OSError, match="disconnect"):
        send_response(scope, response, interrupt=True)
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["output"] and job["downloaded_at"] is None
    assert list((client.app.state.settings.data_dir / "downloads").iterdir()) == []


def test_old_download_cannot_delete_new_conversion(client):
    job_id = converted_job(client)
    scope, response = snapshot_response(client, job_id)
    client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "png"})
    newer = finished(client, job_id)
    send_response(scope, response)
    after = client.get(f"/api/jobs/{job_id}").json()
    assert after["generation"] == newer["generation"]
    assert after["output"] and after["downloaded_at"] is None


def test_range_is_full_download_and_head_does_not_consume(client):
    job_id = converted_job(client)
    assert client.head(f"/api/jobs/{job_id}/download").status_code == 405
    assert client.get(f"/api/jobs/{job_id}").json()["output"]
    response = client.get(f"/api/jobs/{job_id}/download", headers={"Range": "bytes=0-10"})
    assert response.status_code == 200
    assert len(response.content) > 11
    assert response.headers["accept-ranges"] == "none"
    assert client.get(f"/api/jobs/{job_id}").json()["output"] is None


def test_data_directory_has_one_application_owner(client):
    settings = client.app.state.settings
    with pytest.raises(RuntimeError, match="already has an application owner"):
        with TestClient(create_app(settings)):
            pass
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/capabilities").json()["retention_seconds"] == 3600


def test_preview_is_private_and_survives_output_download(client):
    job_id = converted_job(client)
    response = client.get(f"/api/jobs/{job_id}/preview")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "no-store"
    with Image.open(io.BytesIO(response.content)) as thumbnail:
        thumbnail.load()
        assert max(thumbnail.size) <= 192
        assert thumbnail.format == "JPEG"
        assert not thumbnail.getexif()
    assert client.get(f"/api/jobs/{job_id}/download").status_code == 200
    assert client.get(f"/api/jobs/{job_id}").json()["output"] is None
    assert client.get(f"/api/jobs/{job_id}/preview").content == response.content
    original = dict(client.cookies)
    client.cookies.clear()
    assert client.get(f"/api/jobs/{job_id}/preview").status_code == 401
    client.post("/api/session")
    assert client.get(f"/api/jobs/{job_id}/preview").status_code == 404
    client.cookies.update(original)
    assert client.delete(f"/api/jobs/{job_id}").status_code == 204
    assert client.get(f"/api/jobs/{job_id}/preview").status_code == 404


def test_backfill_preview_preserves_completed_output(client):
    job_id = converted_job(client)
    before = client.get(f"/api/jobs/{job_id}").json()
    service = client.app.state.service
    with service.lock:
        (service.storage.job_dir(job_id) / "preview.jpg").unlink()
        image = before["image"] | {"preview_available": False}
        service.db.update(job_id, status="succeeded", image=image)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        after = client.get(f"/api/jobs/{job_id}").json()
        if after["image"]["preview_available"]:
            break
        time.sleep(0.05)
    assert after["image"]["preview_available"]
    assert after["output"] == before["output"]
    assert after["generation"] == before["generation"]
    assert client.get(f"/api/jobs/{job_id}/preview").status_code == 200


def test_preview_survives_application_restart(tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        frontend_dir=tmp_path / "absent",
        secure_cookies=False,
        max_requests_per_minute=10000,
    )
    with TestClient(create_app(settings)) as first:
        first.post("/api/session")
        job_id = upload(first)
        assert finished(first, job_id)["image"]["preview_available"]
        thumbnail = first.get(f"/api/jobs/{job_id}/preview").content
        cookies = dict(first.cookies)
    with TestClient(create_app(settings)) as refreshed:
        refreshed.cookies.update(cookies)
        assert refreshed.get(f"/api/jobs/{job_id}").json()["image"]["preview_available"]
        assert refreshed.get(f"/api/jobs/{job_id}/preview").content == thumbnail
        with refreshed.app.state.db.connect() as connection:
            connection.execute("UPDATE jobs SET expires_at=? WHERE id=?", (time.time() - 1, job_id))
        assert refreshed.get(f"/api/jobs/{job_id}/preview").status_code == 404


def test_missing_preview_is_repaired_even_with_stale_available_flag(client):
    job_id = converted_job(client)
    service = client.app.state.service
    path = service.storage.job_dir(job_id) / "preview.jpg"
    with service.lock:
        path.unlink()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if path.is_file() and client.get(f"/api/jobs/{job_id}/preview").status_code == 200:
            break
        time.sleep(0.05)
    assert path.is_file()
    assert client.get(f"/api/jobs/{job_id}").json()["output"]


def wait_estimate(client, job_id):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job.get("estimate", {}).get("status") != "queued":
            return job["estimate"]
        time.sleep(0.04)
    pytest.fail("Estimate did not finish")


@pytest.mark.parametrize("target", ["jpg", "png", "webp", "avif", "heic", "tiff", "bmp"])
def test_sample_size_uses_real_codec_without_touching_output(client, target):
    if target not in supported_outputs():
        pytest.skip(f"Runtime cannot encode {target}")
    job_id = converted_job(client)
    before = client.get(f"/api/jobs/{job_id}").json()
    options = {"output_format": target, "quality": 60}
    assert client.post(f"/api/jobs/{job_id}/estimate", json=options).status_code == 200
    estimate = wait_estimate(client, job_id)
    assert estimate["status"] == "ready"
    assert estimate["size"] > 0
    assert estimate["approximate"] is False  # Small image encoded at original resolution.
    after = client.get(f"/api/jobs/{job_id}").json()
    assert after["output"] == before["output"]
    assert after["options"] == before["options"]
    assert after["generation"] == before["generation"]
    assert after["status"] == before["status"]
    client.post(f"/api/jobs/{job_id}/convert", json=options)
    assert finished(client, job_id)["output"]["size"] == estimate["size"]


def test_large_estimate_is_approximate_and_cached(client):
    with Image.new("RGB", (1024, 768), "red") as image:
        content = io.BytesIO()
        image.save(content, "PNG")
    job_id = upload(client, content.getvalue())
    finished(client, job_id)
    options = {"output_format": "jpg", "quality": 75}
    client.post(f"/api/jobs/{job_id}/estimate", json=options)
    estimate = wait_estimate(client, job_id)
    assert estimate["status"] == "ready" and estimate["approximate"]
    service = client.app.state.service
    # Change settings, then returning to an earlier setting must hit the cache.
    with service.lock:
        job = service.db.get_job(job_id, service.owner(job_id))
        service.db.update(job_id, status=job.status, estimate=None)
    response = client.post(f"/api/jobs/{job_id}/estimate", json=options).json()
    assert response["estimate"] == estimate
    assert job_id not in service.estimate_pending


def test_estimate_ownership_and_validation(client):
    job_id = upload(client)
    finished(client, job_id)
    assert (
        client.post(f"/api/jobs/{job_id}/estimate", json={"output_format": "svg"}).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/jobs/{job_id}/estimate", json={"output_format": "jpg", "quality": 101}
        ).status_code
        == 422
    )
    client.cookies.clear()
    assert (
        client.post(f"/api/jobs/{job_id}/estimate", json={"output_format": "jpg"}).status_code
        == 401
    )
    client.post("/api/session")
    assert (
        client.post(f"/api/jobs/{job_id}/estimate", json={"output_format": "jpg"}).status_code
        == 404
    )


def test_conversion_preempts_estimate(client, monkeypatch):
    import reformat.jobs.service as module

    job_id = upload(client)
    finished(client, job_id)
    runner = module.run_process
    started = threading.Event()
    stopped = threading.Event()

    def slow_estimate(target, *, timeout, cancel):
        if target.args[-1] is True:
            started.set()
            assert cancel.wait(5), "Conversion failed to preempt the estimate"
            stopped.set()
            return "cancelled"
        return runner(target, timeout=timeout, cancel=cancel)

    monkeypatch.setattr(module, "run_process", slow_estimate)
    client.post(f"/api/jobs/{job_id}/estimate", json={"output_format": "jpg"})
    assert started.wait(5)
    assert (
        client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "png"}).status_code == 202
    )
    result = finished(client, job_id)
    assert stopped.is_set() and result["output"]
    assert result["options"]["output_format"] == "png"


def test_failed_estimate_does_not_fail_conversion(client):
    job_id = upload(client)
    finished(client, job_id)
    client.app.state.settings.max_output_bytes = 10
    client.post(f"/api/jobs/{job_id}/estimate", json={"output_format": "png"})
    assert wait_estimate(client, job_id)["status"] == "unavailable"
    assert client.get(f"/api/jobs/{job_id}").json()["status"] == "succeeded"
    client.app.state.settings.max_output_bytes = 1024 * 1024
    client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "png"})
    assert finished(client, job_id)["output"]


def test_delete_preempts_size_estimate(client, monkeypatch):
    import reformat.jobs.service as module

    job_id = upload(client)
    finished(client, job_id)
    started = threading.Event()

    def slow_estimate(target, *, timeout, cancel):
        started.set()
        assert cancel.wait(5)
        return "cancelled"

    monkeypatch.setattr(module, "run_process", slow_estimate)
    client.post(f"/api/jobs/{job_id}/estimate", json={"output_format": "jpg"})
    assert started.wait(5)
    assert client.delete(f"/api/jobs/{job_id}").status_code == 204
    assert not client.app.state.storage.job_dir(job_id).exists()
    assert job_id not in client.app.state.service.estimate_pending


def test_newer_estimate_supersedes_running_settings(client, monkeypatch):
    import reformat.jobs.service as module

    job_id = upload(client)
    finished(client, job_id)
    started = threading.Event()
    runner = module.run_process

    def slow_first(target, *, timeout, cancel):
        if target.args[-1] is True and target.args[1]["quality"] == 20:
            started.set()
            assert cancel.wait(5)
            return "cancelled"
        return runner(target, timeout=timeout, cancel=cancel)

    monkeypatch.setattr(module, "run_process", slow_first)
    client.post(f"/api/jobs/{job_id}/estimate", json={"output_format": "jpg", "quality": 20})
    assert started.wait(5)
    client.post(f"/api/jobs/{job_id}/estimate", json={"output_format": "jpg", "quality": 90})
    estimate = wait_estimate(client, job_id)
    assert estimate["status"] == "ready"
    assert estimate["options"]["quality"] == 90


def test_converted_preview_shows_encoded_pixels_and_is_generation_bound(client):
    job_id = upload(client, pixels(mode="RGBA", color=(0, 0, 0, 0)))
    finished(client, job_id)
    assert client.get(f"/api/jobs/{job_id}/preview?converted=true&generation=0").status_code == 404
    client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "jpg", "quality": 30})
    job = finished(client, job_id)
    assert job["output"]["preview_available"]
    path = f"/api/jobs/{job_id}/preview?converted=true&generation={job['generation']}"
    preview = client.get(path)
    assert preview.status_code == 200
    assert client.get(path + "0").status_code == 404
    with Image.open(io.BytesIO(preview.content)) as image:
        assert image.getpixel((0, 0)) == (255, 255, 255, 255)
        assert not image.getexif()
    # Enlarging either preview must not consume the output.
    assert client.get(f"/api/jobs/{job_id}/preview?large=true").status_code == 200
    assert client.get(f"/api/jobs/{job_id}").json()["output"]
    client.cookies.clear()
    assert client.get(path).status_code == 401
    client.post("/api/session")
    assert client.get(path).status_code == 404


def test_original_download_is_exact_repeatable_and_preserves_metadata(client):
    exif = Image.Exif()
    exif[270] = "retained original metadata"
    content = pixels(exif=exif)
    job_id = upload(client, content)
    finished(client, job_id)
    before = client.get(f"/api/jobs/{job_id}").json()
    for _ in range(2):
        response = client.get(f"/api/jobs/{job_id}/download?original=true")
        assert response.status_code == 200
        assert response.content == content
    assert client.get(f"/api/jobs/{job_id}").json() == before
    assert (
        client.post(
            f"/api/jobs/{job_id}/convert",
            json={
                "output_format": "png",
                "preserve_original": True,
            },
        ).json()
        == before
    )
    assert (
        client.post(
            f"/api/jobs/{job_id}/convert",
            json={
                "output_format": "jpg",
                "preserve_original": True,
            },
        ).status_code
        == 422
    )
    client.cookies.clear()
    assert client.get(f"/api/jobs/{job_id}/download?original=true").status_code == 401
    client.post("/api/session")
    assert client.get(f"/api/jobs/{job_id}/download?original=true").status_code == 404


def test_zip_mixes_original_and_converted_and_only_consumes_result(client):
    content = pixels()
    original = upload(client, content, "original.png")
    finished(client, original)
    converted = converted_job(client)
    response = client.post(
        "/api/downloads",
        json={
            "job_ids": [original, converted],
            "original_ids": [original],
        },
    )
    assert response.status_code == 200
    assert "reformat-images-png.zip" in response.headers["content-disposition"]
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.read("01-original.png") == content
    assert client.get(f"/api/jobs/{original}/download?original=true").content == content
    assert client.get(f"/api/jobs/{converted}").json()["output"] is None
    assert (
        client.get(f"/api/jobs/{converted}/preview?converted=true&generation=1").status_code == 404
    )
    assert (
        client.post(
            "/api/downloads",
            json={
                "job_ids": [original],
                "original_ids": [converted],
            },
        ).status_code
        == 422
    )
