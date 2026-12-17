"""Still-image inspection and re-encoding. Executed only in a supervised child process."""

import io
import json
import logging
import math
import os
import sys
import warnings
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import options as heif_options
from pillow_heif import register_heif_opener

from .codecs import DETECTED, FORMATS, encoding_options

logger = logging.getLogger(__name__)


class LimitedWriter:
    """Check high-water size before writes, including seek-based encoders such as TIFF."""

    def __init__(self, file, limit: int):
        self.file = file
        self.limit = limit

    def write(self, data):
        if self.file.tell() + len(data) > self.limit:
            raise ValueError("Output exceeds the configured size limit")
        return self.file.write(data)

    def __getattr__(self, name):
        if name == "fileno":
            # Pillow must not bypass write() using a file descriptor.
            raise AttributeError(name)
        return getattr(self.file, name)


def write_large_preview(image: Image.Image, destination: Path):
    """Bounded browser-compatible rendering; never expose uploaded bytes inline."""
    temporary = destination.with_suffix(".tmp")
    with ImageOps.exif_transpose(image) as oriented:
        oriented.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        with oriented.convert("RGBA") as rgba, temporary.open("w+b") as file:
            rgba.info.clear()
            rgba.save(LimitedWriter(file, 5 * 1024 * 1024), format="PNG")
    os.replace(temporary, destination)


def write_preview(original: Image.Image, directory: Path):
    """A bounded, metadata-free thumbnail of the retained original, independent of outputs."""
    if not (directory / "preview-large.png").exists():
        write_large_preview(original, directory / "preview-large.png")
    destination = directory / "preview.jpg"
    alpha_destination = directory / "preview-alpha.png"
    if destination.exists() and alpha_destination.exists():
        return
    if not alpha_destination.exists():
        with ImageOps.exif_transpose(original) as thumbnail:
            thumbnail.thumbnail((256, 256), Image.Resampling.LANCZOS)
            with (
                thumbnail.convert("RGBA") as rgba,
                (directory / "preview-alpha.tmp").open("w+b") as file,
            ):
                rgba.info.clear()
                rgba.save(LimitedWriter(file, 384 * 1024), format="PNG")
        os.replace(directory / "preview-alpha.tmp", alpha_destination)
    if destination.exists():
        return
    temporary = directory / "preview.tmp"
    with ImageOps.exif_transpose(original) as thumbnail:
        thumbnail.thumbnail((192, 192), Image.Resampling.LANCZOS)
        with (
            thumbnail.convert("RGBA") as rgba,
            Image.new("RGBA", thumbnail.size, "white") as canvas,
        ):
            canvas.alpha_composite(rgba)
            with canvas.convert("RGB") as rgb, temporary.open("w+b") as file:
                rgb.info.clear()
                rgb.save(LimitedWriter(file, 128 * 1024), format="JPEG", quality=75)
    os.replace(temporary, destination)


