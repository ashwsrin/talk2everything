"""
In-memory cache and DB helpers for MCP tool approval (human-in-the-loop).
Tool identity is the sanitized full name (e.g. OICEmailMCPServer_ORCL_R_SAMPLE_HELLO_WORLD).
Tools without a row default to require_approval=False.
"""
from typing import Dict, Optional, Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal, MCPToolApprovalConfig


# In-memory cache: tool_name -> { require_approval, primary_action_label, secondary_action_label }
_approval_cache: Dict[str, Dict[str, Any]] = {}

DEFAULT_PRIMARY_LABEL = "Approve"
DEFAULT_SECONDARY_LABEL = "Reject"


async def load_approval_from_db() -> None:
    """Load tool approval config from database into in-memory cache."""
    global _approval_cache
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(MCPToolApprovalConfig))
        rows = result.scalars().all()
    _approval_cache = {
        row.tool_name: {
            "require_approval": bool(row.require_approval),
            "primary_action_label": (row.primary_action_label or DEFAULT_PRIMARY_LABEL).strip() or DEFAULT_PRIMARY_LABEL,
            "secondary_action_label": (row.secondary_action_label or DEFAULT_SECONDARY_LABEL).strip() or DEFAULT_SECONDARY_LABEL,
        }
        for row in rows
    }


def get_tool_approval_config(tool_name: str) -> Optional[Dict[str, Any]]:
    """
    Return approval config for the tool, or None if not configured (meaning no approval required).
    When not None, dict has require_approval, primary_action_label, secondary_action_label.
    """
    cfg = _approval_cache.get(tool_name)
    if cfg is None:
        return None
    if not cfg.get("require_approval"):
        return None  # Treat disabled approval as "no config" for agent logic
    return cfg


def tool_requires_approval(tool_name: str) -> bool:
    """Return True if the tool has require_approval enabled."""
    cfg = get_tool_approval_config(tool_name)
    return cfg is not None and bool(cfg.get("require_approval"))


def get_tool_approval_config_for_display(tool_name: str) -> Dict[str, Any]:
    """
    Return approval config for UI/API display. Always returns a dict with require_approval, primary_action_label, secondary_action_label.
    Uses cache; if no row, returns require_approval=False with default labels.
    """
    cfg = _approval_cache.get(tool_name)
    if cfg is None:
        return {
            "require_approval": False,
            "primary_action_label": DEFAULT_PRIMARY_LABEL,
            "secondary_action_label": DEFAULT_SECONDARY_LABEL,
        }
    return {
        "require_approval": bool(cfg.get("require_approval", False)),
        "primary_action_label": (cfg.get("primary_action_label") or DEFAULT_PRIMARY_LABEL).strip() or DEFAULT_PRIMARY_LABEL,
        "secondary_action_label": (cfg.get("secondary_action_label") or DEFAULT_SECONDARY_LABEL).strip() or DEFAULT_SECONDARY_LABEL,
    }


def set_approval_cached(tool_name: str, require_approval: bool, primary_label: str, secondary_label: str) -> None:
    """Update in-memory cache only (call after DB update). Keeps labels in cache when require_approval is False for display."""
    primary_label = (primary_label or "").strip() or DEFAULT_PRIMARY_LABEL
    secondary_label = (secondary_label or "").strip() or DEFAULT_SECONDARY_LABEL
    _approval_cache[tool_name] = {
        "require_approval": bool(require_approval),
        "primary_action_label": primary_label,
        "secondary_action_label": secondary_label,
    }


async def set_tool_approval_config(
    tool_name: str,
    require_approval: bool,
    primary_action_label: Optional[str] = None,
    secondary_action_label: Optional[str] = None,
    db: Optional[AsyncSession] = None,
) -> None:
    """Upsert tool approval config in DB and update in-memory cache."""

    primary = (primary_action_label or "").strip() or DEFAULT_PRIMARY_LABEL
    secondary = (secondary_action_label or "").strip() or DEFAULT_SECONDARY_LABEL

    if db is not None:
        result = await db.execute(select(MCPToolApprovalConfig).where(MCPToolApprovalConfig.tool_name == tool_name))
        row = result.scalar_one_or_none()
        
        if row:
            row.require_approval = require_approval
            row.primary_action_label = primary
            row.secondary_action_label = secondary
        else:
            new_config = MCPToolApprovalConfig(
                tool_name=tool_name,
                require_approval=require_approval,
                primary_action_label=primary,
                secondary_action_label=secondary
            )
            db.add(new_config)
            
        await db.commit()
    set_approval_cached(tool_name, require_approval, primary, secondary)


async def get_tool_approval_config_from_db(tool_name: str, db: AsyncSession) -> Optional[Dict[str, Any]]:
    """Load a single tool's approval config from DB (e.g. for API response). Does not alter cache."""
    result = await db.execute(select(MCPToolApprovalConfig).where(MCPToolApprovalConfig.tool_name == tool_name))
    row = result.scalar_one_or_none()
    if row is None:
        return None
    return {
        "require_approval": bool(row.require_approval),
        "primary_action_label": (row.primary_action_label or DEFAULT_PRIMARY_LABEL).strip() or DEFAULT_PRIMARY_LABEL,
        "secondary_action_label": (row.secondary_action_label or DEFAULT_SECONDARY_LABEL).strip() or DEFAULT_SECONDARY_LABEL,
    }
