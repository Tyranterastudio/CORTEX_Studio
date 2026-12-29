import logging
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tyrantera.core.errors import error_response
from tyrantera.core.logging import request_id

logger = logging.getLogger(__name__)
access_log = logging.getLogger("tyrantera.access")
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


class RequestGuard:
    """Bounds request size, rejects cross-site writes, answers for what crashes, and logs
    every request with an id.

    The session cookie is SameSite=Lax; the Origin check is a second layer against CSRF.
    Requests without an Origin header (curl, server-to-server) are not browser cross-site writes.
    """

    def __init__(self, app: ASGIApp, *, max_bytes: int, allowed_origins: list[str]) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.allowed_origins = set(allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        current = uuid.uuid4().hex
        request_id.set(current)
        started = time.perf_counter()
        status: int | None = None

        async def send_logged(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-Id"] = current
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "same-origin"
                headers["X-Frame-Options"] = "DENY"
            await send(message)

        try:
            await self._guarded(scope, receive, send_logged)
        except Exception:
            logger.exception("unhandled error", extra={"path": scope["path"]})
            if status is None:
                response = error_response(500, "internal_error", "Something failed on the server.")
                await response(scope, receive, send_logged)
            raise
        else:
            # The caller left before there was an answer.
            status = status or 499
        finally:
            access_log.info(
                "request",
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status or 500,
                    # Uvicorn puts the caller's address here when a proxy it trusts names it.
                    "client": (scope.get("client") or [None])[0],
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )

    async def _guarded(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["method"] not in UNSAFE:
            await self.app(scope, receive, send)
            return

        origin = Headers(scope=scope).get("origin")
        if origin is not None and origin not in self.allowed_origins:
            response = error_response(
                403, "origin_not_allowed", "This origin is not allowed to make changes."
            )
            await response(scope, receive, send)
            return

        # Read the body here so chunked uploads are bounded too, not only Content-Length ones.
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            if len(body) > self.max_bytes:
                response = error_response(
                    413, "request_too_large", f"The request is over {self.max_bytes:,} bytes."
                )
                await response(scope, receive, send)
                return
            if not message.get("more_body", False):
                break

        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)
