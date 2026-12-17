# re.fmt — Coastal identity

- `reformat-wordmark.svg`: horizontal **re.fmt** wordmark.
- `reformat-icon.svg`: **re** above **.fmt**, on a rounded pale blue square.

Palette: navy `#242A43`, teal `#277F80`, coral `#C45D56`, background `#E5EDF8`.
Letterforms are outlined paths, so the SVGs need no installed fonts or external resources.
The website wordmark uses lighter Coastal tones for dark surfaces; the app icon stays identical
in every theme. Update `frontend/src/BrandWordmark.tsx` if the outlined wordmark geometry changes.

Regenerate web/favicons from the icon master with:

```sh
.venv/bin/python scripts/build_branding.py
npm run build --prefix frontend
```
