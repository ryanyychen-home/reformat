from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class JobStatus(StrEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    partial = "partial"
    failed = "failed"
    cancelled = "cancelled"
    interrupted = "interrupted"


class Operation(BaseModel):
    id: str
    title: str
    inputs: list[str]
    outputs: list[str]
    settings: list[str]
    available: bool = False
    reason: str = "Conversion handler is scaffolded and not yet implemented."


class IconPreset(BaseModel):
    id: Literal["web", "ios", "android"]
    title: str
    description: str
    sizes: list[int]


class Capabilities(BaseModel):
    stage: Literal["image_conversions"] = "image_conversions"
    uploads_enabled: bool = False
    retention_seconds: int = 3600
    operations: list[Operation]
    limits: dict[str, int]
    icon_presets: list[IconPreset] = []


class ImageInfo(BaseModel):
    preview_available: bool = False
    transparent_preview_available: bool = False
    format: str
    width: int
    height: int
    outputs: list[str]


class Output(BaseModel):
    filename: str
    media_type: str
    size: int
    preview_available: bool = False


class ConvertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    output_format: Literal["jpg", "png", "webp", "avif", "heic", "tiff", "bmp", "svg"]
    quality: int = Field(default=85, ge=1, le=100)
    preserve_original: bool = False


class IconRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    output_format: Literal["zip"] = "zip"
    platforms: list[Literal["web", "ios", "android"]] = Field(min_length=1, max_length=3)
    fit: Literal["contain", "cover"] = "contain"
    padding: int = Field(default=10, ge=0, le=30)
    background: str = Field(default="#ffffff", pattern=r"^(#[0-9a-fA-F]{6}|transparent)$")


class SizeEstimate(BaseModel):
    options: ConvertRequest
    status: Literal["queued", "ready", "unavailable"] = "queued"
    size: int | None = None
    approximate: bool = True


class DownloadRequest(BaseModel):
    job_ids: list[str] = Field(min_length=1, max_length=50)
    original_ids: list[str] = Field(default_factory=list, max_length=50)


class Job(BaseModel):
    id: str
    operation: str
    status: JobStatus
    created_at: float
    expires_at: float
    error: str | None = None
    filename: str = "Image"
    phase: Literal["upload", "inspect", "convert"] = "inspect"
    image: ImageInfo | None = None
    output: Output | None = None
    options: ConvertRequest | IconRequest | None = None
    upload_bytes: int = 0
    generation: int = 0
    downloaded_at: float | None = None
    estimate: SizeEstimate | None = None


class JobList(BaseModel):
    jobs: list[Job]


class SessionInfo(BaseModel):
    expires_at: float


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class Error(BaseModel):
    detail: str
