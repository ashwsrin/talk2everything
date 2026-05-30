from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

import httpx


def clean_optional_url(value: Any) -> str:
    """Normalize Oracle catalog URLs that can arrive as Optional[https://...]."""
    raw = str(value or "").strip()
    if raw.startswith("Optional[") and raw.endswith("]"):
        raw = raw[len("Optional["):-1].strip()
    raw = re.sub(r"Optional\[(https?://[^\]]+)\]", r"\1", raw)
    return raw


def fetch_dynamic_bearer_token(
    client: httpx.Client,
    *,
    token_url: Optional[str],
    user: Optional[str],
    password: Optional[str],
    scope: Optional[str] = None,
) -> Optional[str]:
    if not token_url or not user or not password:
        return None

    headers = {"Content-Type": "application/vnd.oracle.adf.action+json"}
    if scope:
        headers["Override-Scope"] = scope

    response = client.post(
        token_url,
        content=json.dumps({}).encode("utf-8"),
        auth=(user, password),
        headers=headers,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        return None
    token = payload.get("access_token") or payload.get("result")
    return str(token).strip() if token else None


def resolve_a2a_auth_token(
    client: httpx.Client,
    *,
    auth_type: Optional[str],
    auth_token: Optional[str],
    token_url: Optional[str],
    user: Optional[str],
    password: Optional[str],
    scope: Optional[str] = None,
) -> Optional[str]:
    """
    Resolve the token to use for A2A calls.

    For Fusion bearer auth, prefer a freshly fetched process access token when
    token endpoint credentials are configured. Stored bearer tokens can expire,
    so they are only a fallback.
    """
    normalized_type = (auth_type or "").strip().lower()
    if normalized_type == "bearer" and token_url and user and password:
        fresh_token = fetch_dynamic_bearer_token(
            client,
            token_url=token_url,
            user=user,
            password=password,
            scope=scope,
        )
        if fresh_token:
            return fresh_token
    return (auth_token or "").strip() or None


def build_a2a_headers(auth_type: Optional[str], auth_token: Optional[str]) -> Dict[str, str]:
    headers = {"Content-Type": "application/json"}
    normalized_type = (auth_type or "").strip().lower()
    token = (auth_token or "").strip()
    if normalized_type == "bearer" and token:
        headers["Authorization"] = f"Bearer {token}"
    elif normalized_type == "api-key" and token:
        headers["x-api-key"] = token
    return headers


def search_fusion_agents(
    client: httpx.Client,
    *,
    catalog_url: str,
    query: str,
    headers: Dict[str, str],
) -> List[Dict[str, str]]:
    response = client.post(
        catalog_url,
        content=json.dumps({"query": query or ""}).encode("utf-8"),
        headers=headers,
    )
    response.raise_for_status()
    payload = response.json()
    resources = payload.get("resources") if isinstance(payload, dict) else []
    if not isinstance(resources, list):
        return []

    agents: List[Dict[str, str]] = []
    for item in resources:
        if not isinstance(item, dict):
            continue
        location = item.get("location") if isinstance(item.get("location"), dict) else {}
        card_url = clean_optional_url(location.get("url"))
        if not card_url:
            continue
        agent_id = str(item.get("id") or "").strip()
        name = str(item.get("name") or agent_id or "Fusion Agent").strip()
        agents.append({
            "id": agent_id,
            "name": name,
            "card_url": card_url,
            "location_type": str(location.get("type") or "agent_card").strip(),
        })
    return agents


def resolve_agent_endpoint(agent_card: Dict[str, Any], card_url: str) -> str:
    endpoint = ""
    for key in ("url", "endpoint"):
        value = agent_card.get(key) if isinstance(agent_card, dict) else None
        if value:
            endpoint = clean_optional_url(value)
            break

    if endpoint:
        return endpoint
    card_url = clean_optional_url(card_url)
    if card_url.endswith("/.well-known/agent.json"):
        return card_url[:-len("/.well-known/agent.json")]
    return card_url
