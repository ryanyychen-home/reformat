# re.fmt

Public, anonymous image and PDF utilities for `reformat.uuchen.dev`, targeting home-k3s.

**Working now: still-image format conversion, drag and drop, batch processing and ZIP downloads.**
Upload JPG, PNG, WebP, AVIF, HEIC/HEIF, TIFF or BMP images, plus self-contained static SVGs. After content inspection, choose
from the output codecs available in this runtime, then download each result or a ZIP. Job
history survives refreshes; failed images do not discard successful conversions. Originals
expire one hour after upload by default (`REFORMAT_JOB_TTL_SECONDS=3600`). Converted files
are deleted after a completed download (including ZIP members), or at job expiration if
never downloaded. Failed/interrupted transfers retain results for retry. Originals remain
available for reconversion until expiration. Selecting the input format without changing
settings downloads the untouched original (including its metadata); ZIPs can mix originals
and conversions. Changing quality requires re-encoding even within the same format.
Original and converted previews open larger private PNG views, capped at 1024 pixels.
Converted previews are deleted with their output after download. Delete removes both immediately. Temporary
file storage should be excluded from backups.

The App icons tool turns one raster or SVG source into a ZIP for selected Web/PWA,
iOS/iPadOS and Android platforms. It includes multi-size favicons, PNG assets,
platform configuration files and setup instructions. Fit/crop, padding and background
color are configurable. iOS exports classic PNG assets; Icon Composer appearances and
Android themed monochrome art require separate design.

SVG inputs render through CairoSVG. Raster → SVG uses vtracer to trace up to 32 colors
at a maximum 768-pixel edge; this simplifies artwork and does not recover original vectors.
External resources, scripts, text, embedded images, stylesheets, use references, filters and animation
are rejected. General resizing and Images ↔ PDF are still planned. Animated and multipage images
are rejected. Orientation correction and metadata removal are automatic; JPG/BMP use a white
background for transparency. Images are normalized to 8-bit RGB(A); see the color limitations
in [architecture](docs/architecture.md).

## Local development

Use Python 3.12 and Node 22 (Node 20.19+ also works).

```sh
python3.12 -m venv .venv
.venv/bin/pip install -r backend/requirements.lock
.venv/bin/pip install -e './backend[dev]'
cp .env.example .env
.venv/bin/uvicorn reformat.main:app --reload --host 127.0.0.1 --port 8000
```

In another terminal:

```sh
cd frontend
npm ci
npm run dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api` to FastAPI; API docs are at
`http://127.0.0.1:8000/docs`. Use the same hostname consistently for cookies.
Local `.env` disables Secure cookies for HTTP; production defaults to Secure cookies.
After building the frontend, FastAPI also serves its static files on port 8000.

## Validation and generated types

From the repository root:

```sh
.venv/bin/pytest backend/tests
.venv/bin/ruff check backend scripts
.venv/bin/python scripts/export_openapi.py
npm --prefix frontend run generate:api
npm --prefix frontend run build
.venv/bin/python scripts/check_codecs.py
```

Commit `backend/openapi.json`, `frontend/src/api.generated.ts`, and lockfiles. Regenerate
the schema/types after API changes. Runtime dependency pins are compiled with
`pip-compile --output-file backend/requirements.lock backend/pyproject.toml` on Python 3.12.
The frontend uses `package-lock.json`. Dev tools are specified separately in `pyproject.toml`.

## Container and home-k3s

```sh
docker compose up --build
```

Open `http://127.0.0.1:8000`. One image serves the frontend and API. `/data` holds SQLite
and expiring per-job uploads, outputs and ZIPs. The volume survives container recreation.
There must be **one application replica and one Uvicorn worker**. SQLite startup recovery
and cleanup assume a single owner. A SQLite-backed dispatcher runs one conversion process
at a time by default, with cancellation, deadlines and Linux worker memory limits.

The release pipeline follows the other home-k3s applications: pushes to `main` run
backend/frontend validation, build a Linux amd64 image, test all seven codecs and
an upload/estimate/conversion/download flow under production restrictions, publish
that exact image to GHCR, then commit its immutable digest to
`deploy/k8s/kustomization.yaml` with `[skip ci]`. Argo CD discovers
`k3s-server/apps/reformat.yaml` and reconciles `deploy/k8s` from this repository.

