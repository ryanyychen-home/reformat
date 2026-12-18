"""Exercise a real worker inside the exact Linux image (no pytest dependency required)."""

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

from PIL import Image
from pillow_heif import register_heif_opener


def main():
    register_heif_opener()
    temporary = tempfile.TemporaryDirectory(dir=os.environ.get("REFORMAT_DATA_DIR"))
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "reformat.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "18080",
        ],
        env=os.environ
        | {
            "REFORMAT_SECURE_COOKIES": "false",
            "REFORMAT_DATA_DIR": temporary.name,
            "REFORMAT_METRICS_ENABLED": "true",
            "REFORMAT_METRICS_HOST": "127.0.0.1",
            "REFORMAT_METRICS_PORT": "19091",
        },
    )
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def request(path, data=None, content_type="application/json", operation="image_to_image"):
        with opener.open(
            urllib.request.Request(
                "http://127.0.0.1:18080/api" + path,
                data=data,
                headers={"Content-Type": content_type, "X-Operation": operation},
            ),
            timeout=10,
        ) as response:
            body = response.read()
            return json.loads(body) if "json" in response.headers.get("Content-Type", "") else body

    def wait(job_id):
        for _ in range(100):
            job = request(f"/jobs/{job_id}")
            if job["status"] not in ("queued", "running"):
                assert job["status"] == "succeeded", job
                return
            time.sleep(0.25)
        raise AssertionError("Worker did not finish")

    try:
        for _ in range(100):
            try:
                request("/health")
                break
            except (OSError, urllib.error.URLError):
                time.sleep(0.1)
        request("/session", b"")
        buffer = io.BytesIO()
        with Image.new("RGB", (32, 32), "blue") as image:
            image.save(buffer, "PNG")
        job_id = request("/images", buffer.getvalue(), "application/octet-stream")["id"]
        wait(job_id)
        formats = request("/capabilities")["operations"][0]["outputs"]
        assert set(formats) == {"jpg", "png", "webp", "avif", "heic", "tiff", "bmp", "svg"}
        formats = [target for target in formats if target != "svg"]
        for target in formats:
            options = json.dumps({"output_format": target, "quality": 85}).encode()
            request(f"/jobs/{job_id}/estimate", options)
            for _ in range(100):
                estimate = request(f"/jobs/{job_id}")["estimate"]
                if estimate["status"] != "queued":
                    break
                time.sleep(0.25)
            assert estimate["status"] == "ready", estimate
            request(f"/jobs/{job_id}/convert", options)
            wait(job_id)
            output = request(f"/jobs/{job_id}/download")
            with Image.open(io.BytesIO(output)) as image:
                image.load()
                assert image.size == (32, 32)
            # The client can receive the final bytes before the server finishes cleanup.
            for _ in range(30):
                if request(f"/jobs/{job_id}")["output"] is None:
                    break
                time.sleep(0.1)
            else:
                raise AssertionError("Downloaded output was not cleaned up")
        request(f"/jobs/{job_id}/convert", b'{"output_format":"svg"}')
        wait(job_id)
        job = request(f"/jobs/{job_id}")
        with Image.open(
            io.BytesIO(
                request(f"/jobs/{job_id}/preview?converted=true&generation={job['generation']}")
            )
        ) as preview:
            preview.load()
        assert b"<" in request(f"/jobs/{job_id}/download")
        svg = (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
            b'<rect width="32" height="32" fill="red"/></svg>'
        )
        svg_id = request("/images", svg, "application/octet-stream")["id"]
        wait(svg_id)
        request(f"/jobs/{svg_id}/convert", b'{"output_format":"png"}')
        wait(svg_id)
        with Image.open(io.BytesIO(request(f"/jobs/{svg_id}/download"))) as image:
            assert image.size == (32, 32)
        icon_id = request("/images", buffer.getvalue(), "application/octet-stream", "app_icons")[
            "id"
        ]
        wait(icon_id)
        request(f"/jobs/{icon_id}/icons", b'{"platforms":["web","ios","android"]}')
        wait(icon_id)
        from zipfile import ZipFile

        with ZipFile(io.BytesIO(request(f"/jobs/{icon_id}/download"))) as bundle:
            assert "web/favicon.ico" in bundle.namelist()
            assert "ios/AppIcon.appiconset/icon-1024.png" in bundle.namelist()
            assert "android/res/mipmap-xxxhdpi/ic_launcher.png" in bundle.namelist()
        with urllib.request.urlopen("http://127.0.0.1:19091/metrics", timeout=10) as response:
            metrics = response.read().decode()
            assert "reformat_job_attempts_total" in metrics
            assert "reformat_metrics_collection_success 1.0" in metrics
            assert job_id not in metrics and icon_id not in metrics
        try:
            urllib.request.urlopen("http://127.0.0.1:18080/metrics", timeout=10)
        except urllib.error.HTTPError as error:
            assert error.code == 404
        else:
            raise AssertionError("Metrics must not be exposed on the public app listener")
        print(
            "Upload → estimate → seven raster codecs → SVG tracing/rendering "
            "→ icon pack → download passed"
        )
    finally:
        process.terminate()
        process.wait(timeout=10)
        temporary.cleanup()


if __name__ == "__main__":
    main()
