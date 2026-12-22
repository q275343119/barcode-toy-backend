import asyncio
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from alembic.config import Config
from sqlalchemy.exc import SQLAlchemyError

from alembic import command
from app.core.config import Settings
from app.core.errors import AppError
from app.infrastructure.database.repositories import ProductRepository
from app.infrastructure.database.session import make_engine
from app.infrastructure.tts.fake import FakeTTSAdapter
from app.main import create_app

ADMIN = {"Authorization": "Bearer admin-key"}
DEVICE = {"Authorization": "Bearer device-key"}
OTHER_DEVICE = {"Authorization": "Bearer second-key"}
PRODUCTS = "/api/v1/products"
ADMIN_PRODUCTS = "/api/v1/admin/products"
PENDING = "/api/v1/admin/pending-barcodes"
PRODUCT = {"barcode": " 01234567\r\n", "name": "可口可乐", "price_minor": 350}
SPEECH = f"{PRODUCTS}/01234567/speech"


class ControlledTTS(FakeTTSAdapter):
    def __init__(self):
        self.calls = []
        self.failure = None
        self.closed = asyncio.Event()
        self.started = asyncio.Event()
        self.resume = asyncio.Event()
        self.resume.set()

    async def stream_pcm(self, text, voice, rate):
        self.calls.append((text, voice, rate))
        self.started.set()
        try:
            if self.failure == "wait_before":
                await self.resume.wait()
            if self.failure == "before":
                raise AppError(503, "tts_timeout", "Speech synthesis timed out")
            async for chunk in super().stream_pcm(text, voice, rate):
                yield chunk
                await self.resume.wait()
                if self.failure == "after":
                    raise AppError(
                        503, "audio_generation_failed", "Speech provider failed"
                    )
        finally:
            self.closed.set()


@pytest.fixture
async def backend(tmp_path, monkeypatch):
    config = Settings(
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}",
        audio_cache_dir=tmp_path / "cache",
        static_audio_dir=Path("static_audio"),
        device_api_keys={"device1": "device-key", "device2": "second-key"},
        admin_api_key="admin-key",
        device_requests_per_minute=20,
        admin_requests_per_minute=20,
    )
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", config.database_url)
    await asyncio.to_thread(command.upgrade, Config("alembic.ini"), "head")
    adapter = ControlledTTS()
    app = create_app(config, adapter=adapter)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client,
    ):
        yield app, client, adapter, config


