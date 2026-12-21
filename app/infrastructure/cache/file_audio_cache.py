import asyncio
import hashlib
import json
import os
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, BinaryIO

from app.core.errors import AppError
from app.domain.speech import CHANNELS, ENCODING, SAMPLE_RATE

CHUNK_SIZE = 4096


def cache_key(text: str, voice: str, rate: int, provider: str, version: str) -> str:
    payload = {
        "text": text,
        "voice": voice,
        "rate": rate,
        "encoding": ENCODING,
        "sample_rate": SAMPLE_RATE,
        "channels": CHANNELS,
        "tts_provider": provider,
        "tts_version": version,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


class FileAudioCache:
    def __init__(self, directory: Path, max_bytes: int, max_age: int) -> None:
        self.directory = directory
        self.max_bytes = max_bytes
        self.max_age = max_age
        self.locks: dict[str, tuple[asyncio.Lock, int]] = {}

    @contextmanager
    def lock(self, key: str) -> Iterator[asyncio.Lock]:
        lock, users = self.locks.get(key, (asyncio.Lock(), 0))
        self.locks[key] = lock, users + 1
        try:
            yield lock
        finally:
            _, users = self.locks[key]
            if users == 1:
                del self.locks[key]
            else:
                self.locks[key] = lock, users - 1

    def check_writable(self) -> None:
        with tempfile.TemporaryFile(dir=self.directory):
            pass

    def path(self, key: str) -> Path:
        return self.directory / key[:2] / key[2:4] / (key + ".pcm")

    def open(self, key: str, max_pcm_bytes: int) -> BinaryIO | None:
        path = self.path(key)
        try:
            file = path.open("rb")
        except FileNotFoundError:
            return None
        keep = False
        try:
            stat = os.fstat(file.fileno())
            if time.time() - stat.st_mtime > self.max_age:
                return None
            if not stat.st_size or stat.st_size % 2 or stat.st_size > max_pcm_bytes:
                raise AppError(503, "cache_corrupt", "Invalid cached PCM")
            os.utime(path, (time.time(), stat.st_mtime))
            keep = True
            return file
        finally:
            if not keep:
                file.close()
                path.unlink(missing_ok=True)

    @contextmanager
    def writer(self, key: str) -> Iterator[IO[bytes]]:
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=path.parent, suffix=".tmp", delete=False
        ) as file:
            temporary = Path(file.name)
            try:
                yield file.file
                file.close()
                temporary.replace(path)
            finally:
                file.close()
                temporary.unlink(missing_ok=True)
        self.prune()

    def prune(self) -> None:
        now = time.time()
        files: list[tuple[float, int, Path]] = []
        total = 0
        for path in self.directory.glob("*/*/*.pcm"):
            try:
                stat = path.stat()
                if now - stat.st_mtime > self.max_age:
                    path.unlink()
                else:
                    files.append((stat.st_atime, stat.st_size, path))
                    total += stat.st_size
            except OSError:
                continue
        for _, size, path in sorted(files):
            if total <= self.max_bytes:
                break
            try:
                path.unlink()
            except OSError:
                continue
            total -= size
