"""Render a bounded, self-contained subset of static SVG inside the image worker."""

import io
import math
import re
from xml.etree import ElementTree

from cairosvg.surface import PNGSurface
from defusedxml.ElementTree import fromstring
from PIL import Image

MAX_SVG_BYTES = 5 * 1024 * 1024
TAGS = {
    "svg",
    "g",
    "defs",
    "path",
    "rect",
    "circle",
    "ellipse",
    "line",
    "polyline",
    "polygon",
    "linearGradient",
    "radialGradient",
    "stop",
    "clipPath",
    "title",
    "desc",
}
ATTRS = set(
    """id version width height viewBox preserveAspectRatio x y x1 y1 x2 y2
    cx cy r rx ry fx fy fr d points transform fill fill-opacity fill-rule stroke
    stroke-width stroke-opacity stroke-linecap stroke-linejoin stroke-miterlimit
    stroke-dasharray stroke-dashoffset opacity clip-path clip-rule clipPathUnits
    gradientUnits gradientTransform spreadMethod offset stop-color stop-opacity
    color display visibility role aria-labelledby aria-describedby style""".split()
)
STYLE_ATTRS = set(
    """fill fill-opacity fill-rule stroke stroke-width stroke-opacity
    stroke-linecap stroke-linejoin stroke-miterlimit stroke-dasharray stroke-dashoffset
    opacity clip-path clip-rule stop-color stop-opacity color display visibility""".split()
)


def deny_fetch(*args, **kwargs):
    raise ValueError("SVG external resources are not supported")


def safe_value(value):
    # Escapes are unnecessary in this subset and could disguise CSS URLs/functions.
    if "\\" in value or "@" in value or "/*" in value:
        raise ValueError("Unsupported SVG style")
    for match in re.finditer(r"url\s*\((.*?)\)", value, re.I):
        if not re.fullmatch(r"#[A-Za-z_][\w.-]*", match[1].strip().strip("\"'")):
            raise ValueError("SVG external resources are not supported")
    if re.search(r"(?:expression|var)\s*\(", value, re.I):
        raise ValueError("Unsupported SVG style")


def parse_svg(data: bytes, max_pixels: int):
    if len(data) > MAX_SVG_BYTES or data.startswith(b"\x1f\x8b"):
        raise ValueError("SVG must be uncompressed and no larger than 5 MiB")
    try:
        root = fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except Exception as error:
        raise ValueError("Invalid SVG; DTDs and entities are not supported") from error
    count = 0
    stack = [(root, 0, False)]
    while stack:
        node, depth, in_resource = stack.pop()
        count += 1
        if count > 10000 or depth > 32:
            raise ValueError("SVG is too complex")
        tag = node.tag.removeprefix("{http://www.w3.org/2000/svg}")
        if tag not in TAGS or (tag == "svg" and node is not root):
            raise ValueError(f"Unsupported SVG element: {tag[:40]}")
        in_resource = in_resource or tag in {"clipPath", "linearGradient", "radialGradient"}
        for key, value in list(node.attrib.items()):
            if key not in ATTRS:
                raise ValueError(f"Unsupported SVG attribute: {key[:40]}")
            safe_value(value)
            if key == "style":
                for declaration in value.split(";"):
                    if not declaration.strip():
                        continue
                    prop, sep, setting = declaration.partition(":")
                    if not sep or prop.strip() not in STYLE_ATTRS:
                        raise ValueError("Unsupported SVG style property")
                    safe_value(setting)
                    node.set(prop.strip(), setting.strip())
                del node.attrib[key]
        # Resource definitions cannot reference other resources: no cyclic expansion.
        if in_resource and any("url" in value.lower() for value in node.attrib.values()):
            raise ValueError("Nested SVG resource references are not supported")
        stack.extend((child, depth + 1, in_resource) for child in node)
    if root.tag not in ("svg", "{http://www.w3.org/2000/svg}svg"):
        raise ValueError("Expected an SVG document")
    try:
        box = [float(v) for v in re.split(r"[\s,]+", root.get("viewBox", "").strip()) if v]
        if box and (len(box) != 4 or not all(math.isfinite(v) for v in box) or min(box[2:]) <= 0):
            raise ValueError()
        units = {
            "": 1,
            "px": 1,
            "pt": 96 / 72,
            "pc": 16,
            "in": 96,
            "cm": 96 / 2.54,
            "mm": 96 / 25.4,
            "q": 96 / 101.6,
        }

        def dimension(name, fallback):
            value = root.get(name, "")
            if not value or value.endswith("%"):
                return fallback
            match = re.fullmatch(r"\s*(\d*\.?\d+(?:[eE][+-]?\d+)?)\s*([a-z]*)\s*", value)
            if not match or match[2] not in units:
                raise ValueError()
            return float(match[1]) * units[match[2]]

        width = dimension("width", box[2] if box else 0)
        height = dimension("height", box[3] if box else 0)
        if not all(math.isfinite(v) and v > 0 for v in (width, height)):
            raise ValueError()
        width, height = math.ceil(width), math.ceil(height)
    except (ValueError, OverflowError) as error:
        raise ValueError("SVG needs valid dimensions or a viewBox") from error
    if width * height > max_pixels or max(width, height) > 16384:
        raise ValueError("Image exceeds the decoded-pixel limit")
    return ElementTree.tostring(root), width, height


def render_svg(data, width, height):
    from .image_to_image import LimitedWriter

    with io.BytesIO() as buffer:
        PNGSurface.convert(
            bytestring=data,
            write_to=LimitedWriter(buffer, 70 * 1024 * 1024),
            output_width=width,
            output_height=height,
            unsafe=False,
            url_fetcher=deny_fetch,
        )
        buffer.seek(0)
        with Image.open(buffer) as image:
            image.load()
            return image.copy()
