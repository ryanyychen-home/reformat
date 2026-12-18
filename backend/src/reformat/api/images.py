import asyncio
import re
import shutil
import time
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import unquote
from uuid import UUID, uuid4
from zipfile import ZIP_STORED, ZipFile

from fastapi import APIRouter, Header, HTTPException, Request, Response

from reformat.api.downloads import FullDownloadResponse
from reformat.api.routes import Owner, get_job
from reformat.conversions.codecs import FORMATS
from reformat.schemas import ConvertRequest, DownloadRequest, IconRequest, Job

router = APIRouter(prefix="/api")


def safe_filename(value: str) -> str:
    value = re.split(r"[/\\]", unquote(value))[-1]
    return "".join(char for char in value if char.isprintable())[:150].strip() or "image"


def stored_bytes(jobs):
    return sum(job.upload_bytes + (job.output.size if job.output else 0) for job in jobs)


@router.post(
    "/images",
    response_model=Job,
    status_code=202,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
        }
    },
)
async def upload(
    request: Request,
    owner: Owner,
    filename: Annotated[str, Header(alias="X-Filename", max_length=1000)] = "image",
    operation: Annotated[
        Literal["image_to_image", "app_icons"], Header(alias="X-Operation")
    ] = "image_to_image",
):
    """Stream one file without multipart buffering; each file has its own durable job."""
    service, settings = request.app.state.service, request.app.state.settings
    db, storage = service.db, service.storage
    if request.headers.get("content-encoding", "identity") != "identity":
        raise HTTPException(415, "Compressed request bodies are not supported")
    length = request.headers.get("content-length")
    if length and (not length.isdecimal() or int(length) > settings.max_upload_bytes):
        raise HTTPException(413, "File exceeds the upload size limit")
    with service.lock:
        jobs = db.jobs(owner)
        with db.connect() as connection:
            count = connection.execute("SELECT count(*) FROM jobs").fetchone()[0]
        if count >= settings.max_stored_jobs or len(jobs) >= settings.max_session_jobs:
            raise HTTPException(429, "Job storage limit reached; delete old jobs first")
        if stored_bytes(jobs) + settings.max_upload_bytes > settings.max_session_bytes:
            raise HTTPException(429, "Session storage limit reached; delete old jobs first")
        if service.uploading or service.pending_count() >= settings.max_queued_jobs:
            raise HTTPException(429, "Upload queue is busy; try again shortly")
        if not service.disk_available(settings.max_upload_bytes):
            raise HTTPException(507, "Not enough free storage")
        service.uploading = True
        job_id, now = str(uuid4()), time.time()
        try:
            directory = storage.create(job_id)
            with db.connect() as connection:
                connection.execute(
                    "INSERT INTO jobs VALUES (?,?,?,?,?,?,?)",
                    (
                        job_id,
                        owner,
                        operation,
                        "queued",
                        now,
                        now + settings.job_ttl_seconds,
                        None,
                    ),
                )
            db.update(
                job_id,
                status="queued",
                phase="upload",
                filename=safe_filename(filename),
                upload_bytes=settings.max_upload_bytes,
            )
        except BaseException:
            service.uploading = False
            storage.delete(job_id)
            with db.connect() as connection:
                connection.execute("DELETE FROM jobs WHERE id=?", (job_id,))
            raise
    accepted = False
    try:
        size = 0
        async with asyncio.timeout(settings.upload_timeout_seconds):
            with (directory / "uploads" / "source").open("wb") as destination:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > settings.max_upload_bytes:
                        raise HTTPException(413, "File exceeds the upload size limit")
                    if not service.disk_available(len(chunk)):
                        raise HTTPException(507, "Not enough free storage")
                    await asyncio.to_thread(destination.write, chunk)
        if not size:
            raise HTTPException(400, "The uploaded file is empty")
        with service.lock:
            current = db.get_job(job_id, owner)
            if not current or current.status == "cancelled":
                raise HTTPException(409, "Upload was cancelled or expired")
            db.update(job_id, status="queued", phase="inspect", upload_bytes=size)
            accepted = True
            service.metrics.uploads.labels(operation).inc()
            service.metrics.upload_bytes.inc(size)
            return db.get_job(job_id, owner)
    except TimeoutError:
        raise HTTPException(408, "Upload took too long") from None
    finally:
        with service.lock:
            service.uploading = False
            if not accepted:
                storage.delete(job_id)
                with db.connect() as connection:
                    connection.execute("DELETE FROM jobs WHERE id=?", (job_id,))


