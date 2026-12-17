import io
from pathlib import Path
from zipfile import ZipFile

import pytest
from PIL import Image
from test_images import client as client
from test_images import finished, upload

from reformat.conversions.svg_to_image import parse_svg

SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">
<rect width="8" height="16" fill="#ff0000"/><circle cx="12" cy="8" r="3" fill="#00ff00"/>
</svg>"""


def test_svg_upload_render_preview_and_download(client):
    job_id = upload(client, SVG, "mislabeled.jpg")
    job = finished(client, job_id)
    assert job["status"] == "succeeded", job
    assert job["image"]["format"] == "svg"
    response = client.get(f"/api/jobs/{job_id}/preview?large=true")
    with Image.open(io.BytesIO(response.content)) as image:
        assert image.getpixel((1, 1)) == (255, 0, 0, 255)
        assert image.getpixel((image.width - 1, 0))[3] == 0
    client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "png"})
    converted = finished(client, job_id)
    assert converted["status"] == "succeeded", converted
    with Image.open(io.BytesIO(client.get(f"/api/jobs/{job_id}/download").content)) as image:
        assert image.size == (16, 16)
    assert client.get(f"/api/jobs/{job_id}/download?original=true").content == SVG


@pytest.mark.parametrize(
    "body",
    [
        b"<script>alert(1)</script>",
        b"<foreignObject/>",
        b'<image href="file:///etc/passwd"/>',
        b'<use href="#a"/>',
        b'<style>@import "https://example.com";</style>',
        b'<path onload="alert(1)"/>',
        b'<path fill="url(https://example.com/x)"/>',
        b'<path style="fill:u\\72l(https://example.com)"/>',
        b'<g xmlns="https://evil.example"/>',
        b'<animate attributeName="x"/>',
        b'<svg width="99999" height="99999"/>',
    ],
)
def test_reject_active_external_or_unsupported_svg(body):
    with pytest.raises(ValueError):
        parse_svg(
            b'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16">' + body + b"</svg>",
            10000,
        )


@pytest.mark.parametrize(
    "data",
    [
        b'<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg>&x;</svg>',
        b'<!DOCTYPE svg><svg width="16" height="16"/>',
        b'<svg width="100000" height="100000"/>',
        b'<svg viewBox="0 0 inf 1"/>',
        b"\x1f\x8bcompressed",
    ],
)
def test_reject_xml_entities_and_bad_dimensions(data):
    with pytest.raises(ValueError):
        parse_svg(data, 10000)


def test_svg_icons_render_above_intrinsic_resolution(client, monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 16_000_000)
    response = client.post(
        "/api/images",
        content=SVG,
        headers={
            "X-Filename": "tiny.svg",
            "X-Operation": "app_icons",
        },
    )
    job_id = response.json()["id"]
    assert finished(client, job_id)["image"]["format"] == "svg"
    client.post(f"/api/jobs/{job_id}/icons", json={"platforms": ["ios"], "padding": 0})
    job = finished(client, job_id)
    assert job["status"] == "succeeded", job
    response = client.get(f"/api/jobs/{job_id}/download")
    assert "reformat-tiny-iconpack.zip" in response.headers["content-disposition"]
    with ZipFile(io.BytesIO(response.content)) as archive:
        with Image.open(io.BytesIO(archive.read("ios/AppIcon.appiconset/icon-1024.png"))) as image:
            assert image.size == (1024, 1024)
            # True vector render: crisp boundary, rather than upscaling the 16px raster.
            assert image.getpixel((511, 100))[:3] == (255, 0, 0)
            assert image.getpixel((512, 100))[:3] == (255, 255, 255)


def test_raster_trace_has_real_svg_and_private_preview(client):
    job_id = upload(client)
    finished(client, job_id)
    client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "svg"})
    job = finished(client, job_id)
    assert job["status"] == "succeeded", job
    preview = client.get(
        f"/api/jobs/{job_id}/preview?converted=true&generation={job['generation']}"
    )
    with Image.open(io.BytesIO(preview.content)) as image:
        assert image.getpixel((0, 0))[:3] == (255, 0, 0)
    result = client.get(f"/api/jobs/{job_id}/download")
    assert result.headers["content-type"] == "image/svg+xml"
    assert result.headers["content-disposition"].startswith("attachment;")
    _, width, height = parse_svg(result.content, 10000)
    assert (width, height) == (16, 12)
    assert b"path" in result.content
    assert not (client.app.state.storage.job_dir(job_id) / "outputs/preview.png").exists()


def test_brand_icon_svg_is_supported():
    path = Path(__file__).resolve().parents[2] / "design/branding/reformat-icon.svg"
    if not path.exists():
        pytest.skip("Design master is not present in this checkout")
    _, width, height = parse_svg(path.read_bytes(), 16_000_000)
    assert (width, height) == (1024, 1024)
