import asyncio
import secrets
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from reformat.conversions.app_icons import PRESETS
from reformat.conversions.codecs import supported_inputs
from reformat.conversions.registry import OPERATIONS
from reformat.schemas import Capabilities, Error, Health, Job, JobList, SessionInfo
from reformat.storage.database import token_hash

router = APIRouter(prefix="/api")
COOKIE = "reformat_session"


def owner(request: Request) -> str:
    token = request.cookies.get(COOKIE)
    if not request.app.state.db.session(token):
        raise HTTPException(401, "Create an anonymous session first")
    return token_hash(token)


Owner = Annotated[str, Depends(owner)]


@router.get("/health", response_model=Health)
def health(request: Request):
    with request.app.state.db.connect() as connection:
        connection.execute("SELECT 1")
    return Health()


@router.get("/capabilities", response_model=Capabilities)
def capabilities(request: Request):
    operations = [operation.model_copy(deep=True) for operation in OPERATIONS]
    for operation in operations:
        if operation.id == "app_icons":
            operation.available = True
            operation.reason = "Platform icon bundles are available"
            operation.inputs = supported_inputs()
        if operation.id in ("image_to_image", "heic_to_image", "svg_to_image"):
            operation.available = True
            operation.reason = "Still-image conversion is available"
            operation.inputs = (
                supported_inputs()
                if operation.id == "image_to_image"
                else ["svg"]
                if operation.id == "svg_to_image"
                else ["heic", "heif"]
            )
            operation.outputs = [
                output for output in request.app.state.service.outputs
                if operation.id != "svg_to_image" or output != "svg"
            ]
            operation.settings = ["quality", "auto_orient", "strip_metadata", "white_background"]
    return Capabilities(
        uploads_enabled=True,
        retention_seconds=request.app.state.settings.job_ttl_seconds,
        operations=operations,
        limits=request.app.state.settings.public_limits(),
        icon_presets=PRESETS,
    )


@router.post("/session", response_model=SessionInfo)
def session(request: Request, response: Response):
    settings = request.app.state.settings
    existing = request.app.state.db.session(request.cookies.get(COOKIE))
    response.headers["Cache-Control"] = "no-store"
    if existing:
        return SessionInfo(expires_at=existing)
    with request.app.state.db.connect() as connection:
        if connection.execute("SELECT count(*) FROM sessions").fetchone()[0] >= 10_000:
            raise HTTPException(503, "Session capacity reached; try again later")
    token = secrets.token_urlsafe(32)
    expires = time.time() + settings.session_ttl_seconds
    request.app.state.db.create_session(token, expires)
    response.set_cookie(
        COOKIE,
        token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="strict",
        path="/api",
    )
    return SessionInfo(expires_at=expires)


@router.get("/jobs", response_model=JobList, responses={401: {"model": Error}})
def list_jobs(request: Request, owner: Owner):
    return JobList(jobs=request.app.state.db.jobs(owner))


@router.get("/jobs/{job_id}", response_model=Job, responses={404: {"model": Error}})
def get_job(job_id: UUID, request: Request, owner: Owner):
    job = request.app.state.db.get_job(str(job_id), owner)
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@router.post("/jobs/{job_id}/cancel", response_model=Job)
def cancel(job_id: UUID, request: Request, owner: Owner):
    service = request.app.state.service
    with service.lock:
        job = get_job(job_id, request, owner)
        if job.phase == "upload":
            raise HTTPException(409, "Wait for the upload to finish before cancelling")
        if job.status in ("queued", "running"):
            service.cancel(str(job_id))
        return service.db.get_job(str(job_id), owner)


@router.delete("/jobs/{job_id}", status_code=204)
async def delete(job_id: UUID, request: Request, owner: Owner):
    service = request.app.state.service
    with service.lock:
        get_job(job_id, request, owner)
        estimating = (
            service.active.get(str(job_id)) if str(job_id) in service.estimate_active else None
        )
        service.estimate_pending.pop(str(job_id), None)
        if estimating:
            estimating[0].set()
    if estimating:
        await asyncio.shield(estimating[1])
    with service.lock:
        service.estimate_pending.pop(str(job_id), None)
        job = get_job(job_id, request, owner)
        if job.status in ("queued", "running") or str(job_id) in service.active:
            raise HTTPException(
                409, "Cancel the job and wait for its worker to stop before deleting"
            )
        service.storage.delete(str(job_id))
        with service.db.connect() as connection:
            connection.execute("DELETE FROM jobs WHERE id=? AND owner_hash=?", (str(job_id), owner))
    return Response(status_code=204)
