"""Run with the backend virtualenv, from the repository root."""

import json
from pathlib import Path

from reformat.main import create_app

Path("backend/openapi.json").write_text(json.dumps(create_app().openapi(), indent=2) + "\n")