async def add_product(client, **values):
    response = await client.post(
        ADMIN_PRODUCTS, headers=ADMIN, json={**PRODUCT, **values}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_management_and_lookup(backend):
    _, client, _, _ = backend
    assert (await client.get("/healthz")).status_code == 200
    assert (await client.get("/readyz")).json() == {
        "status": "ready",
        "tts_provider": "fake",
    }
    assert (await client.get(f"{PRODUCTS}/01234567")).status_code == 401
    assert (await client.get(f"{PRODUCTS}/01234567", headers=ADMIN)).status_code == 401
    assert (
        await client.post(ADMIN_PRODUCTS, headers=DEVICE, json=PRODUCT)
    ).status_code == 401
    assert (await client.get(f"{PRODUCTS}/01234567", headers=DEVICE)).status_code == 404
    assert (await add_product(client))["barcode"] == "01234567"
    assert (
        await client.post(ADMIN_PRODUCTS, headers=ADMIN, json=PRODUCT)
    ).status_code == 409
    for values in [
        {"price_minor": 1.5},
        {"price_minor": "350"},
        {"barcode": 1234},
        {"barcode": "a\nb"},
    ]:
        response = await client.post(
            ADMIN_PRODUCTS, headers=ADMIN, json={**PRODUCT, **values}
        )
        assert response.status_code == 422
    url = f"{PRODUCTS}/01234567"
    response = await client.get(url, headers={**DEVICE, "X-Request-ID": "test-123"})
    assert response.json()["speech_text"] == "可口可乐，三元五角"
    assert response.headers["X-Request-ID"] == "test-123"
    admin_url = f"{ADMIN_PRODUCTS}/01234567"
    assert (
        await client.patch(admin_url, headers=ADMIN, json={"name": None})
    ).status_code == 422
    response = await client.patch(
        admin_url, headers=ADMIN, json={"custom_speech_text": "你好"}
    )
    assert response.json()["speech_text"] == "你好"
    response = await client.patch(
        admin_url,
        headers=ADMIN,
        json={"custom_speech_text": None, "status": "inactive"},
    )
    assert response.json()["speech_text"] == "可口可乐，三元五角"
    assert (await client.get(admin_url, headers=ADMIN)).json()["status"] == "inactive"
    assert (await client.get(url, headers=DEVICE)).json()["error"][
        "code"
    ] == "product_inactive"
    assert (await client.get(SPEECH, headers=DEVICE)).headers[
        "X-Result"
    ] == "product_inactive"


async def test_encoded_segments(backend):
    _, client, _, _ = backend
    await add_product(client, barcode="toy/speech%2F?#")
    response = await client.get(f"{PRODUCTS}/toy%2Fspeech%252F%3F%23", headers=DEVICE)
    assert response.json()["barcode"] == "toy/speech%2F?#"
    response = await client.get(
        f"{PRODUCTS}/toy%2Fspeech%252F%3F%23/speech", headers=DEVICE
    )
    assert response.headers["X-Result"] == "product_found"


async def test_admin_page_and_product_list(backend):
    _, client, _, _ = backend
    page = await client.get("/admin", follow_redirects=True)
    assert page.status_code == 200
    assert "待录入条码" in page.text
    assert (await client.get("/admin/admin.js")).status_code == 200
    assert (await client.get(ADMIN_PRODUCTS, headers=DEVICE)).status_code == 401
    assert (await client.get(PENDING)).status_code == 401

    await add_product(client, name="可乐100%", price_minor=2**63 - 1)
    await add_product(client, barcode="000001", name="可乐特价", status="inactive")
    filtered = await client.get(ADMIN_PRODUCTS, params={"q": "可乐"}, headers=ADMIN)
    assert [item["barcode"] for item in filtered.json()] == ["01234567", "000001"]
    assert filtered.json()[0]["price_yuan"] == "92233720368547758.07"
    literal = await client.get(ADMIN_PRODUCTS, params={"q": "%"}, headers=ADMIN)
    assert [item["barcode"] for item in literal.json()] == ["01234567"]
    by_barcode = await client.get(ADMIN_PRODUCTS, params={"q": "00000"}, headers=ADMIN)
    assert [item["barcode"] for item in by_barcode.json()] == ["000001"]


async def test_pending_barcodes_workflow(backend):
    _, client, _, _ = backend
    assert (
        await client.get(f"{PRODUCTS}/lookup-only", headers=DEVICE)
    ).status_code == 404
    assert (await client.get(SPEECH)).status_code == 401
    assert (await client.get(PENDING, headers=ADMIN)).json() == []

    first = await client.get(SPEECH, headers=DEVICE)
    assert first.headers["X-Result"] == "product_not_found"
    initial = (await client.get(PENDING, headers=ADMIN)).json()
    await client.get(f"{PRODUCTS}/next/speech", headers=DEVICE)
    await client.get(SPEECH, headers=DEVICE)
    items = (await client.get(PENDING, headers=ADMIN)).json()
    assert [entry["barcode"] for entry in items] == ["01234567", "next"]
    assert items[0]["last_scanned_at"] > initial[0]["last_scanned_at"]

    path = f"{PENDING}/01234567"
    await client.patch(path, headers=ADMIN, json={"ignored": True})
    await client.get(SPEECH, headers=DEVICE)
    items = (await client.get(PENDING, headers=ADMIN)).json()
    assert [(item["barcode"], item["ignored"]) for item in items] == [
        ("next", False),
        ("01234567", True),
    ]
    restored = await client.patch(path, headers=ADMIN, json={"ignored": False})
    assert restored.json()["ignored"] is False
    invalid = await client.post(
        ADMIN_PRODUCTS, headers=ADMIN, json={**PRODUCT, "price_minor": -1}
    )
    assert invalid.status_code == 422
    assert len((await client.get(PENDING, headers=ADMIN)).json()) == 2

    await client.patch(path, headers=ADMIN, json={"ignored": True})
    await add_product(client, status="inactive")
    inactive = await client.get(SPEECH, headers=DEVICE)
    assert inactive.headers["X-Result"] == "product_inactive"
    items = (await client.get(PENDING, headers=ADMIN)).json()
    assert [item["barcode"] for item in items] == ["next"]
    assert (
        await client.patch(path, headers=ADMIN, json={"ignored": False})
    ).status_code == 404


async def test_concurrent_unknown_scans_and_product_creation(backend):
    app, client, _, _ = backend
    repo = app.state.products
    await asyncio.gather(*(repo.record_unknown_scan("01234567") for _ in range(5)))
    assert len((await client.get(PENDING, headers=ADMIN)).json()) == 1
    await asyncio.gather(
        add_product(client), *(repo.record_unknown_scan("01234567") for _ in range(5))
    )
    assert (await client.get(PENDING, headers=ADMIN)).json() == []


async def test_pending_write_failure_preserves_unknown_audio(backend, monkeypatch):
    app, client, _, _ = backend

    async def fail_to_record(barcode):
        raise SQLAlchemyError("pending write failed")

    monkeypatch.setattr(app.state.products, "record_unknown_scan", fail_to_record)
    response = await client.get(SPEECH, headers=DEVICE)
    assert response.status_code == 200
    assert response.headers["X-Result"] == "product_not_found"
    assert response.headers["Content-Type"].startswith("audio/pcm")
    assert response.content and len(response.content) % 2 == 0


async def test_pending_migration_preserves_existing_products(tmp_path, monkeypatch):
    db = tmp_path / "existing.db"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db.as_posix()}")
    config = Config("alembic.ini")
    await asyncio.to_thread(command.upgrade, config, "0001")
    with closing(sqlite3.connect(db)) as connection:
        connection.execute(
            """
            INSERT INTO products (
                barcode, barcode_type, name, price_minor, currency, status,
                source, created_at, updated_at
            ) VALUES ('01234567', 'custom', '可口可乐', 350, 'CNY', 'active',
                      'manual', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """
        )
        connection.commit()

    await asyncio.to_thread(command.upgrade, config, "head")
    engine = make_engine(Settings())
    try:
        repo = ProductRepository(engine)
        assert [product.barcode for product in await repo.list_products("")] == [
            "01234567"
        ]
        await repo.record_unknown_scan("01234567")
        await repo.record_unknown_scan("000001")
        assert [entry.barcode for entry in await repo.list_pending_barcodes()] == [
            "000001"
        ]
    finally:
        await engine.dispose()


