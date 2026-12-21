from collections.abc import AsyncGenerator

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.types import Receive, Scope, Send

from app.api.dependencies import BarcodeParam, RepositoryDep, SpeechDep, device_auth
from app.application.product_service import find_product
from app.application.speech_service import SpeechState
from app.core.errors import AppError
from app.domain.speech import CHANNELS, ENCODING, SAMPLE_RATE
from app.schemas import ErrorResponse, ProductLookup

PCM_MEDIA_TYPE = "audio/pcm; rate=16000; channels=1; format=s16le"
router = APIRouter(
    prefix="/api/v1/products",
    tags=["device"],
    dependencies=[Depends(device_auth)],
    responses={
        401: {"model": ErrorResponse, "description": "Invalid device key"},
        422: {"model": ErrorResponse, "description": "Invalid barcode"},
        429: {"model": ErrorResponse, "description": "Device rate limit exceeded"},
    },
)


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


@router.get(
    "/{barcode}",
    responses={
        404: {"model": ErrorResponse, "description": "Product not found or inactive"}
    },
)
async def lookup(
    request: Request, barcode: BarcodeParam, repo: RepositoryDep
) -> ProductLookup:
    product = await find_product(repo, barcode)
    request.state.product_result = "product_found"
    return ProductLookup.from_product(product)


async def first_chunk(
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


@router.get(
    "/{barcode}/speech",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {
                "audio/pcm": {"schema": {"type": "string", "format": "binary"}}
            },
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
    },
)
async def speech(
    request: Request, barcode: BarcodeParam, repo: RepositoryDep, service: SpeechDep
) -> Response:
    state = SpeechState()
    request.state.speech = state
    request.state.tts_provider = service.tts.name
    try:
        product = await find_product(repo, barcode)
        request.state.product_result = "product_found"
        stream = service.stream(product, state)
        try:
            first = await first_chunk(request, stream)
        except BaseException:
            with anyio.CancelScope(shield=True):
                await stream.aclose()
            raise
        if first is None:
            with anyio.CancelScope(shield=True):
                await stream.aclose()
            request.state.error_code = "client_disconnected"
            return Response(status_code=499)
        return PCMResponse(first, stream, request, "product_found", state.cache_status)
    except SQLAlchemyError:
        result = "dependency_unavailable"
    except AppError as exc:
        result = exc.code
    request.state.error_code = result
    if not hasattr(request.state, "product_result"):
        request.state.product_result = result
    fallback = service.fallback(result)
    return PCMResponse(await anext(fallback), fallback, request, result, "bypass")
