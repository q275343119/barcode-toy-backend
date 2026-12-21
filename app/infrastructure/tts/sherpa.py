import asyncio
import hashlib
import shutil
import subprocess
from collections.abc import AsyncGenerator
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import sherpa_onnx  # type: ignore[import-untyped]

from app.core.config import Settings
from app.core.errors import AppError
from app.domain.speech import BYTES_PER_SECOND, SAMPLE_RATE
from app.infrastructure.cache.file_audio_cache import CHUNK_SIZE

MODEL_FILES = (
    "model.onnx",
    "lexicon.txt",
    "tokens.txt",
    "date.fst",
    "number.fst",
    "phone.fst",
)


class SherpaTTSAdapter:
    name = "sherpa-onnx"

    def __init__(self, settings: Settings) -> None:
        directory = settings.tts_model_dir
        missing = [name for name in MODEL_FILES if not (directory / name).is_file()]
        if missing:
            raise RuntimeError(
                f"Missing sherpa-onnx model files in {directory}: {', '.join(missing)}"
            )
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            raise RuntimeError("FFmpeg must be on PATH for sherpa-onnx TTS")
        self.ffmpeg = ffmpeg
        self.timeout = settings.tts_timeout_seconds
        self.max_seconds = settings.max_speech_seconds

        fingerprint = hashlib.sha256()
        for name in MODEL_FILES:
            with (directory / name).open("rb") as file:
                fingerprint.update(hashlib.file_digest(file, "sha256").digest())
        self.version = f"{sherpa_onnx.__version__}:pcm-v1:{fingerprint.hexdigest()}"
        model, lexicon, tokens, *rules = (str(directory / name) for name in MODEL_FILES)
        config = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=model,
                    lexicon=lexicon,
                    tokens=tokens,
                ),
                provider="cpu",
                num_threads=settings.tts_num_threads,
            ),
            rule_fsts=",".join(rules),
        )
        if not config.validate():
            raise RuntimeError("Invalid sherpa-onnx model configuration")
        self.engine = sherpa_onnx.OfflineTts(config)
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sherpa-tts")

    def close(self) -> None:
        self.worker.shutdown(wait=True, cancel_futures=True)

    async def stream_pcm(
        self, text: str, voice: str, rate: int
    ) -> AsyncGenerator[bytes, None]:
        loop = asyncio.get_running_loop()
        pcm = await loop.run_in_executor(
            self.worker, self._synthesize, text, voice, rate
        )
        for offset in range(0, len(pcm), CHUNK_SIZE):
            yield pcm[offset : offset + CHUNK_SIZE]

    def _synthesize(self, text: str, voice: str, rate: int) -> bytes:
        # Named voices from the former provider use the local model's default speaker.
        speaker = int(voice) if voice.isdecimal() else 0
        if speaker >= self.engine.num_speakers:
            raise AppError(503, "audio_generation_failed", "Unknown local TTS speaker")
        generation = sherpa_onnx.GenerationConfig()
        generation.sid = speaker
        generation.speed = 1 + rate / 100

        try:
            audio = self.engine.generate(text, generation)
            samples = np.asarray(audio.samples, dtype="<f4")
            if (
                audio.sample_rate <= 0
                or not 0 < samples.size <= audio.sample_rate * self.max_seconds
            ):
                raise AppError(
                    503, "audio_generation_failed", "Invalid TTS output duration"
                )
            result = subprocess.run(
                [
                    self.ffmpeg,
                    "-v",
                    "error",
                    "-f",
                    "f32le",
                    "-ar",
                    str(audio.sample_rate),
                    "-ac",
                    "1",
                    "-i",
                    "pipe:0",
                    "-f",
                    "s16le",
                    "-ar",
                    str(SAMPLE_RATE),
                    "-ac",
                    "1",
                    "pipe:1",
                ],
                input=samples.tobytes(),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise AppError(503, "tts_timeout", "PCM conversion timed out") from exc
        except (RuntimeError, subprocess.CalledProcessError, OSError) as exc:
            raise AppError(
                503, "audio_generation_failed", "Local speech synthesis failed"
            ) from exc
        pcm = result.stdout
        if not pcm or len(pcm) % 2 or len(pcm) > BYTES_PER_SECOND * self.max_seconds:
            raise AppError(503, "audio_generation_failed", "Invalid PCM output")
        return pcm
