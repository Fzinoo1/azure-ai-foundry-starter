"""Function tools over the synthetic policy and asset data.

Every id a tool returns is written to a per-request source log, so the service can report
which sources were actually retrieved and the evaluation can check citations against them.
"""

from __future__ import annotations

import json
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from agent_framework import tool
from pydantic import Field

DATA_DIR = Path(__file__).parent / "data"

_source_log: ContextVar[list[str] | None] = ContextVar("source_log", default=None)


def start_source_log() -> list[str]:
    """Start a fresh log for the current request and return it."""
    log: list[str] = []
    _source_log.set(log)
    return log


def _record(ids: list[str]) -> None:
    log = _source_log.get()
    if log is None:
        return
    for i in ids:
        if i not in log:
            log.append(i)


@lru_cache
def policies() -> list[dict[str, Any]]:
    return json.loads((DATA_DIR / "policies.json").read_text())["policies"]


@lru_cache
def assets() -> dict[str, dict[str, Any]]:
    data = json.loads((DATA_DIR / "assets.json").read_text())["assets"]
    return {a["tag"].upper(): a for a in data}


def policy_by_id(policy_id: str) -> dict[str, Any] | None:
    return next((p for p in policies() if p["id"] == policy_id.upper()), None)


def search_policies(query: str, limit: int = 3) -> list[dict[str, Any]]:
    """Keyword match: score each policy by how many of its keywords occur in the query."""
    q = query.lower()
    scored = []
    for order, p in enumerate(policies()):
        score = sum(1 for k in p["keywords"] if k in q)
        if score:
            scored.append((-score, order, p))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [p for _, _, p in scored[:limit]]


def _public_policy(p: dict[str, Any]) -> dict[str, Any]:
    return {k: p[k] for k in ("id", "title", "category", "default_priority", "action", "text")}


@tool(name="lookup_policy", description="Search the IT and operations policy library. Returns up to 3 matching policies.")
def lookup_policy(
    query: Annotated[str, Field(description="Key words from the request, for example 'vpn not connecting'.")],
) -> str:
    matches = search_policies(query)
    _record([p["id"] for p in matches])
    if not matches:
        return json.dumps({"matches": [], "note": "No policy matched these words. Try different key words."})
    return json.dumps({"matches": [_public_policy(p) for p in matches]})


@tool(name="lookup_asset", description="Look up an asset record by its tag, for example LT-0042.")
def lookup_asset(
    asset_tag: Annotated[str, Field(description="Asset tag such as LT-0042 or PRN-0101.")],
) -> str:
    asset = assets().get(asset_tag.strip().upper())
    if asset is None:
        return json.dumps({"error": f"No asset with tag {asset_tag!r}."})
    _record([asset["tag"]])
    return json.dumps(asset)


TOOLS = [lookup_policy, lookup_asset]
