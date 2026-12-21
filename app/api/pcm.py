from collections.abc import AsyncGenerator
from typing import Any

import anyio
from fastapi import Request
from fastapi.responses import Response, StreamingResponse
from starlette.types import Receive, Scope, Send

from app.application.speech_service import SpeechService, SpeechState
from app.core.errors import AppError
from app.domain.speech import CHANNELS, ENCODING, SAMPLE_RATE
from app.schemas import ErrorResponse

PCM_MEDIA_TYPE = "audio/pcm; rate=16000; channels=1; format=s16le"

PCM_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "content": {"audio/pcm": {"schema": {"type": "string", "format": "binary"}}},
        "headers": {
            name: {"schema": {"type": "string"}}
            for name in (
                "X-Audio-Encoding",
                "X-Audio-Sample-Rate",
                "X-Audio-Channels",
                "X-Result",
                "X-Cache",
                "X-Request-ID",
            )
        },
        "description": "16 kHz mono signed 16-bit little-endian PCM",
    },
    503: {"model": ErrorResponse, "description": "No playable audio is available"},
}


class PCMResponse(StreamingResponse):
    def __init__(
        self,
        first: bytes,
        stream: AsyncGenerator[bytes, None],
        request: Request,
        result: str,
        cache_status: str,
    ) -> None:
        self.stream = stream

        async def body() -> AsyncGenerator[bytes, None]:
            yield first
            try:
                async for chunk in stream:
                    yield chunk
            except AppError as exc:
                request.state.error_code = exc.code
                raise RuntimeError("PCM stream interrupted") from None

        super().__init__(
            body(),
            media_type=PCM_MEDIA_TYPE,
            headers={
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
                "X-Audio-Encoding": ENCODING,
                "X-Audio-Sample-Rate": str(SAMPLE_RATE),
                "X-Audio-Channels": str(CHANNELS),
                "X-Result": result,
                "X-Cache": cache_status,
            },
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self.stream.aclose()


async def _first_chunk(
    request: Request, stream: AsyncGenerator[bytes, None]
) -> bytes | None:
    first = None
    error = None
    with anyio.CancelScope() as scope:

        async def watch_disconnect() -> None:
            while (await request.receive())["type"] != "http.disconnect":
                pass
            scope.cancel()

        async with anyio.create_task_group() as group:
            group.start_soon(watch_disconnect)
            try:
                first = await anext(stream)
            except AppError as exc:
                error = exc
            finally:
                group.cancel_scope.cancel()
    if error is not None:
        raise error
    return first


def track_speech(request: Request, service: SpeechService) -> SpeechState:
    state = SpeechState()
    request.state.speech = state
    request.state.tts_provider = service.tts.name
    return state


async def prepare_pcm(
    request: Request,
    stream: AsyncGenerator[bytes, None],
    state: SpeechState,
    result: str,
) -> Response:
    response = None
    try:
        first = await _first_chunk(request, stream)
        if first is not None:
            response = PCMResponse(first, stream, request, result, state.cache_status)
            return response
        request.state.error_code = "client_disconnected"
        return Response(status_code=499)
    finally:
        if response is None:
            with anyio.CancelScope(shield=True):
                await stream.aclose()


async def fallback_pcm(
    request: Request, service: SpeechService, code: str
) -> PCMResponse:
    request.state.error_code = code
    stream = service.fallback(code)
    return PCMResponse(await anext(stream), stream, request, code, "bypass")
