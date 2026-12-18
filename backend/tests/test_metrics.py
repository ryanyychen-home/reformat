import time
from unittest.mock import Mock

import pytest
from prometheus_client import generate_latest
from prometheus_client.parser import text_string_to_metric_families
from test_images import client as client
from test_images import converted_job, finished, pixels, send_response, snapshot_response, upload

from reformat.config import Settings
from reformat.main import create_app


def sample(client, name, labels=None):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = client.app.state.service.metrics.registry.get_sample_value(name, labels or {})
        if result:
            return result
        time.sleep(0.01)
    return result


def test_metrics_count_valid_and_invalid_attempts_without_owner_data(client):
    private = "private-photo-name.png"
    valid = upload(client, name=private)
    finished(client, valid)
    invalid = upload(client, b"not an image", "malicious-file.bin")
    assert finished(client, invalid)["status"] == "failed"
    assert sample(client, "reformat_uploads_total", {"operation": "image_to_image"}) == 2
    assert sample(client, "reformat_upload_bytes_total") == len(pixels()) + len(b"not an image")
    for result in ("succeeded", "failed"):
        assert (
            sample(
                client,
                "reformat_job_attempts_total",
                {
                    "operation": "image_to_image",
                    "phase": "inspect",
                    "format": "none",
                    "result": result,
                },
            )
            == 1
        )
    text = generate_latest(client.app.state.service.metrics.registry).decode()
    assert sample(client, "reformat_metrics_collection_success") == 1
    assert private not in text and valid not in text and invalid not in text
    assert "malicious-file" not in text and client.cookies["reformat_session"] not in text
    assert sum(len(family.samples) for family in text_string_to_metric_families(text)) < 2000
    assert client.get("/metrics").status_code == 404
    assert client.get("/api/metrics").status_code == 404


def test_conversion_and_snapshot_transfers_are_counted_independently(client):
    job_id = converted_job(client)
    before = client.get(f"/api/jobs/{job_id}").json()
    assert (
        sample(
            client,
            "reformat_job_attempts_total",
            {
                "operation": "image_to_image",
                "phase": "convert",
                "format": "png",
                "result": "succeeded",
            },
        )
        == 1
    )
    assert (
        sample(
            client,
            "reformat_job_duration_seconds_count",
            {
                "operation": "image_to_image",
                "phase": "convert",
                "result": "succeeded",
            },
        )
        == 1
    )
    assert sample(client, "reformat_storage_bytes", {"kind": "originals"}) == before["upload_bytes"]
    assert sample(client, "reformat_storage_bytes", {"kind": "outputs"}) == before["output"]["size"]
    assert sample(client, "reformat_storage_bytes", {"kind": "previews"}) > 0
    scope, response = snapshot_response(client, job_id)
    with pytest.raises(OSError):
        send_response(scope, response, interrupt=True)
    assert client.get(f"/api/jobs/{job_id}/download").status_code == 200
    for result in ("completed", "interrupted"):
        assert sample(client, "reformat_downloads_total", {"kind": "image", "result": result}) == 1
    assert (
        sample(client, "reformat_download_bytes_total", {"kind": "image"})
        == before["output"]["size"]
    )
    assert (
        client.app.state.service.metrics.registry.get_sample_value(
            "reformat_storage_bytes",
            {"kind": "outputs"},
        )
        == 0
    )
    assert sample(client, "reformat_cleanup_last_success_timestamp_seconds") > 0


def test_timeout_is_a_distinct_result(client, monkeypatch):
    job_id = upload(client)
    finished(client, job_id)
    monkeypatch.setattr("reformat.jobs.service.run_process", lambda *args, **kwargs: "timed_out")
    client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "png"})
    assert finished(client, job_id)["status"] == "failed"
    assert (
        sample(
            client,
            "reformat_job_attempts_total",
            {
                "operation": "image_to_image",
                "phase": "convert",
                "format": "png",
                "result": "timed_out",
            },
        )
        == 1
    )


def test_snapshot_failure_is_not_reported_as_empty_healthy_storage(client, monkeypatch):
    metrics = client.app.state.service.metrics
    monkeypatch.setattr(metrics, "stored_bytes", Mock(side_effect=OSError("unavailable")))
    values = {
        sample.name: sample.value
        for family in metrics.registry.collect()
        for sample in family.samples
    }
    assert values["reformat_metrics_collection_success"] == 0
    assert "reformat_storage_bytes" not in values


def test_exporter_has_separate_listener_and_shuts_down(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    server, thread = Mock(), Mock()
    start = Mock(return_value=(server, thread))
    monkeypatch.setattr("reformat.main.start_http_server", start)
    with TestClient(create_app(Settings(data_dir=tmp_path, metrics_enabled=True))) as client:
        assert client.get("/metrics").status_code == 404
        assert start.call_args.args == (9091,)
        assert start.call_args.kwargs["addr"] == "127.0.0.1"
        assert start.call_args.kwargs["registry"] is client.app.state.service.metrics.registry
    server.shutdown.assert_called_once()
    server.server_close.assert_called_once()
    thread.join.assert_called_once_with(5)
