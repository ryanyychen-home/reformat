"""Still-image inspection and re-encoding. Executed only in a supervised child process."""

import io
import json
import logging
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


def write_preview(original: Image.Image, directory: Path):
    """A bounded, metadata-free thumbnail of the retained original, independent of outputs."""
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
    with Image.open(directory / "uploads" / "source", formats=list(DETECTED)) as original:
        if original.width * original.height > limits["max_decoded_pixels"]:
            raise ValueError("Image exceeds the decoded-pixel limit")
        if getattr(original, "n_frames", 1) != 1:
            raise ValueError("Animated and multi-page images are not supported yet")
        detected = DETECTED.get(original.format)
        if not detected:
            raise ValueError("Unsupported image format")
        original.load()  # Validate the complete pixel stream, not just its header.
        write_preview(original, directory)
        info = {
            "preview_available": True,
            "transparent_preview_available": True,
            "format": detected,
            "width": original.width,
            "height": original.height,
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
            return {
                "image": info,
                "output": {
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
