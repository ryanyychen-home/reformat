# Architecture

React/Vite/TypeScript uses same-origin REST with FastAPI. One container image serves the
built frontend and API. SQLite WAL persists anonymous sessions, jobs and job details;
UUID job directories hold uploads and outputs. Use one app replica and one Uvicorn worker. An advisory file lock rejects a second application
owner for the same data directory before startup recovery; queue claims are also conditional
SQLite updates.

## Current image workflow

1. Both file selection and drag and drop use the same Images entry point. Files in a mixed
   batch upload sequentially using streaming `POST /api/images` requests, with the original
   filename encoded in `X-Filename`. Filenames never become storage paths. Each file has an
   independent durable job, so failed items do not discard successful siblings.
2. Uploads enter the SQLite queue for inspection. A single dispatcher claims work and spawns
   up to `REFORMAT_MAX_WORKERS` child processes (default one for the RAM-constrained server).
   The child detects the actual content, rejects unsupported/animated/multipage input, checks
   pixel limits and fully decodes it. The worker also writes a metadata-free JPEG thumbnail
   (up to 192 × 192, at most 128 KiB) alongside the retained original, outside converted outputs.
   The API process never decodes user images. An ownership- and expiry-checked `/preview` route
   serves this thumbnail, so previews survive refreshes, output downloads and app restarts.
   Existing jobs receive thumbnails as low-priority work on the same bounded worker budget;
   their output, settings and status are preserved. Thumbnails expire/delete with originals.
3. The inspected job exposes its format, dimensions and output choices from real runtime codec
   probes. Its phase is `inspect` and status `succeeded`: the UI labels this **Ready to convert**.
   The file queue offers each image's supported outputs independently; Convert all respects
   each file's chosen output format and quality.
4. `POST /api/jobs/{id}/convert` validates the requested output and quality, then queues a
   `convert` phase. The worker applies EXIF orientation, normalizes to 8-bit RGB(A), clears
   metadata and re-encodes a fresh output. JPG/BMP flatten transparency onto white. Existing
   ICC profiles are removed without a color-managed profile transform; HDR/high-bit-depth and
   CMYK sources may change appearance. This is still-image conversion, not archival processing.
5. Poll job history/status, then download individually or request a ZIP of completed outputs.
   Download snapshots are made under the service lock so deletion, reconversion and expiration
   cannot invalidate an in-flight download. Originals are never served. ZIP members have indexed,
   sanitized names. The outermost ASGI middleware observes the final successful response-body send, then deletes
   the converted outputs included in that download. Failed/interrupted transfers retain results;
   this measures server transfer completion, not a confirmed save to the user's disk. A generation
   counter prevents an old transfer from deleting newer conversion outputs. Range requests are
   served as full transfers (no resumable downloads); HEAD never consumes an output. Temporary
   snapshots are removed on completion or failure, with a one-hour crash-cleanup fallback.
6. Cancel queued/running work, retry failed/cancelled/interrupted jobs, or delete terminal jobs.
   Startup marks unfinished work interrupted; retry reuses its retained source and settings.
   A retry does not extend the original expiration. Originals expire one hour after upload by default; undownloaded converted results share this
   upper bound. Completed downloads consume only their converted results. Configure expiry with
   `REFORMAT_JOB_TTL_SECONDS`; manual deletion removes both immediately. After expiration,
   lookups/downloads return
   404. Cleanup waits for active processes to exit before deleting their directories.

Queue claims and metadata/filesystem mutations are serialized in the one application owner.
The database has separate `job_details` JSON rows, created additively alongside the original
jobs table. Existing scaffold metadata remains readable. Future schema changes need explicit
migrations. No Redis, external queue service, object storage or WebSockets are required.

## Formats and libraries

Pillow handles JPG, PNG, WebP, AVIF, TIFF and BMP. pillow-heif handles HEIC/HEIF through the
same conversion pipeline. Output choices are enabled only after encoding and decoding real
pixels with that codec at runtime; HEIC is offered as an output when its encoder is available.
Animation and multipage TIFF/HEIF are rejected rather than silently losing frames/pages.

