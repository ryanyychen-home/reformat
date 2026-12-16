import time
from collections import OrderedDict
from ipaddress import ip_address, ip_network
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse


class RateLimits:
    def __init__(self):
        self.clients = OrderedDict()

    def allow(self, key, limit):
        minute = int(time.monotonic() / 60)
        count, window = self.clients.pop(key, (0, minute))
        count = count + 1 if minute == window else 1
        self.clients[key] = (count, minute)
        while len(self.clients) > 10_000:
            self.clients.popitem(last=False)
        return count <= limit


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    try:
        address = ip_address(peer)
        networks = request.app.state.settings.trusted_proxy_networks.split(",")
        if any(address in ip_network(value.strip()) for value in networks if value.strip()):
            # Only enable behind the restricted Traefik ingress and Cloudflare tunnel.
            return str(ip_address(request.headers.get("cf-connecting-ip", peer)))
    except ValueError:
        pass
    return peer


async def guard(request: Request, call_next):
    if request.url.path.startswith("/api"):
        settings = request.app.state.settings
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if (origin and urlsplit(origin).netloc != request.url.netloc) or request.headers.get(
                "sec-fetch-site"
            ) in ("cross-site", "same-site"):
                return JSONResponse({"detail": "Cross-origin requests are not allowed"}, 403)
        ip = client_ip(request)
        upload = request.url.path == "/api/images" and request.method == "POST"
        limit = settings.max_uploads_per_minute if upload else settings.max_requests_per_minute
        if not request.app.state.rate_limits.allow((ip, upload), limit):
            return JSONResponse(
                {"detail": "Too many requests; try again shortly"},
                429,
                headers={"Retry-After": "60"},
            )
    return await call_next(request)
