from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.core.errors import AppError
from app.infrastructure.tts import sherpa


@pytest.fixture
def local_adapter(tmp_path, monkeypatch):
    for name in sherpa.MODEL_FILES:
        (tmp_path / name).write_bytes(b"model fixture")
    monkeypatch.setattr(sherpa.shutil, "which", lambda _: "ffmpeg")
    generated = []

    def generate(text, options):
        generated.append((text, options.sid, options.speed))
        return SimpleNamespace(samples=[0.1] * 20, sample_rate=44100)

    monkeypatch.setattr(
        sherpa.sherpa_onnx,
        "OfflineTts",
        lambda _: SimpleNamespace(num_speakers=1, generate=generate),
    )
    adapter = sherpa.SherpaTTSAdapter(Settings(tts_model_dir=tmp_path))
    try:
        yield adapter, generated
    finally:
        adapter.close()


async def test_sherpa_synthesizes_and_chunks_pcm(local_adapter, monkeypatch):
    adapter, generated = local_adapter
    expected = b"\x00\x10" * 3000

    def convert(argv, **kwargs):
        assert argv == [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "f32le",
            "-ar",
            "44100",
            "-ac",
            "1",
            "-i",
            "pipe:0",
            "-f",
            "s16le",
            "-ar",
            "16000",
            "-ac",
            "1",
            "pipe:1",
        ]
        assert len(kwargs["input"]) == 20 * 4
        return SimpleNamespace(stdout=expected)

    monkeypatch.setattr(sherpa.subprocess, "run", convert)
    chunks = [
        chunk async for chunk in adapter.stream_pcm("可口可乐，三元五角", "0", 20)
    ]

    assert generated == [("可口可乐，三元五角", 0, pytest.approx(1.2))]
    assert [len(chunk) for chunk in chunks] == [4096, 1904]
    assert b"".join(chunks) == expected


async def test_conversion_failure_has_playable_error_code(local_adapter, monkeypatch):
    adapter, _ = local_adapter

    def convert(*_args, **_kwargs):
        raise sherpa.subprocess.CalledProcessError(1, "ffmpeg")

    monkeypatch.setattr(sherpa.subprocess, "run", convert)
    with pytest.raises(AppError) as error:
        await anext(adapter.stream_pcm("你好", "0", 0))

    assert error.value.code == "audio_generation_failed"


def test_missing_model_reports_required_assets(tmp_path):
    with pytest.raises(
        RuntimeError, match="Missing sherpa-onnx model files.*model.onnx"
    ):
        sherpa.SherpaTTSAdapter(Settings(tts_model_dir=tmp_path))
