"""Probe real encoder/decoder support in this runtime, never infer it from an extension."""

import io
from functools import lru_cache

from PIL import Image
from pillow_heif import register_heif_opener

FORMATS = {
    "jpg": ("JPEG", "image/jpeg"),
    "png": ("PNG", "image/png"),
    "webp": ("WEBP", "image/webp"),
    "avif": ("AVIF", "image/avif"),
    "heic": ("HEIF", "image/heic"),
    "tiff": ("TIFF", "image/tiff"),
    "bmp": ("BMP", "image/bmp"),
}
DETECTED = {value[0]: key for key, value in FORMATS.items()}


@lru_cache(maxsize=1)
def supported_outputs() -> tuple[str, ...]:
    register_heif_opener()
    Image.init()
    supported = []
    for name, (codec, _) in FORMATS.items():
        try:
            buffer = io.BytesIO()
            with Image.new("RGB", (16, 16), "white") as image:
                image.save(buffer, format=codec)
            buffer.seek(0)
            with Image.open(buffer, formats=[codec]) as image:
                image.load()
            supported.append(name)
        except Exception:
            # A registered plugin does not guarantee an available encoder.
            continue
    return tuple(supported)


def supported_inputs() -> list[str]:
    register_heif_opener()
    Image.init()
    return [name for name, (codec, _) in FORMATS.items() if codec in Image.OPEN] + ["heif"]