Static self-contained SVG rendering uses CairoSVG inside the supervised worker, with XML,
geometry and resource restrictions documented in security.md. SVG icon sources render at
1024 pixels before asset generation, allowing small intrinsic SVGs to scale cleanly.
Raster → SVG uses vtracer with a 768-pixel edge and 32-color cap. This is artwork tracing,
with a PNG rendering of the generated SVG shown for review; it is not vector recovery.
Standalone resizing, Images → PDF and PDF → images remain planned.
Multi-resolution ICO creation is implemented within the app icon generator.
ReportLab and pypdfium2 are installed for future PDF operations. pyvips remains
deferred pending measurements. Converter modules stay organized by operation family;
frontend users never have to select a HEIC-specific converter.

## Interface decisions

The tools page contains **Images**, **Images ↔ PDF**, and **App icons**, in that order.
Cards use a responsive masonry grid; their numbers follow top-edge position, then left-to-right
position for ties. Images ↔ PDF will support mixing formats such
as JPG + PNG + HEIC into one PDF, preserving/reordering images with page size, margins and
orientation controls, plus extraction of selected PDF pages as images. Its upload control
stays disabled until implemented. General image conversion uses the working Images block.
The entrance emphasizes a large drag-and-drop target with a file-picker button, supported
formats and limits. After the first successful upload, navigate into the separate file
workspace with Add images and a smaller drop target. Per-file formats and Convert actions
remain independent. Apply settings to all is a separate settings-only action, using formats
supported by every validated image. Lossy formats expose a shared quality slider; applying
updates format and quality together. Lossless formats preserve each file's quality setting.
Applying settings never starts jobs.
Convert all explicitly starts conversion with the current per-file settings.

Drag and drop and an accessible file-picker button share validation and limits. Dropping a
file outside the upload area must not navigate away from the app. Output choices appear only
after server-side inspection. The file queue shows an output selector and conversion action
for each file; Convert all uses each file's own settings. Per-file status/errors and successful downloads remain available
after any batch failure. Download ZIP always stays visible, but is enabled only when every
file in the batch has a completed output matching its current format/quality settings.

## Limits and deployment

Defaults: 50 MiB/file, 200 MiB/client-selected batch, 50 files/selection, 16 million pixels,
120 seconds/job, 200 MiB/output or ZIP, one worker, 20 queued/running jobs, 50 jobs/session,
200 stored jobs globally, 400 MiB tracked source/output storage/session, and a 512 MiB free-disk
floor. Server requests upload one file at a time; the server independently caps file size,
per-session/global storage and queue occupancy rather than trusting the client batch check.
The batch byte/count cap is a UI convenience, not a server security boundary. Each upload is
streamed, has a 60-second deadline and is counted against a per-IP admission limit. One upload
is staged at a time. JSON action requests are capped at 64 KiB.

Workers have runtime termination/kill escalation and Unix file-size, CPU and open-file limits.
Linux additionally enforces a 512 MiB virtual-address-space limit per worker. This can reject
large/complex images even below the pixel cap. macOS lacks this Linux memory limit; use the
container to validate actual deployment behavior. Multiple worker limits do not replace the
pod's aggregate memory/CPU/PID limits. Increase worker concurrency only after measuring RAM.

Persistent session tokens are random, stored hashed, and sent in HttpOnly/SameSite=Strict
cookies (Secure by default). Ownership and expiration apply to all job operations and archive
members. Mutations reject cross-origin browser requests. Anonymous sessions are not accounts;
losing/expiring their cookie loses access. API request and upload rate limits are per direct/
trusted-proxy client IP, in memory, bounded to 10,000 entries, and reset on restart.

Public anonymous access is intended. When operating the ingress, verify edge rate/
body/time limits, trusted forwarded-IP configuration, network-policy enforcement, backups and
storage durability. The app's parsing processes share its filesystem permissions and are not
a complete security sandbox. See [security](security.md) for implemented defenses and gaps.
PostgreSQL/CNPG is deferred to conserve RAM; revisit if multiple app/worker deployments become
necessary. The release workflow publishes the tested image and updates its GitOps digest; the
k3s-server repository registers the Argo CD Application.

