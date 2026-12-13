"""OpenTelemetry setup.

In Azure, traces and logs go to Application Insights, which stores them in the Container Apps
Log Analytics workspace. Application Insights has local (key) auth disabled, so the exporter
authenticates with the app's managed identity. Without a connection string (local runs, tests)
nothing is exported and the per-request record is still written to stdout as JSON.
"""

from __future__ import annotations

import json
import logging
import sys

from opentelemetry import trace

from .config import Settings

LOGGER_NAME = "agent_service"
log = logging.getLogger(LOGGER_NAME)
tracer = trace.get_tracer(LOGGER_NAME)


_STANDARD_ATTRS = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}


class _JsonFormatter(logging.Formatter):
    """Message plus every field passed through ``extra``."""

    def format(self, record: logging.LogRecord) -> str:
        body = {"level": record.levelname, "message": record.getMessage()}
        body.update({k: v for k, v in record.__dict__.items() if k not in _STANDARD_ATTRS})
        return json.dumps(body, default=str)


def setup_telemetry(settings: Settings) -> bool:
    """Configure logging and, when a connection string is set, Azure Monitor. Returns True if exporting."""
    if not log.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(_JsonFormatter())
        log.addHandler(handler)
        log.setLevel(logging.INFO)

    if not settings.appinsights_connection_string:
        return False

    from agent_framework.observability import enable_instrumentation
    from azure.identity import DefaultAzureCredential, ManagedIdentityCredential
    from azure.monitor.opentelemetry import configure_azure_monitor

    credential = (
        ManagedIdentityCredential(client_id=settings.managed_identity_client_id)
        if settings.managed_identity_client_id
        else DefaultAzureCredential()
    )
    configure_azure_monitor(
        connection_string=settings.appinsights_connection_string,
        credential=credential,
        logger_name=LOGGER_NAME,
        enable_live_metrics=False,
    )
    # Agent Framework spans (agent runs, chat calls, tool calls). Prompt and response text stay out.
    enable_instrumentation(enable_sensitive_data=False)
    return True


def record_request(route: str, fields: dict) -> None:
    """One structured log line per request. Exported to Application Insights as a trace with custom dimensions."""
    log.info(f"{route} completed", extra={"route": route, **fields})
