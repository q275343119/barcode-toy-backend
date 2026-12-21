from typing import Annotated, cast
from urllib.parse import unquote

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.application.speech_service import SpeechService
from app.core.errors import AppError
from app.core.security import AccessControl
from app.domain.product import clean_barcode
from app.infrastructure.database.repositories import ProductRepository

Bearer = Annotated[
    HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
]


async def device_auth(request: Request, token: Bearer) -> None:
    cast(AccessControl, request.app.state.access).check(request, token, "device")


async def admin_auth(request: Request, token: Bearer) -> None:
    cast(AccessControl, request.app.state.access).check(request, token, "admin")


def get_barcode(request: Request, barcode: str) -> str:
    try:
        normalized = clean_barcode(unquote(barcode))
    except ValueError as exc:
        raise AppError(422, "invalid_barcode", str(exc)) from exc
    request.state.barcode = normalized
    return normalized


def repository(request: Request) -> ProductRepository:
    return cast(ProductRepository, request.app.state.products)


def speech_service(request: Request) -> SpeechService:
    return cast(SpeechService, request.app.state.speech)


BarcodeParam = Annotated[str, Depends(get_barcode)]
RepositoryDep = Annotated[ProductRepository, Depends(repository)]
SpeechDep = Annotated[SpeechService, Depends(speech_service)]
