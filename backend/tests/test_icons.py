import io
import json
import time
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from reformat.config import Settings
from reformat.conversions.app_icons import square
from reformat.main import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(
        Settings(
            data_dir=tmp_path,
            frontend_dir=tmp_path / "none",
            secure_cookies=False,
            max_requests_per_minute=10000,
        )
    )
    with TestClient(app) as client:
        client.post("/api/session")
        yield client


def wait(client, job_id):
    for _ in range(300):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    pytest.fail("Icon worker did not finish")


def upload(client):
    stream = io.BytesIO()
    with Image.new("RGBA", (80, 40), (240, 100, 20, 128)) as image:
        exif = Image.Exif()
        exif[0x010E] = "private-source-data"
        image.save(stream, "PNG", exif=exif)
    response = client.post(
        "/api/images",
        content=stream.getvalue(),
        headers={"X-Operation": "app_icons", "X-Filename": "logo.png"},
    )
    assert response.status_code == 202
    job_id = response.json()["id"]
    assert wait(client, job_id)["status"] == "succeeded"
    return job_id


@pytest.mark.parametrize("platforms", [["web"], ["ios"], ["android"], ["web", "ios", "android"]])
def test_platform_pack_contents_sizes_and_cleanup(client, platforms):
    job_id = upload(client)
    options = {"platforms": platforms, "background": "#123456", "padding": 0}
    response = client.post(f"/api/jobs/{job_id}/icons", json=options)
    assert response.status_code == 202, response.text
    result = wait(client, job_id)
    assert result["status"] == "succeeded", result
    assert result["output"]["media_type"] == "application/zip"
    artifact = client.get(f"/api/jobs/{job_id}/download")
    assert artifact.status_code == 200
    with ZipFile(io.BytesIO(artifact.content)) as bundle:
        names = bundle.namelist()
        assert set(name.split("/")[0] for name in names) == set(platforms) | {"README.txt"}
        assert len(names) == len(set(names))
        assert all(not name.startswith("/") and ".." not in name for name in names)
        for name in names:
            if name.endswith(".png"):
                with Image.open(io.BytesIO(bundle.read(name))) as image:
                    image.load()
                    assert image.format == "PNG" and image.width == image.height
                    assert "exif" not in image.info
                    if (
                        name.startswith("ios/")
                        or "maskable" in name
                        or "apple-touch" in name
                        or "play-store" in name
                        or name.endswith("ic_launcher.png")
                    ):
                        assert image.mode == "RGB"
                        assert image.getpixel((0, 0)) == (18, 52, 86)
            elif name.endswith(".xml"):
                ET.fromstring(bundle.read(name))
        if "web" in platforms:
            manifest = json.loads(bundle.read("web/site.webmanifest"))
            for entry in manifest["icons"]:
                assert "web/" + entry["src"] in names
            with Image.open(io.BytesIO(bundle.read("web/favicon.ico"))) as ico:
                assert ico.ico.sizes() == {(16, 16), (32, 32), (48, 48)}
            with Image.open(io.BytesIO(bundle.read("web/icon-192.png"))) as regular:
                assert regular.mode == "RGBA" and regular.getpixel((0, 0))[3] == 0
        if "ios" in platforms:
            catalog = json.loads(bundle.read("ios/AppIcon.appiconset/Contents.json"))
            for entry in catalog["images"]:
                path = "ios/AppIcon.appiconset/" + entry["filename"]
                with Image.open(io.BytesIO(bundle.read(path))) as image:
                    expected = round(float(entry["size"].split("x")[0]) * int(entry["scale"][0]))
                    assert image.size == (expected, expected)
        if "android" in platforms:
            for density, size in [
                ("mdpi", 48),
                ("hdpi", 72),
                ("xhdpi", 96),
                ("xxhdpi", 144),
                ("xxxhdpi", 192),
            ]:
                with Image.open(
                    io.BytesIO(bundle.read(f"android/res/mipmap-{density}/ic_launcher.png"))
                ) as image:
                    assert image.size == (size, size)
            with Image.open(
                io.BytesIO(bundle.read("android/res/mipmap-xxxhdpi/ic_launcher_foreground.png"))
            ) as image:
                assert image.size == (432, 432) and image.getpixel((0, 0))[3] == 0
    assert client.get(f"/api/jobs/{job_id}").json()["output"] is None
    assert client.get(f"/api/jobs/{job_id}/preview").status_code == 200
    # Retained source supports regeneration with another preset.
    assert client.post(f"/api/jobs/{job_id}/icons", json={"platforms": ["web"]}).status_code == 202
    assert wait(client, job_id)["output"]