@router.post("/jobs/{job_id}/estimate", response_model=Job, max_body_size=65536)
def estimate(job_id: UUID, payload: ConvertRequest, request: Request, owner: Owner):
    service = request.app.state.service
    with service.lock:
        job = get_job(job_id, request, owner)
        if (
            job.operation != "image_to_image"
            or not job.image
            or job.status in ("queued", "running")
        ):
            raise HTTPException(409, "Wait for image processing to finish")
        if payload.output_format == "svg":
            raise HTTPException(422, "Trace size is available after conversion")
        if payload.output_format not in job.image.outputs:
            raise HTTPException(422, "Output format is unavailable for this image")
        return service.request_estimate(job, payload)


@router.post("/jobs/{job_id}/convert", response_model=Job, status_code=202, max_body_size=65536)
def convert(job_id: UUID, payload: ConvertRequest, request: Request, owner: Owner):
    return enqueue_conversion(job_id, payload, request, owner, "image_to_image")


@router.post("/jobs/{job_id}/icons", response_model=Job, status_code=202, max_body_size=65536)
def icons(job_id: UUID, payload: IconRequest, request: Request, owner: Owner):
    return enqueue_conversion(job_id, payload, request, owner, "app_icons")


def enqueue_conversion(job_id, payload, request, owner, operation):
    service = request.app.state.service
    with service.lock:
        job = get_job(job_id, request, owner)
        if job.operation != operation:
            raise HTTPException(409, "Choose a file uploaded for this tool")
        if operation == "image_to_image" and payload.preserve_original:
            if not job.image or payload.output_format != job.image.format:
                raise HTTPException(422, "Original download must match the input format")
            return job
        estimating = str(job_id) in service.estimate_active
        if job.status in ("queued", "running") or (
            str(job_id) in service.active and not estimating
        ):
            raise HTTPException(409, "This image is still processing")
        if estimating:
            service.active[str(job_id)][0].set()
        service.estimate_pending.pop(str(job_id), None)
        if not job.image:
            raise HTTPException(409, "Upload and validate an image first")
        if operation == "image_to_image" and payload.output_format not in job.image.outputs:
            raise HTTPException(422, "Output format is unavailable for this image")
        if service.pending_count() >= service.settings.max_queued_jobs:
            raise HTTPException(429, "Conversion queue is full")
        for file in (service.storage.job_dir(str(job_id)) / "outputs").iterdir():
            file.unlink()
        service.db.update(
            str(job_id),
            status="queued",
            phase="convert",
            output=None,
            options=payload.model_dump(),
            generation=job.generation + 1,
            downloaded_at=None,
        )
        return service.db.get_job(str(job_id), owner)


@router.post("/jobs/{job_id}/retry", response_model=Job, status_code=202, max_body_size=65536)
def retry(job_id: UUID, request: Request, owner: Owner):
    service = request.app.state.service
    with service.lock:
        job = get_job(job_id, request, owner)
        if (
            job.status not in ("failed", "cancelled", "interrupted")
            or str(job_id) in service.active
        ):
            raise HTTPException(409, "This job cannot be retried yet")
        if not (service.storage.job_dir(str(job_id)) / "uploads" / "source").is_file():
            raise HTTPException(409, "Source file is missing; upload it again")
        if service.pending_count() >= service.settings.max_queued_jobs:
            raise HTTPException(429, "Conversion queue is full")
        service.db.update(
            str(job_id),
            status="queued",
            output=None,
            phase="convert" if job.image and job.options else "inspect",
        )
        return service.db.get_job(str(job_id), owner)