async def test_pcm_cache_single_flight_and_price_change(backend):
    _, client, adapter, _ = backend
    await add_product(client)
    responses = await asyncio.gather(
        *(client.get(SPEECH, headers=DEVICE) for _ in range(5))
    )
    assert sorted(response.headers["X-Cache"] for response in responses) == [
        "hit"
    ] * 4 + ["miss"]
    pcm = responses[0].content
    assert len(adapter.calls) == 1
    assert len(pcm) == 16000
    assert any(pcm)
    for response in responses:
        assert response.content == pcm
        assert (
            response.headers["Content-Type"]
            == "audio/pcm; rate=16000; channels=1; format=s16le"
        )
        assert response.headers["X-Audio-Encoding"] == "pcm_s16le"
        assert "Content-Length" not in response.headers
    await client.patch(
        f"{ADMIN_PRODUCTS}/01234567", headers=ADMIN, json={"price_minor": 400}
    )
    response = await client.get(SPEECH, headers=DEVICE)
    assert response.headers["X-Cache"] == "miss"
    assert adapter.calls[-1][0] == "可口可乐，四元"
    assert response.content != pcm


async def test_static_fallback_and_corruption(backend):
    _, client, adapter, conf = backend
    unknown = await client.get(SPEECH, headers=DEVICE)
    assert unknown.headers["X-Result"] == "product_not_found"
    assert (
        unknown.content
        == (conf.static_audio_dir / "product_not_found.pcm").read_bytes()
    )
    assert 16000 <= len(unknown.content) <= 32000 * 15
    assert len(unknown.content) % 2 == 0
    assert any(unknown.content)
    assert not adapter.calls
    await add_product(client)
    adapter.failure = "before"
    response = await client.get(SPEECH, headers=DEVICE)
    assert response.headers["X-Result"] == "tts_timeout"
    assert (
        response.content == (conf.static_audio_dir / "service_error.pcm").read_bytes()
    )
    assert not list(conf.audio_cache_dir.rglob("*.tmp"))
    adapter.failure = None
    assert (await client.get(SPEECH, headers=DEVICE)).headers["X-Cache"] == "miss"
    (path,) = conf.audio_cache_dir.rglob("*.pcm")
    path.write_bytes(b"x")
    assert (await client.get(SPEECH, headers=DEVICE)).headers[
        "X-Result"
    ] == "cache_corrupt"
    assert not path.exists()
    assert (await client.get(SPEECH, headers=DEVICE)).headers["X-Cache"] == "miss"


