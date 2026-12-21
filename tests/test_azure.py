import httpx

from app.infrastructure.tts.azure import AzureTTSAdapter


async def test_azure_pcm_alignment_and_ssml_escaping():
    class Audio(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"a"
            yield b"bcd"
            yield b"e"
            yield b"f"

    def synthesize(request):
        assert request.url.host == "test.tts.speech.microsoft.com"
        assert request.headers["X-Microsoft-OutputFormat"] == "raw-16khz-16bit-mono-pcm"
        assert b"&lt;foo&gt; &amp;" in request.content
        assert b'rate="+10%"' in request.content
        return httpx.Response(200, stream=Audio())

    async with httpx.AsyncClient(transport=httpx.MockTransport(synthesize)) as client:
        adapter = AzureTTSAdapter(client, "test", "fake-key")
        chunks = [
            chunk
            async for chunk in adapter.stream_pcm("<foo> &", "zh-CN-XiaoxiaoNeural", 10)
        ]
        assert chunks == [b"abcd", b"ef"]
