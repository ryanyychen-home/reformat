import asyncio
import fcntl
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from prometheus_client import start_http_server

from reformat.api.downloads import DownloadCompletionMiddleware
from reformat.api.guards import RateLimits, guard
from reformat.api.images import router as images_router
from reformat.api.routes import router
from reformat.config import Settings
from reformat.conversions.codecs import supported_outputs
from reformat.jobs.cleanup import cleanup
from reformat.jobs.service import JobService
from reformat.metrics import Metrics
from reformat.storage.database import Database
from reformat.storage.files import JobStorage

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = settings
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        with (settings.data_dir / ".application.lock").open("a") as lockfile:
            try:
                fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError(
                    "This data directory already has an application owner; "
                    "use one replica and one Uvicorn worker"
                ) from None
            app.state.db = Database(settings.data_dir / "reformat.sqlite3")
            app.state.db.initialize()
            app.state.storage = JobStorage(settings.data_dir / "jobs")

            app.state.rate_limits = RateLimits()
            outputs = await asyncio.to_thread(supported_outputs)
            app.state.service = JobService(app.state.db, app.state.storage, settings, outputs)
            app.state.service.metrics = Metrics(app.state.service)
            exporter = None
            if settings.metrics_enabled:
                exporter = start_http_server(
                    settings.metrics_port,
                    addr=settings.metrics_host,
                    registry=app.state.service.metrics.registry,
                )
            dispatcher = asyncio.create_task(app.state.service.dispatch())

            def expire():
                with app.state.service.lock:
                    cleanup(
                        app.state.db, app.state.storage, active_ids=set(app.state.service.active)
                    )

            async def sweep():
                while True:
                    try:
                        await asyncio.to_thread(expire)
                        app.state.service.metrics.cleanup_success.set_to_current_time()
                    except Exception:
                        app.state.service.metrics.cleanup_errors.inc()
                        logger.exception("Temporary storage cleanup failed; will retry")
                    await asyncio.sleep(settings.cleanup_interval_seconds)

            task = asyncio.create_task(sweep())
            try:
                yield
            finally:
                dispatcher.cancel()
                with suppress(asyncio.CancelledError):
                    await dispatcher
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
                if exporter:
                    server, thread = exporter
                    await asyncio.to_thread(server.shutdown)
                    server.server_close()
                    await asyncio.to_thread(thread.join, 5)

    app = FastAPI(
        title="re.fmt API",
        version="0.1.0",
        lifespan=lifespan,
        max_body_size=max(settings.max_upload_bytes, 65536),
    )

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.middleware("http")(guard)
    app.include_router(router)
    app.include_router(images_router)
    if settings.frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=settings.frontend_dir, html=True), name="frontend")
    app.add_middleware(DownloadCompletionMiddleware)
    return app


app = create_app()
