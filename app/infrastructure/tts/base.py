from collections.abc import AsyncGenerator
from typing import Protocol


class TTSAdapter(Protocol):
    name: str
    version: str

    def stream_pcm(
        self, text: str, voice: str, rate: int
    ) -> AsyncGenerator[bytes, None]: ...
