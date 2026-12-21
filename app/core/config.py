from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    database_url: str = "sqlite+aiosqlite:///./data/app.db"
    audio_cache_dir: Path = Path("data/audio-cache")
    static_audio_dir: Path = Path("static_audio")
    cache_max_bytes: int = Field(default=64 * 1024 * 1024, gt=0)
    cache_max_age_seconds: int = Field(default=30 * 86400, gt=0)
    tts_provider: Literal["fake", "sherpa"] = "sherpa"
    default_voice: str = "0"
    tts_model_dir: Path = Path("data/tts/vits-melo-tts-zh_en")
    tts_num_threads: int = Field(default=2, gt=0)
    default_speech_rate: int = Field(default=0, ge=-50, le=100)
    tts_timeout_seconds: float = Field(default=10, gt=0)
    max_speech_seconds: int = Field(default=15, gt=0)
    device_api_keys: dict[str, SecretStr] = Field(default_factory=dict)
    admin_api_key: SecretStr = SecretStr("")
    device_requests_per_minute: int = Field(default=60, gt=0)
    admin_requests_per_minute: int = Field(default=30, gt=0)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @model_validator(mode="after")
    def credentials(self) -> "Settings":
        keys = [v.get_secret_value() for v in self.device_api_keys.values()]
        admin = self.admin_api_key.get_secret_value()
        if any(
            not k or not k.isascii() or any(not 33 <= ord(c) <= 126 for c in k)
            for k in keys + ([admin] if admin else [])
        ):
            raise ValueError("Bearer credentials must contain visible ASCII")
        if len(set(keys)) != len(keys) or admin in keys:
            raise ValueError("Device and admin keys must be distinct")
        if self.app_env == "production" and (not admin or not keys):
            raise ValueError("Production requires device and admin credentials")
        return self
