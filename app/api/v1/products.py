from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.dependencies import BarcodeParam, RepositoryDep, SpeechDep, device_auth
from app.api.pcm import PCM_RESPONSES, fallback_pcm, prepare_pcm, track_speech
from app.application.product_service import find_product
from app.core.errors import AppError
from app.domain.speech import speech_text
from app.schemas import ErrorResponse, ProductLookup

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


@router.get(
    "/{barcode}/speech", response_class=StreamingResponse, responses=PCM_RESPONSES
)
async def speech(
    request: Request, barcode: BarcodeParam, repo: RepositoryDep, service: SpeechDep
) -> Response:
    state = track_speech(request, service)
    try:
        product = await find_product(repo, barcode)
        request.state.product_result = "product_found"
        stream = service.stream_text(speech_text(product), state, voice=product.voice)
        return await prepare_pcm(request, stream, state, "product_found")
    except SQLAlchemyError:
        result = "dependency_unavailable"
    except AppError as exc:
        result = exc.code
    if result == "product_not_found":
        try:
            await repo.record_unknown_scan(barcode)
        except SQLAlchemyError:
            request.state.error_code = "pending_barcode_write_failed"
    if not hasattr(request.state, "product_result"):
        request.state.product_result = result
    return await fallback_pcm(request, service, result)