async def test_rate_limit_is_per_device(backend):
    _, client, _, _ = backend
    for _ in range(20):
        assert (
            await client.get(f"{PRODUCTS}/01234567", headers=DEVICE)
        ).status_code == 404
    response = await client.get(SPEECH, headers=DEVICE)
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"
    assert int(response.headers["Retry-After"]) > 0
    assert (await client.get(SPEECH, headers=OTHER_DEVICE)).status_code == 200


async def test_interrupted_synthesis_never_publishes(backend):
    _, client, adapter, conf = backend
    await add_product(client)
    adapter.failure = "after"
    with pytest.raises(RuntimeError, match="PCM stream interrupted"):
        await client.get(SPEECH, headers=DEVICE)
    assert adapter.closed.is_set()
    assert not list(conf.audio_cache_dir.rglob("*.pcm"))
    assert not list(conf.audio_cache_dir.rglob("*.tmp"))
    adapter.failure = None
    assert (await client.get(SPEECH, headers=DEVICE)).headers["X-Cache"] == "miss"


@pytest.mark.parametrize("before_first_chunk", [False, True])
async def test_disconnect_closes_synthesis_and_removes_temporary_pcm(
    backend, before_first_chunk
):
    app, client, adapter, conf = backend
    await add_product(client)
    adapter.resume.clear()
    if before_first_chunk:
        adapter.failure = "wait_before"
    first_chunk = asyncio.Event()
    messages = []
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": SPEECH,
        "raw_path": SPEECH.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"authorization", b"Bearer device-key")],
    }

    async def send(message):
        messages.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            first_chunk.set()

    async def receive():
        await (adapter.started if before_first_chunk else first_chunk).wait()
        return {"type": "http.disconnect"}

    await asyncio.wait_for(app(scope, receive, send), 2)
    assert adapter.closed.is_set()
    if before_first_chunk:
        assert messages[0]["status"] == 499
    else:
        assert messages[0]["status"] == 200
        assert messages[1]["more_body"]
        assert len(messages[1]["body"]) % 2 == 0
    assert not list(conf.audio_cache_dir.rglob("*.pcm"))
    assert not list(conf.audio_cache_dir.rglob("*.tmp"))


async def test_expired_cache_is_regenerated(backend):
    import os

    _, client, adapter, conf = backend
    await add_product(client)
    await client.get(SPEECH, headers=DEVICE)
    (path,) = conf.audio_cache_dir.rglob("*.pcm")
    old = time.time() - conf.cache_max_age_seconds - 60
    os.utime(path, (old, old))
    assert (await client.get(SPEECH, headers=DEVICE)).headers["X-Cache"] == "miss"
    assert len(adapter.calls) == 2


