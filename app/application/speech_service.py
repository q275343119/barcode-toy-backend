import asyncio
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass

from app.core.config import Settings
from app.core.errors import AppError
from app.domain.speech import BYTES_PER_SECOND
from app.infrastructure.cache.file_audio_cache import (
    CHUNK_SIZE,
    FileAudioCache,
    cache_key,
)
from app.infrastructure.tts.base import TTSAdapter


@dataclass
class SpeechState:
    cache_status: str = "bypass"
    tts_first_chunk_ms: float | None = None
    tts_ms: float | None = None


class SpeechService:
    def __init__(
        self, settings: Settings, cache: FileAudioCache, tts: TTSAdapter
    ) -> None:
        self.settings = settings
        self.cache = cache
        self.tts = tts
        self.max_bytes = BYTES_PER_SECOND * settings.max_speech_seconds

    def fallback(self, code: str) -> AsyncGenerator[bytes, None]:
        name = (
            code
            if code in {"product_not_found", "product_inactive"}
            else "service_error"
        )
        try:
            pcm = (self.settings.static_audio_dir / f"{name}.pcm").read_bytes()
            if not pcm or len(pcm) % 2 or len(pcm) > self.max_bytes:
                raise ValueError("Invalid static audio")
        except (OSError, ValueError) as exc:
            status = 503
            error_code = (
                code
                if code not in {"product_not_found", "product_inactive"}
                else "fallback_unavailable"
            )
            raise AppError(status, error_code, "Fallback audio is unavailable") from exc

        async def stream() -> AsyncGenerator[bytes, None]:
            for offset in range(0, len(pcm), CHUNK_SIZE):
                yield pcm[offset : offset + CHUNK_SIZE]

        return stream()

    def stream_uncached(
        self, text: str, state: SpeechState
    ) -> AsyncGenerator[bytes, None]:
        return self._generate(
            text, self.settings.default_voice, self.settings.default_speech_rate, state
        )

    async def stream_text(
        self, text: str, state: SpeechState, *, voice: str | None = None
    ) -> AsyncGenerator[bytes, None]:
        voice = voice or self.settings.default_voice
        rate = self.settings.default_speech_rate
        key = cache_key(text, voice, rate, self.tts.name, self.tts.version)
        try:
            with self.cache.lock(key) as lock:
                async with lock:
                    cached = self.cache.open(key, self.max_bytes)
                    if cached is None:
                        state.cache_status = "miss"
                        with self.cache.writer(key) as file:
                            async with aclosing(
                                self._generate(text, voice, rate, state)
                            ) as stream:
                                async for chunk in stream:
                                    file.write(chunk)
                                    yield chunk
                        return
                state.cache_status = "hit"
                with cached:
                    while chunk := cached.read(CHUNK_SIZE):
                        yield chunk
        except OSError as exc:
            raise AppError(
                503, "cache_unavailable", "Audio cache is unavailable"
            ) from exc

    async def _generate(
        self, text: str, voice: str, rate: int, state: SpeechState
    ) -> AsyncGenerator[bytes, None]:
        started = time.monotonic()
        deadline = asyncio.get_running_loop().time() + self.settings.tts_timeout_seconds
        size = 0
        try:
            async with aclosing(self.tts.stream_pcm(text, voice, rate)) as stream:
                while True:
                    try:
                        async with asyncio.timeout_at(deadline):
                            chunk = await anext(stream)
                    except StopAsyncIteration:
                        break
                    if not chunk:
                        continue
                    if len(chunk) % 2 or size + len(chunk) > self.max_bytes:
                        raise AppError(
                            503, "audio_generation_failed", "Invalid PCM stream"
                        )
                    if size == 0:
                        state.tts_first_chunk_ms = (time.monotonic() - started) * 1000
                    size += len(chunk)
                    yield chunk
            if not size:
                raise AppError(503, "audio_generation_failed", "Empty PCM stream")
        except TimeoutError as exc:
            raise AppError(503, "tts_timeout", "Speech synthesis timed out") from exc
        finally:
            state.tts_ms = (time.monotonic() - started) * 1000