def test_no_background_preserves_alpha_and_opaque_platform_fallback(client):
    job_id = upload(client)
    response = client.post(
        f"/api/jobs/{job_id}/icons",
        json={"platforms": ["web", "ios", "android"], "background": "transparent"},
    )
    assert response.status_code == 202, response.text
    result = wait(client, job_id)
    assert result["status"] == "succeeded", result
    assert result["options"]["background"] == "transparent"
    artifact = client.get(f"/api/jobs/{job_id}/download")
    assert artifact.status_code == 200
    with ZipFile(io.BytesIO(artifact.content)) as bundle:
        for name in (
            "web/icon-192.png",
            "android/res/mipmap-mdpi/ic_launcher.png",
            "android/res/mipmap-mdpi/ic_launcher_foreground.png",
        ):
            with Image.open(io.BytesIO(bundle.read(name))) as image:
                assert image.mode == "RGBA"
                assert image.getpixel((0, 0))[3] == 0
                assert 0 < image.getpixel((image.width // 2, image.height // 2))[3] < 255
        for name in (
            "web/apple-touch-icon.png",
            "web/icon-maskable-192.png",
            "ios/AppIcon.appiconset/icon-1024.png",
            "android/play-store-512.png",
        ):
            with Image.open(io.BytesIO(bundle.read(name))) as image:
                assert image.mode == "RGB"
                assert image.getpixel((0, 0)) == (255, 255, 255)
        background = ET.fromstring(bundle.read("android/res/values/ic_launcher_background.xml"))
        assert background.find("color").text == "#00000000"
        manifest = json.loads(bundle.read("web/site.webmanifest"))
        assert manifest["background_color"] == manifest["theme_color"] == "#ffffff"


def test_icon_validation_ownership_and_output_limit(client):
    job_id = upload(client)
    for options in (
        {"platforms": []},
        {"platforms": ["windows"]},
        {"platforms": ["web"], "padding": 31},
        {"platforms": ["web"], "background": "url(evil)"},
    ):
        assert client.post(f"/api/jobs/{job_id}/icons", json=options).status_code == 422
    assert (
        client.post(f"/api/jobs/{job_id}/convert", json={"output_format": "png"}).status_code == 409
    )
    assert (
        client.post(f"/api/jobs/{job_id}/estimate", json={"output_format": "png"}).status_code
        == 409
    )
    cookies = dict(client.cookies)
    client.cookies.clear()
    client.post("/api/session")
    assert client.post(f"/api/jobs/{job_id}/icons", json={"platforms": ["web"]}).status_code == 404
    client.cookies.update(cookies)
    client.app.state.settings.max_output_bytes = 100
    client.post(f"/api/jobs/{job_id}/icons", json={"platforms": ["web"]})
    assert wait(client, job_id)["status"] == "failed"
    assert not list((client.app.state.storage.job_dir(job_id) / "outputs").iterdir())


def test_square_fit_and_crop_do_not_distort():
    with Image.new("RGBA", (80, 40), "red") as source:
        with square(source, 100, "contain", 0) as fit:
            assert fit.getpixel((50, 0))[3] == 0
            assert fit.getpixel((50, 50)) == (255, 0, 0, 255)
        with square(source, 100, "cover", 0) as crop:
            assert crop.getpixel((50, 0)) == (255, 0, 0, 255)


def test_transparent_preview_is_bounded_private_and_keeps_alpha(client):
    job_id = upload(client)
    response = client.get(f"/api/jobs/{job_id}/preview?transparent=true")
    assert response.status_code == 200 and response.headers["content-type"] == "image/png"
    assert len(response.content) <= 384 * 1024
    with Image.open(io.BytesIO(response.content)) as preview:
        preview.load()
        assert preview.mode == "RGBA" and max(preview.size) <= 256
        assert preview.getpixel((30, 20))[3] == 128
        assert "exif" not in preview.info
    client.cookies.clear()
    client.post("/api/session")
    assert client.get(f"/api/jobs/{job_id}/preview?transparent=true").status_code == 404