Upstream references: [Pillow](https://pillow.readthedocs.io/en/stable/),
[pillow-heif](https://pillow-heif.readthedocs.io/en/stable/),
[OWASP upload guidance](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html).

### Output size estimates

The file workspace requests an estimate 800 ms after format or quality changes. The
quality slider and editable 1–100 number share the same setting, including batch
settings. Estimates are returned through the existing job-status poll, avoiding a
separate polling loop for every file.

Estimation uses the same encoder, orientation, alpha handling, and metadata removal
as conversion. A child process encodes an image reduced to at most 512 × 512 and
scales its encoded byte count by the original-to-sample pixel ratio. This is a rough
size indication, not a bound: resampling and spatial detail can make the final size
differ substantially. Images that fit within the sample are encoded at full size.
After conversion the UI displays actual output bytes instead.

Estimate work shares the configured process concurrency budget, waits behind uploads,
inspection, conversions, and preview repair, and is preempted when real jobs arrive.
Each attempt has a 10-second maximum and a 4 MiB encoded sample limit, in addition to
normal worker memory/pixel limits. There is one pending setting per job and a bounded
512-entry in-memory cache keyed by job, format, and effective quality. Only numeric
estimate metadata is retained; encoded samples are discarded. Estimates never replace
converted outputs or change job status. Ownership and expiry checks apply to requests.

## App icon generator

`app_icons` is a separate upload/workspace operation using the same validation,
private previews, SQLite queue, worker limits, ownership checks, expiration, and
consume-on-download behavior as image conversions. Users select any combination
of Web/PWA, iOS/iPadOS, and Android presets, plus fit/crop, 0–30% padding, and a
background color or **No background**. No background preserves source transparency and
transparent padding in regular web and Android launcher icons; it does not remove
an existing background. iOS, Apple touch, Play Store, and maskable exports use white
when no background is selected. Sources smaller than the largest selected export get an upscale
warning. Every size is rendered from the original decoded pixels, never from the
192 px thumbnail. The worker writes a bounded `converted.zip`, with no retained
intermediate PNG files.

Web exports include 16/32/48 px PNGs and multi-resolution ICO, a 180 px Apple touch
icon, 192/512 px PWA icons and separate opaque maskable variants, a manifest, and
HTML integration snippets. iOS exports a classic opaque PNG AppIcon asset catalog
and 1024 px marketing image. Android exports launcher densities 48–192 px, adaptive
foreground layers 108–432 px with XML/background resources, and a 512 px Play image.
Maskable/adaptive square artwork is inset within the platform's circular safe zone.
No corners are pre-rounded. iOS Icon Composer layered appearances and Android
monochrome/themed artwork still require separate design.

Preset references: [Apple app icons](https://developer.apple.com/design/human-interface-guidelines/app-icons/),
[Apple asset catalogs](https://developer.apple.com/documentation/xcode/configuring-your-app-icon),
[Android launcher resources](https://developer.android.com/agents/skills/migration/ios-to-android/references/resources-and-assets),
and [PWA manifest icons](https://web.dev/learn/pwa/web-app-manifest).


The icon workspace includes an immediate canvas preview for padding, background, and
fit/crop, with standard, transparent web, maskable, and Android adaptive views. A private
metadata-free RGBA thumbnail (at most 256 × 256 / 384 KiB) preserves source transparency;
existing uploads receive it through low-priority preview repair. The browser loads this
thumbnail once and redraws locally when settings change, without conversion requests.
Full-resolution originals are used for exports. Preview thumbnails expire with the source.


The header offers an animated three-button Light / System / Dark switch at all screen
sizes. The preference is stored locally, synchronized across tabs, and applied before
rendering to avoid a theme flash. System mode responds to device appearance changes;
reduced-motion settings disable the sliding highlight. Light mode retains pastel tool
cards. Dark mode uses slate surfaces, mint/violet/blue card accents, and distinct amber
actions. Theme changes do not alter source pixels or the icon export background setting.
