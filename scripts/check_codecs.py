"""Round-trip real pixels; run in the target container, not just on the host."""

import importlib
import io
import json
import sys

from PIL import Image
from pillow_heif import register_heif_opener
from reformat.conversions.codecs import encoding_options

register_heif_opener()
results = {}
for codec in ("JPEG", "PNG", "WEBP", "AVIF", "HEIF", "TIFF", "BMP", "ICO"):
    try:
        buffer = io.BytesIO()
        Image.new("RGB", (32, 32), (60, 120, 180)).save(
            buffer,
            format=codec,
            **encoding_options({"HEIF": "heic", "AVIF": "avif"}.get(codec, "")),
        )
        buffer.seek(0)
        with Image.open(buffer) as decoded:
            decoded.load()
            assert decoded.size == (32, 32)
        results[codec] = {"ok": True}
    except Exception as error:
        results[codec] = {"ok": False, "error": str(error)}
for name in ("cairosvg", "reportlab", "pypdfium2", "vtracer"):
    try:
        importlib.import_module(name)
        results[name] = {"ok": True}
    except Exception as error:
        results[name] = {"ok": False, "error": str(error)}
print(json.dumps(results, indent=2))
sys.exit(0 if all(result["ok"] for result in results.values()) else 1)
