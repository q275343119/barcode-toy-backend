from collections.abc import AsyncGenerator
from xml.sax.saxutils import escape, quoteattr

import httpx

from app.core.errors import AppError


class AzureTTSAdapter:
    name = "azure"
    version = "rest-v1"

    def __init__(self, client: httpx.AsyncClient, region: str, key: str) -> None:
        self.client = client
        self.url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
        self.key = key

    async def stream_pcm(
        self, text: str, voice: str, rate: int
    ) -> AsyncGenerator[bytes, None]:
        ssml = (
            '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="zh-CN">'
            f'<voice name={quoteattr(voice)}><prosody rate="{rate:+d}%">'
            f"{escape(text)}</prosody></voice></speak>"
        )
        headers = {
            "Ocp-Apim-Subscription-Key": self.key,
            "X-Microsoft-OutputFormat": "raw-16khz-16bit-mono-pcm",
            "Content-Type": "application/ssml+xml",
            "User-Agent": "barcode-toy-backend",
        }
        pending = b""
        try:
            async with self.client.stream(
                "POST", self.url, headers=headers, content=ssml.encode()
            ) as response:
                response.raise_for_status()
                async for data in response.aiter_bytes():
                    data = pending + data
                    end = len(data) & ~1
                    for offset in range(0, end, 4096):
                        yield data[offset : min(offset + 4096, end)]
                    pending = data[end:]
        except httpx.TimeoutException as exc:
            raise AppError(503, "tts_timeout", "Speech synthesis timed out") from exc
        except httpx.HTTPError as exc:
            raise AppError(
                503, "audio_generation_failed", "Speech provider failed"
            ) from exc
        if pending:
            raise AppError(503, "audio_generation_failed", "Incomplete PCM sample")
