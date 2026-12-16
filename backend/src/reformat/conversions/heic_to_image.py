"""HEIC/HEIF shares the validated still-image pipeline through pillow-heif."""

from .image_to_image import convert_file

__all__ = ["convert_file"]