def snapshot(
    request: Request,
    owner: str,
    job_ids: list[str],
    archive: bool,
    original_ids: list[str] | None = None,
):
    originals = set(original_ids or [])
    if not originals.issubset(job_ids):
        raise HTTPException(422, "Original files must be included in the download")
    service = request.app.state.service
    with service.lock:
        if len(job_ids) > service.settings.max_files:
            raise HTTPException(413, "Too many files requested")
        jobs = []
        for value in dict.fromkeys(job_ids):
            try:
                job = get_job(UUID(value), request, owner)
            except ValueError:
                raise HTTPException(404, "Job not found") from None
            if value in originals:
                if not job.image or job.operation != "image_to_image":
                    raise HTTPException(409, "Validated original is not available")
            elif job.status != "succeeded" or not job.output:
                raise HTTPException(409, "Conversion output is not ready")
            jobs.append(job)
        total = sum(job.upload_bytes if job.id in originals else job.output.size for job in jobs)
        if total > service.settings.max_output_bytes:
            raise HTTPException(413, "Combined download exceeds the output size limit")
        downloads = service.storage.root.parent / "downloads"
        downloads.mkdir(exist_ok=True)
        if len(list(downloads.iterdir())) >= 8 or not service.disk_available(total + 65536):
            raise HTTPException(503, "Download storage is busy; try again shortly")
        destination = downloads / str(uuid4())
        try:

            def source(job):
                if job.id in originals:
                    return service.storage.job_dir(job.id) / "uploads" / "source"
                # Never trust a persisted manifest as an arbitrary filesystem path.
                if job.output.filename != f"converted.{job.options.output_format}":
                    raise HTTPException(404, "Output not found")
                return service.storage.job_dir(job.id) / "outputs" / job.output.filename

            def name(job):
                if job.id in originals:
                    return safe_filename(job.filename)
                stem = Path(safe_filename(job.filename)).stem
                if job.operation == "app_icons":
                    return f"re.fmt-{stem}-iconpack.zip"
                return f"{stem}.{job.options.output_format}"

            if archive:
                with ZipFile(destination, "w", compression=ZIP_STORED) as bundle:
                    for index, job in enumerate(jobs, 1):
                        bundle.write(source(job), arcname=f"{index:02d}-{name(job)}")
                if destination.stat().st_size > service.settings.max_output_bytes:
                    raise HTTPException(413, "ZIP exceeds the output size limit")
                formats = {
                    job.image.format if job.id in originals else job.options.output_format
                    for job in jobs
                }
                suffix = next(iter(formats)) if len(formats) == 1 else "mixed"
                media_type = "application/zip"
                filename = f"re.fmt-images-{suffix}.zip"
            else:
                shutil.copyfile(source(jobs[0]), destination)
                media_type = (
                    (
                        "image/svg+xml"
                        if jobs[0].image.format == "svg"
                        else FORMATS[jobs[0].image.format][1]
                    )
                    if jobs[0].id in originals
                    else jobs[0].output.media_type
                )
                filename = name(jobs[0])
        except BaseException:
            destination.unlink(missing_ok=True)
            raise

    kind = (
        "zip"
        if archive
        else "original"
        if originals
        else "icon_pack"
        if jobs[0].operation == "app_icons"
        else "image"
    )
    snapshot_bytes = destination.stat().st_size

    def finished(completed: bool):
        service.metrics.downloads.labels(kind, "completed" if completed else "interrupted").inc()
        if completed:
            service.metrics.download_bytes.labels(kind).inc(snapshot_bytes)
        try:
            if completed:
                with service.lock:
                    for job in jobs:
                        if job.id in originals:
                            continue
                        current = service.db.get_job(job.id, owner, include_expired=True)
                        # A newer conversion may have completed while this snapshot was streaming.
                        if current and current.output and current.generation == job.generation:
                            source(current).unlink(missing_ok=True)
                            (service.storage.job_dir(job.id) / "outputs" / "preview.png").unlink(
                                missing_ok=True
                            )
                            service.db.update(
                                job.id,
                                status=current.status,
                                output=None,
                                downloaded_at=time.time(),
                            )
        finally:
            destination.unlink(missing_ok=True)

    request.scope["reformat.download_complete"] = finished
    return FullDownloadResponse(
        destination, media_type=media_type, filename=filename, headers={"Accept-Ranges": "none"}
    )


@router.get("/jobs/{job_id}/download")
def download(job_id: UUID, request: Request, owner: Owner, original: bool = False):
    return snapshot(request, owner, [str(job_id)], False, [str(job_id)] if original else [])


@router.post("/downloads", max_body_size=65536)
def download_zip(payload: DownloadRequest, request: Request, owner: Owner):
    return snapshot(request, owner, payload.job_ids, True, payload.original_ids)


@router.get(
    "/jobs/{job_id}/preview",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}, "image/png": {}}}},
)
def preview(
    job_id: UUID,
    request: Request,
    owner: Owner,
    transparent: bool = False,
    large: bool = False,
    converted: bool = False,
    generation: int | None = None,
):
    service = request.app.state.service
    with service.lock:
        job = get_job(job_id, request, owner)
        if converted and (
            not job.output
            or not job.output.preview_available
            or job.status != "succeeded"
            or generation != job.generation
        ):
            raise HTTPException(404, "Converted preview is not available")
        path = service.storage.job_dir(job.id) / (
            "outputs/preview.png"
            if converted
            else "preview-large.png"
            if large
            else "preview-alpha.png"
            if transparent
            else "preview.jpg"
        )
        if not job.image or not path.is_file():
            raise HTTPException(404, "Preview is not available yet")
        limit_kb = 5120 if large or converted else 384 if transparent else 128
        if path.stat().st_size > limit_kb * 1024:
            raise HTTPException(404, "Preview is unavailable")
        # Read the tiny snapshot under the lock to coordinate with expiration/deletion.
        return Response(
            path.read_bytes(),
            media_type="image/png" if transparent or large or converted else "image/jpeg",
            headers={"Content-Disposition": "inline", "Cache-Control": "no-store"},
        )
