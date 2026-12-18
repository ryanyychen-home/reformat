"""Single-owner durable dispatch. Lock coordinates metadata, cleanup and download snapshots."""

import asyncio
import json
import logging
import shutil
import threading
import time
from collections import OrderedDict
from functools import partial

from reformat.conversions.codecs import FORMATS
from reformat.conversions.image_to_image import worker
from reformat.jobs.process import run_process

logger = logging.getLogger(__name__)


class JobService:
    def __init__(self, db, storage, settings, outputs):
        self.db, self.storage, self.settings, self.outputs = db, storage, settings, outputs
        self.lock = threading.RLock()
        self.active = {}
        self.uploading = False
        self.stopping = False
        self.preview_attempts = set()
        self.metrics = None
        self.estimate_pending = OrderedDict()
        self.estimate_active = {}
        self.estimate_cache = OrderedDict()

    @staticmethod
    def estimate_key(job_id, options):
        quality = (
            options.quality if options.output_format in ("jpg", "webp", "avif", "heic") else 85
        )
        return (job_id, options.output_format, quality)

    def request_estimate(self, job, options):
        from reformat.schemas import SizeEstimate

        key = self.estimate_key(job.id, options)
        cached = self.estimate_cache.get(key)
        if cached and cached[0] > time.time():
            result = cached[1] | {"options": options.model_dump()}
            self.estimate_cache.move_to_end(key)
            self.estimate_pending.pop(job.id, None)
            if job.id in self.estimate_active and self.estimate_active[job.id] != key:
                self.active[job.id][0].set()
        elif job.estimate and self.estimate_key(job.id, job.estimate.options) == key:
            if job.estimate.status != "queued" or (
                job.id in self.estimate_pending or self.estimate_active.get(job.id) == key
            ):
                return job
            result = SizeEstimate(options=options).model_dump()
            self.estimate_pending[job.id] = options
        else:
            result = SizeEstimate(options=options).model_dump()
            self.estimate_pending[job.id] = options
            if job.id in self.estimate_active:
                self.active[job.id][0].set()
        self.db.update(job.id, status=job.status, error=job.error, estimate=result)
        return self.db.get_job(job.id, self.owner(job.id))

    def disk_available(self, reserve=0):
        return shutil.disk_usage(self.storage.root).free >= (
            self.settings.min_free_disk_bytes + reserve
        )

    def pending_count(self):
        with self.db.connect() as connection:
            return connection.execute(
                "SELECT count(*) FROM jobs WHERE status IN ('queued','running')"
            ).fetchone()[0]

    def cancel(self, job_id):
        if job_id in self.active:
            self.active[job_id][0].set()
        self.db.update(job_id, status="cancelled", error="Cancelled")

    async def dispatch(self):
        try:
            while True:
                with self.lock:
                    with self.db.connect() as connection:
                        rows = connection.execute(
                            "SELECT * FROM jobs WHERE status IN ('queued','running') "
                            "ORDER BY created_at",
                        ).fetchall()
                    if rows or self.uploading:
                        # Estimates yield the shared process budget to real work.
                        for job_id in self.estimate_active:
                            self.active[job_id][0].set()
                    for row in rows:
                        job = self.db._job(row)
                        if job.expires_at <= time.time():
                            self.cancel(job.id)
                            continue
                        if len(self.active) >= self.settings.max_workers:
                            continue
                        if job.phase == "upload" or job.status != "queued" or job.id in self.active:
                            continue
                        with self.db.connect() as connection:
                            claimed = connection.execute(
                                "UPDATE jobs SET status='running' WHERE id=? AND status='queued'",
                                (job.id,),
                            ).rowcount
                        if not claimed:
                            continue
                        event = threading.Event()
                        task = asyncio.create_task(self.supervise(job, event))
                        self.active[job.id] = (event, task)
                    # Fill previews for pre-existing jobs without changing their output or status.
                    if len(self.active) < self.settings.max_workers:
                        with self.db.connect() as connection:
                            old_rows = connection.execute(
                                "SELECT * FROM jobs WHERE status NOT IN ('queued','running') "
                                "AND expires_at>? ORDER BY created_at DESC",
                                (time.time(),),
                            ).fetchall()
                        for row in old_rows:
                            if len(self.active) >= self.settings.max_workers:
                                break
                            job = self.db._job(row)
                            if (
                                not job.image
                                or job.id in self.active
                                or job.id in self.preview_attempts
                            ):
                                continue
                            if (
                                job.image.preview_available
                                and (self.storage.job_dir(job.id) / "preview.jpg").is_file()
                                and (self.storage.job_dir(job.id) / "preview-large.png").is_file()
                                and job.image.transparent_preview_available
                                and (self.storage.job_dir(job.id) / "preview-alpha.png").is_file()
                            ):
                                continue
                            self.preview_attempts.add(job.id)
                            event = threading.Event()
                            task = asyncio.create_task(self.backfill_preview(job, event))
                            self.active[job.id] = (event, task)
                    if not rows and not self.uploading:
                        for job_id, options in list(self.estimate_pending.items()):
                            if len(self.active) >= self.settings.max_workers:
                                break
                            if job_id in self.active:
                                continue
                            self.estimate_pending.pop(job_id)
                            job = self.db.get_job(job_id, self.owner(job_id))
                            if not job or not job.image:
                                continue
                            event = threading.Event()
                            self.estimate_active[job_id] = self.estimate_key(job_id, options)
                            task = asyncio.create_task(self.estimate_size(job, options, event))
                            self.active[job_id] = (event, task)
                await asyncio.sleep(0.1)
        finally:
            self.stopping = True
            for event, _ in self.active.values():
                event.set()
            await asyncio.gather(
                *(task for _, task in list(self.active.values())), return_exceptions=True
            )

    async def supervise(self, job, cancel):
        started, outcome = time.monotonic(), None
        directory = self.storage.job_dir(job.id)
        try:
            limits = self.settings.public_limits() | {
                "worker_memory_mb": self.settings.worker_memory_mb,
            }
            options = job.options.model_dump() if job.options and job.phase == "convert" else {}
            with self.lock:
                owner_jobs = self.db.jobs(self.owner(job.id))
                occupied = sum(
                    item.upload_bytes + (item.output.size if item.output else 0)
                    for item in owner_jobs
                )
                limits["max_output_bytes"] = min(
                    limits["max_output_bytes"], self.settings.max_session_bytes - occupied
                )
                if limits["max_output_bytes"] <= 0:
                    raise ValueError("Session storage limit reached; delete old jobs first")
                if not self.disk_available(limits["max_output_bytes"]):
                    raise ValueError("Not enough free storage to process this image")
                (directory / "result.json").unlink(missing_ok=True)
                for file in (directory / "outputs").iterdir():
                    file.unlink()
            target = partial(worker, str(directory), options, limits, list(self.outputs))
            outcome = await asyncio.to_thread(
                run_process, target, timeout=self.settings.max_runtime_seconds, cancel=cancel
            )
            with self.lock:
                current = self.db.get_job(job.id, self.owner(job.id), include_expired=True)
                if not current:
                    return
                if self.stopping:
                    self.db.update(
                        job.id, status="interrupted", error="Server stopped; retry available"
                    )
                elif cancel.is_set() or current.status == "cancelled":
                    self.db.update(job.id, status="cancelled", error="Cancelled")
                elif outcome != "succeeded":
                    self.db.update(
                        job.id,
                        status="failed",
                        error=(
                            "Processing timed out"
                            if outcome == "timed_out"
                            else "Worker stopped; the image may exceed resource limits"
                        ),
                    )
                else:
                    result = json.loads((directory / "result.json").read_text())
                    if result.get("error"):
                        self.db.update(job.id, status="failed", error=result["error"])
                    else:
                        # Validate persisted/public data before accepting a worker result.
                        from reformat.schemas import ImageInfo, Output

                        image = ImageInfo.model_validate(result["image"]).model_dump()
                        output = (
                            Output.model_validate(result["output"]) if "output" in result else None
                        )
                        if output and output.filename != f"converted.{job.options.output_format}":
                            raise ValueError("Invalid worker output filename")
                        if output:
                            output.size = (directory / "outputs" / output.filename).stat().st_size
                            output.media_type = (
                                "application/zip"
                                if job.options.output_format == "zip"
                                else "image/svg+xml"
                                if job.options.output_format == "svg"
                                else FORMATS[job.options.output_format][1]
                            )
                            if output.size > limits["max_output_bytes"]:
                                raise ValueError("Output exceeds the size limit")
                        self.db.update(
                            job.id,
                            status="succeeded",
                            image=image,
                            output=output.model_dump() if output else None,
                        )
                if (
                    self.db.get_job(job.id, self.owner(job.id), include_expired=True).status
                    != "succeeded"
                ):
                    for file in (directory / "outputs").iterdir():
                        file.unlink()
        except Exception as error:
            logger.exception("Job supervision failed")
            with self.lock:
                self.db.update(
                    job.id,
                    status="failed",
                    error=(
                        str(error) if isinstance(error, ValueError) else "Image processing failed"
                    ),
                )
                for file in (directory / "outputs").iterdir():
                    file.unlink()
        finally:
            with self.lock:
                self.active.pop(job.id, None)
                if self.metrics:
                    try:
                        current = self.db.get_job(job.id, self.owner(job.id), include_expired=True)
                        if current:
                            result = (
                                "timed_out"
                                if outcome == "timed_out" and current.status == "failed"
                                else current.status
                            )
                            self.metrics.attempt(job, result, time.monotonic() - started)
                    except Exception:
                        logger.exception("Job metrics update failed")

    async def estimate_size(self, job, options, cancel):
        directory = self.storage.job_dir(job.id)
        key = self.estimate_key(job.id, options)
        result = {"options": options.model_dump(), "status": "unavailable"}
        try:
            limits = self.settings.public_limits() | {
                "worker_memory_mb": self.settings.worker_memory_mb,
            }
            path = directory / "estimate-result.json"
            path.unlink(missing_ok=True)
            target = partial(
                worker, str(directory), options.model_dump(), limits, list(self.outputs), True
            )
            outcome = await asyncio.to_thread(
                run_process,
                target,
                timeout=min(10, self.settings.max_runtime_seconds),
                cancel=cancel,
            )
            if outcome == "succeeded" and not cancel.is_set():
                sample = json.loads(path.read_text())
                if "size" not in sample:
                    logger.warning("Size estimate failed: %s", sample.get("error", "unknown error"))
                if "size" in sample:
                    result.update(
                        status="ready", size=sample["size"], approximate=sample["approximate"]
                    )
        except Exception:
            logger.exception("Size estimate unavailable; conversion is unaffected")
        finally:
            with self.lock:
                current = self.db.get_job(job.id, self.owner(job.id))
                if current and not cancel.is_set():
                    self.estimate_cache[key] = (job.expires_at, result)
                    while len(self.estimate_cache) > 512:
                        self.estimate_cache.popitem(last=False)
                    if (
                        current.estimate
                        and self.estimate_key(job.id, current.estimate.options) == key
                    ):
                        self.db.update(
                            job.id, status=current.status, error=current.error, estimate=result
                        )
                elif current and not self.stopping and current.status not in ("queued", "running"):
                    # Resume after preemption, unless a newer setting has replaced this one.
                    if (
                        current.estimate
                        and self.estimate_key(job.id, current.estimate.options) == key
                    ):
                        self.estimate_pending.setdefault(job.id, options)
                (directory / "estimate-result.json").unlink(missing_ok=True)
                (directory / "estimate-result.tmp").unlink(missing_ok=True)
                self.estimate_active.pop(job.id, None)
                self.active.pop(job.id, None)

    async def backfill_preview(self, job, cancel):
        directory = self.storage.job_dir(job.id)
        try:
            limits = self.settings.public_limits() | {
                "worker_memory_mb": self.settings.worker_memory_mb,
            }
            target = partial(worker, str(directory), {}, limits, list(self.outputs))
            outcome = await asyncio.to_thread(
                run_process, target, timeout=self.settings.max_runtime_seconds, cancel=cancel
            )
            if outcome == "succeeded" and not cancel.is_set():
                with self.lock:
                    from reformat.schemas import ImageInfo

                    result = json.loads((directory / "result.json").read_text())
                    current = self.db.get_job(job.id, self.owner(job.id), include_expired=True)
                    if current and not result.get("error"):
                        image = ImageInfo.model_validate(result["image"]).model_dump()
                        self.db.update(
                            job.id, status=current.status, error=current.error, image=image
                        )
        except Exception:
            logger.exception("Preview generation failed; original and converted output retained")
        finally:
            with self.lock:
                self.active.pop(job.id, None)

    def owner(self, job_id):
        with self.db.connect() as connection:
            row = connection.execute("SELECT owner_hash FROM jobs WHERE id=?", (job_id,)).fetchone()
        return row[0] if row else ""