To validate an image manually:

```sh
docker build -t reformat:local .
docker run --rm -v "$PWD/scripts:/checks:ro" reformat:local python /checks/check_codecs.py
kubectl kustomize deploy/k8s
```

The codec check round-trips real image pixels, including HEIF and AVIF, and checks PDF/SVG
library imports. This verifies codec availability, not conversion feature completeness.
The local Docker daemon must be running. CI builds the image, checks codecs, and performs
an upload → isolated worker → JPEG download smoke test inside that Linux image:

```sh
docker run --rm -v "$PWD/backend/tests:/checks:ro" reformat:local python /checks/container_smoke.py
```

Local tests cover real codec conversions, malformed and animated inputs, pixel/upload/output
limits, ownership, mixed-format ZIPs, expiration, cancellation and process timeouts.

Kubernetes templates use Traefik and the default StorageClass. Confirm PVC durability,
available disk, resource limits, ingress upload/request timeouts, and HTTPS termination in
home-k3s. `Recreate` prevents overlapping queue owners during rollout. The included ingress uses `reformat.uuchen.dev` through the existing Cloudflare tunnel
and Traefik. Its middleware rate-limits requests per Cloudflare client IP and caps concurrent
requests. NetworkPolicy admits only Traefik and denies pod egress. The app trusts
`CF-Connecting-IP` only from the configured pod CIDR; Uvicorn proxy rewriting is disabled
so that this check sees the actual peer. Keep the tunnel as the only public entry point.
The deployment uses SQLite, one worker, a 768 MiB pod limit, and expiring storage excluded
from backups. Parser processes still share the app's filesystem permissions; see security
boundaries below.

## Layout

```text
backend/src/reformat/
  api/           REST routes and anonymous session ownership
  conversions/   image conversion, runtime codec probes and planned operation families
  jobs/          durable dispatcher, process supervision and expiration cleanup
  storage/       SQLite metadata and UUID-based job directories
  config.py      validated environment configuration and resource limits
  schemas.py     OpenAPI models
frontend/src/    React UI, typed API client, generated API models
scripts/        schema generation and runtime codec diagnostics
deploy/k8s/     single-replica deployment templates
docs/           architecture, implementation boundaries and next steps
```

See [architecture](docs/architecture.md) for lifecycle, limits, library choices and deferred work.
See [public upload security](docs/security.md) for the required upload defenses and remaining gaps.

## Operational monitoring

The existing Prometheus/Grafana stack can scrape the dedicated metrics listener on
port 9091. It is disabled locally by default; enable with `REFORMAT_METRICS_ENABLED=true`.
`REFORMAT_METRICS_HOST` defaults to loopback. Kubernetes explicitly binds it to the pod
interface, exposes a separate `reformat-metrics` ClusterIP Service, and permits only
Prometheus server pods in `monitoring` to reach it. The public HTTP port has no metrics route.
No extra container, database, public ingress, or outbound app connection is required.

Metrics include accepted uploads/bytes, inspection and conversion attempts/outcomes,
conversion durations, queued/retained jobs, shared worker capacity, pending estimates,
completed/interrupted download snapshots, cleanup freshness/errors, and actual stored file
bytes. Attempts include retries; startup-interrupted jobs remain visible in current state but
are not retroactively added to counters. Estimate and preview-repair tasks occupy worker slots
but do not count as conversion attempts. Counters reset when the app process restarts.
Download completion means the final server send, not proof that the user saved the file.

There are no filename, job/session ID, owner, IP address, path or error-message labels.
Collection snapshots use current SQLite state and filesystem metadata, not image contents.
Missing/failed collection is explicit and is not reported as zero usage or healthy state.
The 60-second scrape has a 2,000-sample limit. Storage includes originals, results, previews,
metadata, SQLite/WAL and in-flight download snapshots; filesystem free space is shared disk
headroom, not dedicated PVC capacity or a per-app quota.

The Git-managed dashboard is `k3s-server/manifests/grafana/reformat-app.json`, generated by
that repository's shared app-dashboard builder. It uses the same Traefik origin statistics
and container resource baseline as the other apps, followed by conversion/storage panels.
No alert notifications or browser analytics are configured.
