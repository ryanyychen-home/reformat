"""Delete outputs only after the outermost ASGI send completes a full response."""

import asyncio
import logging

from fastapi.responses import FileResponse

logger = logging.getLogger(__name__)


class FullDownloadResponse(FileResponse):
    async def __call__(self, scope, receive, send):
        # A partial/range response must never consume an output. Serve full transfers only.
        scope = dict(scope)
        scope["headers"] = [
            (key, value)
            for key, value in scope.get("headers", [])
            if key.lower() not in (b"range", b"if-range")
        ]
        scope["extensions"] = {
            key: value
            for key, value in scope.get("extensions", {}).items()
            if key != "http.response.pathsend"
        }
        await super().__call__(scope, receive, send)


class DownloadCompletionMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        completed = False
        status = 0

        async def observe(message):
            nonlocal completed, status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                completed = status == 200 and scope["method"] in ("GET", "POST")

        try:
            await self.app(scope, receive, observe)
        finally:
            callback = scope.get("reformat.download_complete")
            if callback:
                try:
                    await asyncio.to_thread(callback, completed)
                except Exception:
                    logger.exception("Download cleanup failed; expiration cleanup will retry")
