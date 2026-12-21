import asyncio
import math
import struct
from collections.abc import AsyncGenerator

from app.domain.speech import SAMPLE_RATE


def tone(frequency: int, milliseconds: int) -> bytes:
    count = SAMPLE_RATE * milliseconds // 1000
    return b"".join(
        struct.pack(
            "<h",
            round(
                6500
                * math.sin(2 * math.pi * frequency * i / SAMPLE_RATE)
                * min(1, i / 160, (count - i) / 160)
            ),
        )
        for i in range(count)
    )


class FakeTTSAdapter:
    name = "fake"
    version = "tone-v1"

    async def stream_pcm(
        self, text: str, voice: str, rate: int
    ) -> AsyncGenerator[bytes, None]:
        freq = 380 + sum(ord(c) for c in f"{text}{voice}{rate}") % 360
        chunk = tone(freq, 100)
        for _ in range(5):
            await asyncio.sleep(0)
            yield chunk
