"""Settings read from environment variables. No secrets: the service authenticates with Entra ID."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

Mode = Literal["foundry", "stub"]


@dataclass(frozen=True)
class Settings:
    mode: Mode = "foundry"
    project_endpoint: str | None = None
    model: str | None = None
    managed_identity_client_id: str | None = None
    appinsights_connection_string: str | None = None
    rate_limit_per_minute: int = 10  # 0 switches the limiter off (offline eval and tests)
    session_ttl_seconds: int = 1800
    session_max: int = 500
    max_request_chars: int = 2000
    version: str = "dev"

    @classmethod
    def from_env(cls) -> Settings:
        mode = os.getenv("AGENT_MODE", "foundry").lower()
        if mode not in ("foundry", "stub"):
            raise ValueError(f"AGENT_MODE must be 'foundry' or 'stub', got {mode!r}")
        settings = cls(
            mode=mode,  # type: ignore[arg-type]
            project_endpoint=os.getenv("FOUNDRY_PROJECT_ENDPOINT") or None,
            model=os.getenv("FOUNDRY_MODEL") or None,
            managed_identity_client_id=os.getenv("AZURE_CLIENT_ID") or None,
            appinsights_connection_string=os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING") or None,
            rate_limit_per_minute=int(os.getenv("RATE_LIMIT_PER_MINUTE", "10")),
            session_ttl_seconds=int(os.getenv("SESSION_TTL_SECONDS", "1800")),
            session_max=int(os.getenv("SESSION_MAX", "500")),
            version=os.getenv("APP_VERSION", "dev"),
        )
        if settings.mode == "foundry" and not (settings.project_endpoint and settings.model):
            raise ValueError("FOUNDRY_PROJECT_ENDPOINT and FOUNDRY_MODEL are required when AGENT_MODE=foundry")
        return settings
