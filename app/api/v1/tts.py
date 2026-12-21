from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response, StreamingResponse

from app.api.dependencies import SpeechDep, device_auth
from app.api.pcm import PCM_RESPONSES, fallback_pcm, prepare_pcm, track_speech
from app.core.errors import AppError
from app.schemas import ErrorResponse, TTSRequest

router = APIRouter(tags=["device"], dependencies=[Depends(device_auth)])


@router.post(
    "/api/v1/tts",
    response_class=StreamingResponse,
    responses={
        **PCM_RESPONSES,
        401: {"model": ErrorResponse, "description": "Invalid device key"},
        422: {"model": ErrorResponse, "description": "Invalid speech text"},
        429: {"model": ErrorResponse, "description": "Device rate limit exceeded"},
    },
)
async def text_to_speech(
    request: Request, payload: TTSRequest, service: SpeechDep
) -> Response:
    state = track_speech(request, service)
    try:
        stream = service.stream_uncached(payload.text, state)
        return await prepare_pcm(request, stream, state, "speech_generated")
    except AppError as exc:
        return await fallback_pcm(request, service, exc.code)
