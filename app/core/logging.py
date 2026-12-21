import json
import logging
import re
import time
from datetime import UTC, datetime
from urllib.parse import quote, unquote
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

LOGGER = logging.getLogger("barcode.requests")
REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")


def error_payload(
    code: str, message: str, request_id: str, details: object = None
) -> dict[str, object]:
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": request_id,
            "details": details,
        }
    }


class RequestContext:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.monotonic()
        incoming = Headers(scope=scope).get("X-Request-ID", "")
        request_id = incoming if REQUEST_ID.fullmatch(incoming) else uuid4().hex
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        status_code = 500
        response_bytes = 0
        first_audio_byte_ms = None
        is_audio = False
        connected = True
        finished = False

        async def observe_receive() -> Message:
            nonlocal connected
            message = await receive()
            if message["type"] == "http.disconnect":
                connected = False
            return message

        async def observe_send(message: Message) -> None:
            nonlocal \
                status_code, \
                response_bytes, \
                first_audio_byte_ms, \
                is_audio, \
                finished
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                response_headers["X-Request-ID"] = request_id
                status_code = message["status"]
                is_audio = response_headers.get("content-type", "").startswith(
                    "audio/pcm"
                )
            await send(message)
            if message["type"] == "http.response.body":
                size = len(message.get("body", b""))
                response_bytes += size
                if is_audio and size and first_audio_byte_ms is None:
                    first_audio_byte_ms = (time.monotonic() - started) * 1000
                finished = not message.get("more_body", False)

        try:
            raw = scope.get("raw_path")
            if (
                len(raw or scope["path"]) > 1024
                or sum(len(name) + len(value) for name, value in scope["headers"])
                > 8192
            ):
                state["error_code"] = "request_too_large"
                response = JSONResponse(
                    error_payload(
                        "request_too_large",
                        "Request headers or path exceed the limit",
                        request_id,
                    ),
                    status_code=431,
                )
                await response(scope, observe_receive, observe_send)
            else:
                if raw is not None and scope["path"].startswith("/api/v1/"):
                    # ASGI decodes %2F before routing. Preserve encoded slashes inside segments.
                    scope["path"] = "/".join(
                        quote(unquote(segment), safe=" ") if "%" in segment else segment
                        for segment in raw.decode("ascii", "surrogateescape").split("/")
                    )
                await self.app(scope, observe_receive, observe_send)
        except Exception:
            state.setdefault(
                "error_code", "internal_error" if connected else "client_disconnected"
            )
            raise
        finally:
            route = getattr(scope.get("route"), "path", None)
            speech = state.get("speech")
            record = {
                "timestamp": datetime.now(UTC).isoformat(),
                "level": "INFO",
                "request_id": request_id,
                "route": route,
                "method": scope["method"],
                "status_code": status_code,
                "device_id_hash": state.get("device_id_hash"),
                "barcode": state.get("barcode"),
                "product_result": state.get("product_result"),
                "cache_status": getattr(speech, "cache_status", None),
                "tts_provider": state.get("tts_provider"),
                "tts_first_chunk_ms": getattr(speech, "tts_first_chunk_ms", None),
                "tts_ms": getattr(speech, "tts_ms", None),
                "first_audio_byte_ms": first_audio_byte_ms,
                "response_bytes": response_bytes,
                "duration_ms": (time.monotonic() - started) * 1000,
                "stream_interrupted": is_audio and not finished,
                "error_code": state.get("error_code")
                or ("client_disconnected" if not finished and not connected else None),
            }
            LOGGER.info(json.dumps(record, ensure_ascii=True))
