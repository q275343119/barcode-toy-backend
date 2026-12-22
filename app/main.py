import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.admin_products import router as admin_router
from app.api.v1.pending_barcodes import router as pending_barcodes_router
from app.api.v1.products import router as device_router
from app.api.v1.tts import router as tts_router
from app.application.speech_service import SpeechService
from app.core.config import Settings
from app.core.errors import AppError
from app.core.logging import LOGGER, RequestContext, error_payload
from app.core.security import AccessControl
from app.infrastructure.cache.file_audio_cache import FileAudioCache
from app.infrastructure.database.repositories import ProductRepository
from app.infrastructure.database.session import make_engine
from app.infrastructure.tts.base import TTSAdapter
from app.infrastructure.tts.fake import FakeTTSAdapter
from app.infrastructure.tts.sherpa import SherpaTTSAdapter


def create_app(
    settings: Settings | None = None, *, adapter: TTSAdapter | None = None
) -> FastAPI:
    config = settings or Settings()
    engine = make_engine(config)
    cache = FileAudioCache(
        config.audio_cache_dir, config.cache_max_bytes, config.cache_max_age_seconds
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if not LOGGER.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("%(message)s"))
            LOGGER.addHandler(handler)
        LOGGER.propagate = False
        LOGGER.setLevel(config.log_level)
        cache.directory.mkdir(parents=True, exist_ok=True)
        cache.check_writable()
        for temporary in cache.directory.glob("*/*/*.tmp"):
            temporary.unlink(missing_ok=True)
        cache.prune()
        local_tts = None
        try:
            tts = adapter
            if tts is None:
                if config.tts_provider == "sherpa":
                    local_tts = await asyncio.to_thread(SherpaTTSAdapter, config)
                    tts = local_tts
                else:
                    tts = FakeTTSAdapter()
            app.state.products = ProductRepository(engine)
            app.state.access = AccessControl(config)
            app.state.speech = SpeechService(config, cache, tts)
            yield
        finally:
            if local_tts is not None:
                await asyncio.to_thread(local_tts.close)
            await engine.dispose()

    public_docs = config.app_env != "production"
    app = FastAPI(
        title="Barcode Toy Backend",
        version="0.1.0",
        lifespan=lifespan,
        openapi_url="/openapi.json" if public_docs else None,
    )
    app.add_middleware(RequestContext)
    app.include_router(admin_router)
    app.include_router(pending_barcodes_router)
    app.include_router(device_router)
    app.include_router(tts_router)
    app.mount(
        "/admin",
        StaticFiles(directory=Path(__file__).with_name("admin"), html=True),
        name="admin",
    )

    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError) -> JSONResponse:
        request.state.error_code = exc.code
        if exc.code in {"product_not_found", "product_inactive"}:
            request.state.product_result = exc.code
        return JSONResponse(
            error_payload(exc.code, exc.message, request.state.request_id),
            status_code=exc.status,
            headers=exc.headers,
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        return await app_error(
            request, AppError(503, "dependency_unavailable", "Database is unavailable")
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {"loc": e["loc"], "type": e["type"], "msg": e["msg"]} for e in exc.errors()
        ]
        code = (
            "invalid_barcode"
            if any(e["loc"] == ("body", "barcode") for e in exc.errors())
            else "validation_error"
        )
        request.state.error_code = code
        return JSONResponse(
            error_payload(code, "Invalid request", request.state.request_id, errors),
            status_code=422,
        )

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(
        "/readyz", responses={503: {"description": "Database or cache unavailable"}}
    )
    async def readiness(request: Request) -> dict[str, str]:
        try:
            async with engine.connect() as connection:
                await connection.execute(text("SELECT id FROM products LIMIT 1"))
                await connection.execute(
                    text("SELECT barcode FROM pending_barcodes LIMIT 1")
                )
            cache.check_writable()
        except OSError as exc:
            raise AppError(
                503, "dependency_unavailable", "Cache directory is unavailable"
            ) from exc
        service: SpeechService = request.app.state.speech
        return {"status": "ready", "tts_provider": service.tts.name}

    return app


app = create_app()
