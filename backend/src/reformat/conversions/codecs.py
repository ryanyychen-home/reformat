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


def encoding_options(target: str, quality: int | None = None) -> dict:
    options = (
        {"quality": quality}
        if quality is not None and target in ("jpg", "webp", "avif", "heic")
        else {}
    )
    if target == "avif":
        options["max_threads"] = 1
    elif target == "heic":
        # pillow-heif ignores Pillow's AVIF max_threads option. Bound x265 itself.
        options["enc_params"] = {"x265:pools": "none", "x265:frame-threads": "1"}
    return options


@lru_cache(maxsize=1)
def supported_outputs() -> tuple[str, ...]:
    register_heif_opener()
    Image.init()
    supported = []
    for name, (codec, _) in FORMATS.items():
        try:
            buffer = io.BytesIO()
            with Image.new("RGB", (16, 16), "white") as image:
                image.save(buffer, format=codec, **encoding_options(name))
            buffer.seek(0)
            with Image.open(buffer, formats=[codec]) as image:
                image.load()
            supported.append(name)
        except Exception:
            # A registered plugin does not guarantee an available encoder.
            continue
    try:
        import vtracer

        svg = vtracer.convert_pixels(bytes([255, 0, 0, 255]) * 256, 16, 16)
        if "<svg" in svg:
            supported.append("svg")
    except Exception:
        pass
    return tuple(supported)


def supported_inputs() -> list[str]:
    register_heif_opener()
    Image.init()
    return [name for name, (codec, _) in FORMATS.items() if codec in Image.OPEN] + ["heif", "svg"]
