"""Load and persist app settings (system_prompt) from DB."""
from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal, AppSetting

# In-memory cache: updated by get_app_settings(); read by sync getters.
_settings_cache: dict[str, str] = {}
_cache_lock = asyncio.Lock()

KEYS = (
    # Custom system prompt
    "system_prompt",
    "agent_mode",
    # Supervisor prompt for Supervisor-Worker mode
    "supervisor_prompt",
    "answer_trace_enabled",
    "execution_details_enabled",
    "nl2sql_right_panel_enabled",
    "sql_sandbox_enabled",
    "dashboards_enabled",
    "clipboard_image_paste_enabled",
    "file_upload_enabled",
    "web_search_enabled",
)

DEFAULTS = {
    "system_prompt": lambda: "",
    "agent_mode": lambda: "react",  # default = ReAct single-agent mode
    "supervisor_prompt": lambda: "",
    "answer_trace_enabled": lambda: "true",
    "execution_details_enabled": lambda: "true",
    "nl2sql_right_panel_enabled": lambda: "false",
    "sql_sandbox_enabled": lambda: "true",
    "dashboards_enabled": lambda: "true",
    "clipboard_image_paste_enabled": lambda: "true",
    "file_upload_enabled": lambda: "true",
    "web_search_enabled": lambda: "true",
}


async def get_app_settings() -> dict[str, str]:
    """Read app settings from DB; fallback to env/defaults for missing keys. Updates in-memory cache."""
    global _settings_cache
    async with _cache_lock:
        async with AsyncSessionLocal() as session:
            result = await session.execute(select(AppSetting).where(AppSetting.key.in_(KEYS)))
            rows = {r.key: (r.value or "") for r in result.scalars().all()}
        out: dict[str, str] = {}
        for k in KEYS:
            raw = rows.get(k)
            val = (raw or "").strip()
            out[k] = val if val else DEFAULTS[k]()  # empty = use default
        _settings_cache = dict(out)
        return out


async def set_app_settings(data: dict[str, Any]) -> None:
    """Upsert given keys into app_settings table. Accepts system_prompt."""
    global _settings_cache
    allowed = set(KEYS)
    to_set = {k: (v if isinstance(v, str) else str(v)) for k, v in data.items() if k in allowed}
    if not to_set:
        return
    async with AsyncSessionLocal() as session:
        for key, value in to_set.items():
            row = (await session.execute(select(AppSetting).where(AppSetting.key == key))).scalar_one_or_none()
            if row is None:
                session.add(AppSetting(key=key, value=value))
            else:
                row.value = value
        await session.commit()
    async with _cache_lock:
        _settings_cache.update(to_set)