async def test_openapi_describes_the_device_contract(backend):
    _, client, _, _ = backend
    response = await client.get("/openapi.json")
    schema = response.json()
    operation = schema["paths"][f"{PRODUCTS}/{{barcode}}/speech"]["get"]
    assert operation["security"] == [{"HTTPBearer": []}]
    responses = operation["responses"]
    assert "audio/pcm" in responses["200"]["content"]
    assert "X-Audio-Sample-Rate" in responses["200"]["headers"]
    assert responses["422"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErrorResponse",
    }


async def test_text_to_speech_bypasses_product_pcm_cache(backend):
    _, client, adapter, config = backend
    await add_product(client)
    synthesized = await client.post(
        "/api/v1/tts",
        headers={**DEVICE, "X-Request-ID": "direct-tts"},
        json={"text": "  可口可乐，三元五角  "},
    )
    assert synthesized.status_code == 200
    assert synthesized.headers["X-Result"] == "speech_generated"
    assert synthesized.headers["X-Cache"] == "bypass"
    assert synthesized.headers["X-Request-ID"] == "direct-tts"
    assert (
        synthesized.headers["Content-Type"]
        == "audio/pcm; rate=16000; channels=1; format=s16le"
    )
    assert synthesized.headers["X-Audio-Encoding"] == "pcm_s16le"
    assert "Content-Length" not in synthesized.headers
    assert len(synthesized.content) == 16000 and any(synthesized.content)
    assert not list(config.audio_cache_dir.rglob("*"))

    product = await client.get(SPEECH, headers=DEVICE)
    assert product.headers["X-Result"] == "product_found"
    assert product.headers["X-Cache"] == "miss"
    (cache_file,) = config.audio_cache_dir.rglob("*.pcm")
    assert product.content == cache_file.read_bytes()

    repeated = await client.post(
        "/api/v1/tts", headers=DEVICE, json={"text": "可口可乐，三元五角"}
    )
    assert repeated.status_code == 200
    assert repeated.headers["X-Cache"] == "bypass"
    assert repeated.content == synthesized.content
    assert [call[0] for call in adapter.calls] == ["可口可乐，三元五角"] * 3

    product = await client.get(SPEECH, headers=DEVICE)
    assert product.headers["X-Cache"] == "hit"
    assert len(adapter.calls) == 3


async def test_text_to_speech_requires_device_key_and_shared_quota(backend):
    _, client, adapter, _ = backend
    for headers in ({}, ADMIN):
        response = await client.post(
            "/api/v1/tts", headers=headers, json={"text": "您好"}
        )
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized_device"
    for _ in range(20):
        assert (
            await client.get(f"{PRODUCTS}/01234567", headers=DEVICE)
        ).status_code == 404
    response = await client.post("/api/v1/tts", headers=DEVICE, json={"text": "您好"})
    assert response.status_code == 429
    assert "Retry-After" in response.headers
    assert not adapter.calls
    response = await client.post(
        "/api/v1/tts", headers=OTHER_DEVICE, json={"text": "您好"}
    )
    assert response.status_code == 200


async def test_text_to_speech_validation_and_fallback(backend):
    _, client, adapter, config = backend
    for payload in ({}, {"text": 123}, {"text": " \t "}, {"text": "啊" * 101}):
        response = await client.post("/api/v1/tts", headers=DEVICE, json=payload)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"
    assert not adapter.calls
    response = await client.post(
        "/api/v1/tts", headers=DEVICE, json={"text": "啊" * 100}
    )
    assert response.status_code == 200
    adapter.failure = "before"
    response = await client.post(
        "/api/v1/tts", headers=DEVICE, json={"text": "欢迎光临"}
    )
    assert response.status_code == 200
    assert response.headers["X-Result"] == "tts_timeout"
    assert response.headers["X-Cache"] == "bypass"
    assert (
        response.content == (config.static_audio_dir / "service_error.pcm").read_bytes()
    )
