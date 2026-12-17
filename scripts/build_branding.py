"""Regenerate the site's fixed Coastal icon assets through re.fmt's icon pipeline."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from reformat.conversions.image_to_image import convert_file

ROOT = Path(__file__).resolve().parents[1]


def main():
    master = (ROOT / "design/branding/reformat-icon.svg").read_bytes()
    destination = ROOT / "frontend/public/icons"
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="reformat-brand-") as temporary:
        directory = Path(temporary)
        (directory / "uploads").mkdir()
        (directory / "outputs").mkdir()
        (directory / "uploads/source").write_bytes(master)
        result = convert_file(
            directory,
            {
                "output_format": "zip",
                "platforms": ["web"],
                "fit": "contain",
                "padding": 0,
                "background": "#e5edf8",
            },
            {"max_decoded_pixels": 16_000_000, "max_output_bytes": 20 * 1024 * 1024},
            [],
        )
        with ZipFile(directory / "outputs" / result["output"]["filename"]) as archive:
            for name in archive.namelist():
                if name.startswith("web/") and name.endswith((".png", ".ico")):
                    (destination / Path(name).name).write_bytes(archive.read(name))
            manifest = json.loads(archive.read("web/site.webmanifest"))
    manifest.update(
        name="re.fmt",
        short_name="re.fmt",
        description="Image conversion and app icon tools",
        start_url="/",
        scope="/",
        background_color="#e5edf8",
        theme_color="#e5edf8",
    )
    (destination / "site.webmanifest").write_text(json.dumps(manifest, indent=2) + "\n")
    (destination / "icon.svg").write_bytes(master)


if __name__ == "__main__":
    main()
