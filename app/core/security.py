import hashlib
import hmac
import math
import time
from collections import defaultdict, deque
from collections.abc import Iterable
from typing import Literal

from fastapi import Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import SecretStr

from app.core.config import Settings
from app.core.errors import AppError


class AccessControl:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.requests: dict[str, deque[float]] = defaultdict(deque)

    def check(
        self,
        request: Request,
        credentials: HTTPAuthorizationCredentials | None,
        role: Literal["device", "admin"],
    ) -> None:
        token = (credentials.credentials if credentials else "").encode()
        candidates: Iterable[tuple[str, SecretStr]]
        if role == "device":
            candidates = self.settings.device_api_keys.items()
            limit = self.settings.device_requests_per_minute
        else:
            candidates = [("admin", self.settings.admin_api_key)]
            limit = self.settings.admin_requests_per_minute

        principal = None
        for name, configured in candidates:
            secret = configured.get_secret_value().encode()
            if hmac.compare_digest(token, secret) and secret:
                principal = name
        if principal is None:
            raise AppError(
                401,
                f"unauthorized_{role}",
                "Invalid credentials",
                {"WWW-Authenticate": "Bearer"},
            )
        identity = f"{role}:{principal}"
        if role == "device":
            salt = self.settings.admin_api_key.get_secret_value().encode() or token
            request.state.device_id_hash = hmac.new(
                salt, identity.encode(), hashlib.sha256
            ).hexdigest()[:24]
        now = time.monotonic()
        history = self.requests[identity]
        while history and history[0] <= now - 60:
            history.popleft()
        if len(history) >= limit:
            retry_after = str(max(1, math.ceil(history[0] + 60 - now)))
            raise AppError(
                429,
                "rate_limited",
                "Request rate exceeded",
                {"Retry-After": retry_after},
            )
        history.append(now)
