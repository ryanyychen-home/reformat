"""Generate platform icon assets from decoded pixels; one bounded ZIP per job."""

import io
import json
import math
from zipfile import ZIP_STORED, ZipFile

from PIL import Image, ImageOps

PRESETS = [
    {
        "id": "web",
        "title": "Web / PWA",
        "description": "Favicons, Apple touch icon, PWA and maskable icons",
        "sizes": [16, 32, 48, 180, 192, 512],
    },
    {
        "id": "ios",
        "title": "iOS / iPadOS",
        "description": "PNG AppIcon asset catalog and 1024 px App Store image",
        "sizes": [20, 29, 40, 58, 60, 76, 80, 87, 120, 152, 167, 180, 1024],
    },
    {
        "id": "android",
        "title": "Android",
        "description": "Launcher densities, adaptive layers and 512 px Play icon",
        "sizes": [48, 72, 96, 108, 144, 162, 192, 216, 324, 432, 512],
    },
]


def square(source, size, fit, padding, background=None):
    canvas = Image.new("RGBA", (size, size), background or (0, 0, 0, 0))
    inset = round(size * padding / 100)
    edge = max(1, size - inset * 2)
    if fit == "cover":
        art = ImageOps.fit(source, (edge, edge), method=Image.Resampling.LANCZOS)
    else:
        art = ImageOps.contain(source, (edge, edge), method=Image.Resampling.LANCZOS)
    try:
        canvas.alpha_composite(art, ((size - art.width) // 2, (size - art.height) // 2))
    finally:
        art.close()
    if background:
        opaque = canvas.convert("RGB")
        canvas.close()
        return opaque
    return canvas


def create_bundle(original, directory, options, limits, info):
    from .image_to_image import LimitedWriter

    platforms = set(options["platforms"])
    transparent = options["background"] == "transparent"
    opaque_background = "#ffffff" if transparent else options["background"]
    destination = directory / "outputs" / "converted.zip"
    with ImageOps.exif_transpose(original) as oriented, oriented.convert("RGBA") as source:
        with (
            destination.open("w+b") as output,
            ZipFile(
                LimitedWriter(output, limits["max_output_bytes"]), "w", compression=ZIP_STORED
            ) as archive,
        ):

            def text(name, value):
                archive.writestr(name, value)

            def png(name, size, *, opaque=False, safe=None):
                # Put the entire square artwork inside the platform's circular safe zone.
                with square(source, size, options["fit"], options["padding"]) as base:
                    if safe is not None:
                        edge = max(1, math.floor(size * safe / math.sqrt(2)))
                        with base.resize((edge, edge), Image.Resampling.LANCZOS) as art:
                            rendered = Image.new(
                                "RGBA",
                                (size, size),
                                opaque_background if opaque else (0, 0, 0, 0),
                            )
                            rendered.alpha_composite(art, ((size - edge) // 2, (size - edge) // 2))
                    else:
                        rendered = base.copy()
                try:
                    if opaque:
                        with Image.new("RGBA", rendered.size, opaque_background) as backdrop:
                            backdrop.alpha_composite(rendered)
                            flattened = backdrop.convert("RGB")
                        rendered.close()
                        rendered = flattened
                    rendered.info.clear()
                    with io.BytesIO() as buffer:
                        rendered.save(buffer, "PNG")
                        archive.writestr(name, buffer.getvalue())
                finally:
                    rendered.close()

            if "web" in platforms:
                for size in (16, 32, 48, 192, 512):
                    png(f"web/icon-{size}.png", size)
                png("web/apple-touch-icon.png", 180, opaque=True)
                for size in (192, 512):
                    png(f"web/icon-maskable-{size}.png", size, opaque=True, safe=0.8)
                with (
                    square(source, 48, options["fit"], options["padding"]) as icon,
                    io.BytesIO() as buffer,
                ):
                    icon.save(buffer, "ICO", sizes=[(16, 16), (32, 32), (48, 48)])
                    archive.writestr("web/favicon.ico", buffer.getvalue())
                manifest = {
                    "name": "Your app",
                    "short_name": "Your app",
                    "start_url": "/",
                    "display": "standalone",
                    "background_color": opaque_background,
                    "theme_color": opaque_background,
                    "icons": [],
                }
                for size in (192, 512):
                    for purpose in ("any", "maskable"):
                        suffix = f"maskable-{size}" if purpose == "maskable" else str(size)
                        manifest["icons"].append(
                            {
                                "src": f"icon-{suffix}.png",
                                "sizes": f"{size}x{size}",
                                "type": "image/png",
                                "purpose": purpose,
                            }
                        )
                text("web/site.webmanifest", json.dumps(manifest, indent=2))
                text(
                    "web/head.html",
                    (
                        "<!-- Copy files to your site root; edit the manifest. -->\n"
                        '<link rel="icon" href="/favicon.ico" sizes="16x16 32x32 48x48">\n'
                        '<link rel="icon" type="image/png" href="/icon-32.png" '
                        'sizes="32x32">\n<link '
                        'rel="apple-touch-icon" href="/apple-touch-icon.png">\n'
                        '<link rel="manifest" '
                        'href="/site.webmanifest">\n'
                    ),
                )
            if "ios" in platforms:
                entries = []
                for idiom, points, scales in [
                    ("iphone", 20, (2, 3)),
                    ("iphone", 29, (2, 3)),
                    ("iphone", 40, (2, 3)),
                    ("iphone", 60, (2, 3)),
                    ("ipad", 20, (1, 2)),
                    ("ipad", 29, (1, 2)),
                    ("ipad", 40, (1, 2)),
                    ("ipad", 76, (1, 2)),
                    ("ipad", 83.5, (2,)),
                    ("ios-marketing", 1024, (1,)),
                ]:
                    for scale in scales:
                        size = round(points * scale)
                        entries.append(
                            {
                                "idiom": idiom,
                                "size": f"{points}x{points}",
                                "scale": f"{scale}x",
                                "filename": f"icon-{size}.png",
                            }
                        )
                for size in sorted(
                    {
                        round(float(entry["size"].split("x")[0]) * int(entry["scale"][0]))
                        for entry in entries
                    }
                ):
                    png(f"ios/AppIcon.appiconset/icon-{size}.png", size, opaque=True)
                text(
                    "ios/AppIcon.appiconset/Contents.json",
                    json.dumps(
                        {"images": entries, "info": {"author": "xcode", "version": 1}}, indent=2
                    ),
                )
            if "android" in platforms:
                for density, size, layer in [
                    ("mdpi", 48, 108),
                    ("hdpi", 72, 162),
                    ("xhdpi", 96, 216),
                    ("xxhdpi", 144, 324),
                    ("xxxhdpi", 192, 432),
                ]:
                    png(
                        f"android/res/mipmap-{density}/ic_launcher.png",
                        size,
                        opaque=not transparent,
                    )
                    png(
                        f"android/res/mipmap-{density}/ic_launcher_foreground.png",
                        layer,
                        safe=66 / 108,
                    )
                text(
                    "android/res/values/ic_launcher_background.xml",
                    '<resources><color name="ic_launcher_background">'
                    f"{'#00000000' if transparent else options['background']}"
                    "</color></resources>\n",
                )
                text(
                    "android/res/mipmap-anydpi-v26/ic_launcher.xml",
                    (
                        '<?xml version="1.0" encoding="utf-8"?>\n<adaptive-icon '
                        'xmlns:android="http://schemas.android.com/apk/res/android"><background '
                        'android:drawable="@color/ic_launcher_background"/><foreground '
                        'android:drawable="@mipmap/ic_launcher_foreground"/></adaptive-icon>\n'
                    ),
                )
                png("android/play-store-512.png", 512, opaque=True)
            text(
                "README.txt",
                (
                    "Generated by re.fmt\n\nWeb: copy web/* to your site root and edit "
                    "site.webmanifest and head.html. Maskable icons use an opaque background and "
                    "inset artwork within the circular safe zone.\n\niOS: import AppIcon.appiconset"
                    " into Assets.xcassets. These are classic opaque PNG assets without pre-"
                    "rounded corners. Modern Xcode can generate sizes from the 1024px icon. This "
                    "pack does not create Icon Composer layers or dark/tinted appearances.\n\n"
                    "Android: merge res/ into app/src/main/res and set "
                    'android:icon="@mipmap/ic_launcher" on your application. Adaptive foreground '
                    "art is inset into the safe zone; background uses your selected color. Review"
                    " the result in Android Studio. With No background selected, transparency is "
                    "preserved in launcher icons; iOS, store, Apple touch, and maskable assets "
                    "use white. Monochrome/themed artwork is not generated "
                    "automatically. Upload play-store-512.png separately to Play Console.\n\nAll "
                    "icons are rendered from the original, with orientation corrected and source "
                    "metadata removed. Upscaling cannot add image detail. Review small sizes for "
                    "legibility.\n"
                ),
            )
    return {
        "image": info,
        "output": {
            "filename": "converted.zip",
            "media_type": "application/zip",
            "size": destination.stat().st_size,
        },
    }
