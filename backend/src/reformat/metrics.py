"""Bounded, owner-free metrics from the single queue-owning application process."""

import json
import logging
import shutil
import stat
import time
from collections import Counter as Counts

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram
from prometheus_client.core import GaugeMetricFamily

logger = logging.getLogger(__name__)
OPERATIONS = ("image_to_image", "app_icons")
PHASES = ("upload", "inspect", "convert")
STATUSES = ("queued", "running", "succeeded", "partial", "failed", "cancelled", "interrupted")
RESULTS = ("succeeded", "failed", "cancelled", "interrupted", "timed_out")
FORMATS = ("none", "jpg", "png", "webp", "avif", "heic", "tiff", "bmp", "svg", "zip")


class Metrics:
    def __init__(self, service):
        self.service = service
        self.registry = CollectorRegistry()
        self.uploads = Counter(
            "reformat_uploads_total",
            "Accepted upload streams, before content validation",
            ["operation"],
            registry=self.registry,
        )
        self.upload_bytes = Counter(
            "reformat_upload_bytes_total",
            "Bytes in accepted upload streams",
            registry=self.registry,
        )
        self.jobs = Counter(
            "reformat_job_attempts_total",
            "Finished inspection/conversion attempts, including retries",
            ["operation", "phase", "format", "result"],
            registry=self.registry,
        )
        self.duration = Histogram(
            "reformat_job_duration_seconds",
            "Supervised attempt wall time, excluding queue wait",
            ["operation", "phase", "result"],
            buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 180),
            registry=self.registry,
        )
        self.downloads = Counter(
            "reformat_downloads_total",
            "Snapshot transfers; complete means final server send",
            ["kind", "result"],
            registry=self.registry,
        )
        self.download_bytes = Counter(
            "reformat_download_bytes_total",
            "Full snapshot bytes for completed transfers only",
            ["kind"],
            registry=self.registry,
        )
        self.cleanup_success = Gauge(
            "reformat_cleanup_last_success_timestamp_seconds",
            "Last successful expiration sweep",
            registry=self.registry,
        )
        self.cleanup_errors = Counter(
            "reformat_cleanup_errors_total",
            "Failed expiration sweeps",
            registry=self.registry,
        )
        for operation in OPERATIONS:
            self.uploads.labels(operation)
            for result in RESULTS:
                self.jobs.labels(operation, "inspect", "none", result)
                targets = ("zip",) if operation == "app_icons" else FORMATS[1:-1]
                for target in targets:
                    self.jobs.labels(operation, "convert", target, result)
        for kind in ("zip", "icon_pack", "image", "original"):
            for result in ("completed", "interrupted"):
                self.downloads.labels(kind, result)
            self.download_bytes.labels(kind)
        self.registry.register(self)

    def describe(self):
        # Never read SQLite or scan storage during registry registration.
        return []

    def attempt(self, job, result, seconds):
        operation = job.operation if job.operation in OPERATIONS else "other"
        phase = "convert" if job.phase == "convert" else "inspect"
        target = job.options.output_format if phase == "convert" and job.options else "none"
        target = target if target in FORMATS else "other"
        result = result if result in RESULTS else "failed"
        self.jobs.labels(operation, phase, target, result).inc()
        self.duration.labels(operation, phase, result).observe(seconds)

    @staticmethod
    def file_size(path):
        try:
            info = path.stat(follow_symlinks=False)
            return info.st_size if stat.S_ISREG(info.st_mode) else 0
        except FileNotFoundError:
            return 0  # Workers atomically replace files during a scrape.

    def stored_bytes(self):
        service = self.service
        sizes = dict.fromkeys(
            ("originals", "outputs", "previews", "metadata", "database", "downloads"), 0
        )
        for directory in service.storage.root.iterdir():
            if directory.is_symlink() or not directory.is_dir():
                continue
            sizes["originals"] += self.file_size(directory / "uploads/source")
            output = directory / "outputs"
            if output.is_dir() and not output.is_symlink():
                for file in output.iterdir():
                    sizes["previews" if file.name == "preview.png" else "outputs"] += (
                        self.file_size(file)
                    )
            for file in directory.iterdir():
                kind = "previews" if file.name.startswith("preview") else "metadata"
                sizes[kind] += self.file_size(file)
        for suffix in ("", "-wal", "-shm"):
            sizes["database"] += self.file_size(
                service.db.path.with_name(service.db.path.name + suffix)
            )
        downloads = service.storage.root.parent / "downloads"
        if downloads.is_dir() and not downloads.is_symlink():
            sizes["downloads"] = sum(self.file_size(file) for file in downloads.iterdir())
        return sizes

    def collect(self):
        try:
            with self.service.lock:
                with self.service.db.connect() as connection:
                    rows = connection.execute(
                        "SELECT j.operation,j.status,d.details FROM jobs j "
                        "LEFT JOIN job_details d ON d.job_id=j.id WHERE j.expires_at>?",
                        (time.time(),),
                    ).fetchall()
                counts = Counts()
                for row in rows:
                    details = json.loads(row["details"] or "{}")
                    operation = row["operation"] if row["operation"] in OPERATIONS else "other"
                    phase = details.get("phase", "inspect")
                    phase = phase if phase in PHASES else "other"
                    status = row["status"] if row["status"] in STATUSES else "other"
                    counts[operation, phase, status] += 1
                active = len(self.service.active)
                estimates = len(self.service.estimate_pending)
                sizes = self.stored_bytes()
                free = shutil.disk_usage(self.service.storage.root).free
            jobs = GaugeMetricFamily(
                "reformat_jobs",
                "Current unexpired retained jobs",
                labels=["operation", "phase", "status"],
            )
            for operation in OPERATIONS:
                for phase in PHASES:
                    for status in STATUSES:
                        jobs.add_metric(
                            [operation, phase, status], counts.pop((operation, phase, status), 0)
                        )
            for labels, count in counts.items():
                jobs.add_metric(list(labels), count)
            yield jobs
            yield GaugeMetricFamily(
                "reformat_workers_active",
                "Claimed shared process slots, including estimates and preview repair",
                value=active,
            )
            yield GaugeMetricFamily(
                "reformat_worker_capacity",
                "Configured shared child-process concurrency",
                value=self.service.settings.max_workers,
            )
            yield GaugeMetricFamily(
                "reformat_estimates_pending", "Pending size estimates", value=estimates
            )
            storage = GaugeMetricFamily(
                "reformat_storage_bytes",
                "Actual managed file bytes at scrape time, not PVC capacity",
                labels=["kind"],
            )
            for kind, size in sizes.items():
                storage.add_metric([kind], size)
            yield storage
            yield GaugeMetricFamily(
                "reformat_storage_free_bytes",
                "Free bytes on the shared data filesystem, not an app quota",
                value=free,
            )
            yield GaugeMetricFamily(
                "reformat_storage_reserve_bytes",
                "Configured minimum free disk floor",
                value=self.service.settings.min_free_disk_bytes,
            )
            success = 1
        except Exception:
            logger.exception("Metrics snapshot failed")
            success = 0
        yield GaugeMetricFamily(
            "reformat_metrics_collection_success",
            "Whether SQLite/storage snapshot collection succeeded",
            value=success,
        )
