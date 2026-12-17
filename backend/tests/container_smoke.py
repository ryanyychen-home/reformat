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
        env=os.environ | {"REFORMAT_SECURE_COOKIES": "false", "REFORMAT_DATA_DIR": temporary.name},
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
        assert set(formats) == {"jpg", "png", "webp", "avif", "heic", "tiff", "bmp"}, formats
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
        print("Container upload → estimate → all seven codecs → icon pack → download passed")
    finally:
        process.terminate()
        process.wait(timeout=10)
        temporary.cleanup()


if __name__ == "__main__":
    main()