def convert_file(
    directory: Path, options: dict, limits: dict, outputs: list[str], *, estimate=False
) -> dict:
    heif_options.DECODE_THREADS = 1
    register_heif_opener()
    Image.MAX_IMAGE_PIXELS = limits["max_decoded_pixels"]
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    source = directory / "uploads" / "source"
    detected_svg = False
    svg_data = None
    try:
        opened = Image.open(source, formats=list(DETECTED))
    except UnidentifiedImageError:
        from .svg_to_image import MAX_SVG_BYTES, parse_svg, render_svg

        with source.open("rb") as file:
            svg_data, width, height = parse_svg(
                file.read(MAX_SVG_BYTES + 1), limits["max_decoded_pixels"]
            )
        # Icon assets render at their maximum required resolution, even for tiny SVGs.
        preview_edge = min(1024, math.isqrt(limits["max_decoded_pixels"]))
        scale = (
            preview_edge / max(width, height)
            if not options or options.get("output_format") == "zip"
            else 1
        )
        opened = render_svg(svg_data, max(1, round(width * scale)), max(1, round(height * scale)))
        detected_svg = True
    with opened as original:
        if original.width * original.height > limits["max_decoded_pixels"]:
            raise ValueError("Image exceeds the decoded-pixel limit")
        if getattr(original, "n_frames", 1) != 1:
            raise ValueError("Animated and multi-page images are not supported yet")
        detected = "svg" if detected_svg else DETECTED.get(original.format)
        if not detected:
            raise ValueError("Unsupported image format")
        original.load()  # Validate the complete pixel stream, not just its header.
        write_preview(original, directory)
        info = {
            "preview_available": True,
            "transparent_preview_available": True,
            "format": detected,
            "width": width if detected_svg else original.width,
            "height": height if detected_svg else original.height,
            "outputs": outputs,
        }
        if not options:
            return {"image": info}
        target = options["output_format"]
        if target == "zip" and not estimate:
            from .app_icons import create_bundle

            return create_bundle(original, directory, options, limits, info)
        if target not in outputs:
            raise ValueError("Output codec is unavailable in this runtime")
        if target == "svg":
            if estimate:
                raise ValueError("Trace size is available after conversion")
            if detected_svg:
                raise ValueError("SVG input is already vector artwork")
            import vtracer

            from .svg_to_image import MAX_SVG_BYTES, parse_svg, render_svg

            with ImageOps.exif_transpose(original) as oriented:
                oriented.thumbnail((768, 768), Image.Resampling.LANCZOS)
                with oriented.convert("RGBA") as rgba:
                    config = vtracer.Config(max_colors=32, color_precision=6, optimize=1)
                    svg = config.convert_pixels(rgba.tobytes(), rgba.width, rgba.height).encode()
            if len(svg) > min(limits["max_output_bytes"], MAX_SVG_BYTES):
                raise ValueError("Traced SVG exceeds the output size limit")
            sanitized, trace_width, trace_height = parse_svg(svg, limits["max_decoded_pixels"])
            with render_svg(sanitized, trace_width, trace_height) as rendered:
                write_large_preview(rendered, directory / "outputs" / "preview.png")
            destination = directory / "outputs" / "converted.svg"
            destination.write_bytes(sanitized)
            return {
                "image": info,
                "output": {
                    "filename": destination.name,
                    "media_type": "image/svg+xml",
                    "size": destination.stat().st_size,
                    "preview_available": True,
                },
            }
        # Apply orientation before stripping metadata. Normalize to 8-bit RGB(A).
        with ImageOps.exif_transpose(original) as oriented:
            image = oriented.convert("RGBA")
        try:
            full_pixels = image.width * image.height
            if estimate:
                image.thumbnail((512, 512), Image.Resampling.LANCZOS)
            if target in ("jpg", "bmp"):
                background = Image.new("RGBA", image.size, "white")
                background.alpha_composite(image)
                flattened = background.convert("RGB")
                background.close()
                image.close()
                image = flattened
            image.info.clear()
            destination = directory / "outputs" / f"converted.{target}"
            kwargs = encoding_options(target, options["quality"])
            if estimate:
                with io.BytesIO() as sample:
                    image.save(
                        LimitedWriter(sample, min(limits["max_output_bytes"], 4 * 1024 * 1024)),
                        format=FORMATS[target][0],
                        **kwargs,
                    )
                    ratio = full_pixels / (image.width * image.height)
                    return {
                        "size": round(len(sample.getvalue()) * ratio),
                        "approximate": ratio != 1,
                    }
            with destination.open("w+b") as file:
                image.save(
                    LimitedWriter(file, limits["max_output_bytes"]),
                    format=FORMATS[target][0],
                    **kwargs,
                )
            # Decode the saved result so compression artifacts appear in the preview.
            with Image.open(destination) as encoded:
                encoded.load()
                write_large_preview(encoded, directory / "outputs" / "preview.png")
            return {
                "image": info,
                "output": {
                    "preview_available": True,
                    "filename": destination.name,
                    "media_type": FORMATS[target][1],
                    "size": destination.stat().st_size,
                },
            }
        finally:
            image.close()


def worker(directory: str, options: dict, limits: dict, outputs: list[str], estimate=False):
    root = Path(directory)
    # Linux container hard limits supplement pixel/output checks and process timeout.
    import resource

    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_FSIZE, (limits["max_output_bytes"],) * 2)
    cpu = limits["max_runtime_seconds"] + 2
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    if sys.platform == "linux":
        memory = limits["worker_memory_mb"] * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    try:
        result = convert_file(root, options, limits, outputs, estimate=estimate)
    except (UnidentifiedImageError, OSError, SyntaxError):
        result = {"error": "Invalid, damaged, or unsupported still image"}
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        result = {"error": "Image exceeds the decoded-pixel limit"}
    except MemoryError:
        result = {"error": "Image exceeds the worker memory limit"}
    except ValueError as error:
        result = {"error": str(error)}
    except Exception:
        logger.exception("Image worker failed")
        result = {"error": "Image conversion failed"}
    name = "estimate-result" if estimate else "result"
    temporary = root / f"{name}.tmp"
    temporary.write_text(json.dumps(result))
    os.replace(temporary, root / f"{name}.json")
