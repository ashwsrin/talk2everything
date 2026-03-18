from typing import List, Dict, Any, Optional, Tuple, Literal
from queue import Queue
import asyncio
from fastapi import APIRouter, Depends, HTTPException, Response, BackgroundTasks
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import select, delete, desc, func
from sqlalchemy.ext.asyncio import AsyncSession
from langchain_core.messages import HumanMessage, AIMessage, BaseMessage, ToolMessage

import json
import base64
import logging
import re

from app.config import settings
from app.database import get_db, MCPServer, ChatMessage, Conversation, ChatMessageAttachment, ModelConfig, WorkerAgent, WorkerAgentToolMapping
from app.mcp_manager import mcp_manager, _sanitize_tool_name_for_oci
from app.tool_visibility import is_tool_enabled, set_tool_visibility
from app.tool_description import (
    get_tool_description_override,
    set_tool_description_override,
    delete_tool_description_override,
)
from app.tool_approval import get_tool_approval_config_for_display, set_tool_approval_config
from app.agent import (
    run_graph_streaming,
    run_graph_resume_streaming,
    STREAM_GRAPH_DONE,
    PENDING_APPROVAL,
    STREAM_EVENT_PREFIX,
    ensure_graph_uses_current_tools,
    get_graph_mermaid,
    _collect_function_call_items,
    MAX_TOOL_INVOCATIONS,
    build_system_prompt,
    DEFAULT_SYSTEM_PROMPT_TEMPLATE,
    DEFAULT_SUPERVISOR_PROMPT,
)
from app.services.title_generator import generate_and_save_conversation_title
from app.app_settings import get_app_settings, set_app_settings
from datetime import datetime, timedelta


def _safe_json_default(obj: Any) -> Any:
    """
    Fallback serializer for json.dumps used on execution metadata.

    Some providers (e.g. Gemini / DeepWiki) may return rich Python objects
    like Citation instances inside response metadata. Those are not directly
    JSON-serializable, so we defensively convert them here.
    """
    # Prefer explicit "dict-like" representations if available
    for attr in ("model_dump", "dict", "to_dict"):
        if hasattr(obj, attr) and callable(getattr(obj, attr)):
            try:
                return getattr(obj, attr)()
            except Exception:
                pass
    # As a last resort, store the string representation
    return str(obj)


def _encode_stream_event_line(event_payload: Dict[str, Any]) -> str:
    """Encode a structured stream event frame for the web client parser."""
    return f"{STREAM_EVENT_PREFIX}{json.dumps(event_payload, default=_safe_json_default)}\n"


router = APIRouter(prefix="/api", tags=["api"])


# --- App settings (GET/PUT) ---
class AppSettingsUpdate(BaseModel):
    system_prompt: Optional[str] = None


@router.get("/settings")
async def get_settings():
    """Return current app settings. DB-stored: system_prompt. Read-only from env: database_url, oci_*, cors_origins, backend_url."""
    data = await get_app_settings()
    
    # Read-only env values
    if settings.oracle_db_dsn:
        data["database_url"] = f"oracle+oracledb://{settings.oracle_db_user}:***@{settings.oracle_db_dsn}"
    else:
        data["database_url"] = settings.database_url
    data["oci_config_file"] = settings.oci_config_file
    data["oci_profile"] = settings.oci_profile
    data["backend_url"] = settings.backend_url
    data["cors_origins"] = settings.cors_origins
    # Return the default system prompt template when not yet configured
    if not data.get("system_prompt"):
        data["system_prompt"] = DEFAULT_SYSTEM_PROMPT_TEMPLATE.strip()
    return data


@router.put("/settings")
async def put_settings(body: AppSettingsUpdate):
    """Update app settings. Currently only system_prompt is writable."""
    data = body.model_dump(exclude_unset=True)
    if "system_prompt" in data:
        data["system_prompt"] = (data["system_prompt"] or "").strip()
    await set_app_settings(data)
    return await get_app_settings()


# Admin: model configs (for dropdown selection later)
class ModelConfigItem(BaseModel):
    """Single row for PUT /admin/models (replace-all)."""
    model_id: str
    enabled: bool = True
    text_input: bool = True
    image_input: bool = False
    pdf_input: bool = False
    web_search: bool = False


class ModelConfigResponse(BaseModel):
    """Single row for GET /admin/models."""
    id: int
    model_id: str
    enabled: bool
    text_input: bool
    image_input: bool
    pdf_input: bool
    web_search: bool

    class Config:
        from_attributes = True


@router.get("/admin/models", response_model=List[ModelConfigResponse])
async def get_admin_models(db: AsyncSession = Depends(get_db)):
    """Get all model configs (for Admin UI table)."""
    result = await db.execute(select(ModelConfig).order_by(ModelConfig.id))
    return result.scalars().all()


@router.put("/admin/models", response_model=List[ModelConfigResponse])
async def put_admin_models(body: List[ModelConfigItem], db: AsyncSession = Depends(get_db)):
    """Replace all model configs with the given list (for Admin UI Save)."""
    await db.execute(delete(ModelConfig))
    for item in body:
        if not (item.model_id or "").strip():
            continue
        db.add(ModelConfig(
            model_id=item.model_id.strip(),
            enabled=item.enabled,
            text_input=item.text_input,
            image_input=item.image_input,
            pdf_input=item.pdf_input,
            web_search=item.web_search,
        ))
    await db.commit()
    result = await db.execute(select(ModelConfig).order_by(ModelConfig.id))
    return result.scalars().all()


# --- Admin: System Prompt (GET / PUT / DELETE) ---

class SystemPromptUpdate(BaseModel):
    system_prompt: str


@router.get("/admin/system-prompt")
async def get_system_prompt_setting():
    """Return the current system prompt (from DB) and the hardcoded default."""
    data = await get_app_settings()
    stored = (data.get("system_prompt") or "").strip()
    return {
        "system_prompt": stored or DEFAULT_SYSTEM_PROMPT_TEMPLATE.strip(),
        "default_system_prompt": DEFAULT_SYSTEM_PROMPT_TEMPLATE.strip(),
        "is_custom": bool(stored),
    }


@router.put("/admin/system-prompt")
async def put_system_prompt_setting(body: SystemPromptUpdate):
    """Save a custom system prompt."""
    prompt = (body.system_prompt or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="system_prompt cannot be empty")
    await set_app_settings({"system_prompt": prompt})
    return {
        "system_prompt": prompt,
        "default_system_prompt": DEFAULT_SYSTEM_PROMPT_TEMPLATE.strip(),
        "is_custom": True,
    }


@router.delete("/admin/system-prompt")
async def delete_system_prompt_setting():
    """Reset the system prompt to the hardcoded default."""
    await set_app_settings({"system_prompt": ""})
    return {
        "system_prompt": DEFAULT_SYSTEM_PROMPT_TEMPLATE.strip(),
        "default_system_prompt": DEFAULT_SYSTEM_PROMPT_TEMPLATE.strip(),
        "is_custom": False,
    }


# --- Admin: Supervisor Prompt (GET / PUT / DELETE) ---

class SupervisorPromptUpdate(BaseModel):
    supervisor_prompt: str


@router.get("/admin/supervisor-prompt")
async def get_supervisor_prompt_setting():
    """Return the current supervisor prompt (from DB) and the hardcoded default."""
    data = await get_app_settings()
    stored = (data.get("supervisor_prompt") or "").strip()
    return {
        "supervisor_prompt": stored or DEFAULT_SUPERVISOR_PROMPT.strip(),
        "default_supervisor_prompt": DEFAULT_SUPERVISOR_PROMPT.strip(),
        "is_custom": bool(stored),
    }


@router.put("/admin/supervisor-prompt")
async def put_supervisor_prompt_setting(body: SupervisorPromptUpdate):
    """Save a custom supervisor prompt."""
    prompt = (body.supervisor_prompt or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="supervisor_prompt cannot be empty")
    await set_app_settings({"supervisor_prompt": prompt})
    return {
        "supervisor_prompt": prompt,
        "default_supervisor_prompt": DEFAULT_SUPERVISOR_PROMPT.strip(),
        "is_custom": True,
    }


@router.delete("/admin/supervisor-prompt")
async def delete_supervisor_prompt_setting():
    """Reset the supervisor prompt to the hardcoded default."""
    await set_app_settings({"supervisor_prompt": ""})
    return {
        "supervisor_prompt": DEFAULT_SUPERVISOR_PROMPT.strip(),
        "default_supervisor_prompt": DEFAULT_SUPERVISOR_PROMPT.strip(),
        "is_custom": False,
    }


# --- Worker Agents CRUD (Supervisor-Worker pattern) ---

class WorkerAgentCreate(BaseModel):
    name: str
    description: str | None = None
    system_prompt: str | None = None
    model_id: str | None = None
    a2a_discovery_url: str | None = None
    a2a_auth_type: str | None = None
    a2a_auth_token: str | None = None
    a2a_token_url: str | None = None
    a2a_user: str | None = None
    a2a_password: str | None = None
    a2a_scope: str | None = None
    a2a_continuation_enabled: bool = True
    a2a_continuation_extract_paths: list[str] | None = None
    a2a_continuation_inject_path: str | None = None
    delegation_input_mode: Literal["supervisor_task", "latest_user_message"] = "supervisor_task"
    response_mode: Literal["supervised", "passthrough"] = "supervised"
    is_active: bool = True


class WorkerAgentUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    system_prompt: str | None = None
    model_id: str | None = None
    a2a_discovery_url: str | None = None
    a2a_auth_type: str | None = None
    a2a_auth_token: str | None = None
    a2a_token_url: str | None = None
    a2a_user: str | None = None
    a2a_password: str | None = None
    a2a_scope: str | None = None
    a2a_continuation_enabled: bool | None = None
    a2a_continuation_extract_paths: list[str] | None = None
    a2a_continuation_inject_path: str | None = None
    delegation_input_mode: Literal["supervisor_task", "latest_user_message"] | None = None
    response_mode: Literal["supervised", "passthrough"] | None = None
    is_active: bool | None = None


class WorkerAgentResponse(BaseModel):
    id: int
    name: str
    description: str | None
    system_prompt: str | None
    model_id: str | None
    a2a_discovery_url: str | None
    a2a_auth_type: str | None
    a2a_auth_token: str | None
    a2a_token_url: str | None
    a2a_user: str | None
    a2a_password: str | None
    a2a_scope: str | None
    a2a_continuation_enabled: bool
    a2a_continuation_extract_paths: list[str]
    a2a_continuation_inject_path: str | None
    delegation_input_mode: Literal["supervisor_task", "latest_user_message"]
    response_mode: Literal["supervised", "passthrough"]
    is_active: bool
    created_at: str
    tools: list[str]  # List of tool names assigned to this worker

    class Config:
        from_attributes = True


def _worker_to_response(worker: WorkerAgent) -> dict:
    """Convert WorkerAgent ORM object to response dict."""
    try:
        raw_paths = json.loads(worker.a2a_continuation_extract_paths) if worker.a2a_continuation_extract_paths else []
    except Exception:
        raw_paths = []
    extract_paths = [str(p).strip() for p in (raw_paths or []) if str(p).strip()]
    if not extract_paths:
        extract_paths = ["$.result.contextId", "$.contextId"]
    delegation_mode = ((worker.delegation_input_mode or "supervisor_task").strip().lower())
    if delegation_mode not in ("supervisor_task", "latest_user_message"):
        delegation_mode = "supervisor_task"
    return {
        "id": worker.id,
        "name": worker.name,
        "description": worker.description,
        "system_prompt": worker.system_prompt,
        "model_id": worker.model_id,
        "a2a_discovery_url": worker.a2a_discovery_url,
        "a2a_auth_type": worker.a2a_auth_type,
        "a2a_auth_token": worker.a2a_auth_token,
        "a2a_token_url": worker.a2a_token_url,
        "a2a_user": worker.a2a_user,
        "a2a_password": worker.a2a_password,
        "a2a_scope": worker.a2a_scope,
        "a2a_continuation_enabled": bool(getattr(worker, "a2a_continuation_enabled", True)),
        "a2a_continuation_extract_paths": extract_paths,
        "a2a_continuation_inject_path": (worker.a2a_continuation_inject_path or "$.params.message.contextId"),
        "delegation_input_mode": delegation_mode,
        "response_mode": (worker.response_mode or "supervised"),
        "is_active": worker.is_active,
        "created_at": worker.created_at.isoformat() if worker.created_at else "",
        "tools": [m.tool_name for m in (worker.tool_mappings or [])],
    }


@router.get("/workers")
async def get_workers(db: AsyncSession = Depends(get_db)):
    """Get all worker agents with their tool assignments."""
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(WorkerAgent).options(selectinload(WorkerAgent.tool_mappings)).order_by(WorkerAgent.id)
    )
    workers = result.scalars().all()
    return [_worker_to_response(w) for w in workers]


@router.post("/workers")
async def create_worker(body: WorkerAgentCreate, db: AsyncSession = Depends(get_db)):
    """Create a new worker agent."""
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Worker name is required")
    # Check uniqueness
    existing = await db.execute(select(WorkerAgent).where(WorkerAgent.name == name))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"Worker '{name}' already exists")
    worker = WorkerAgent(
        name=name,
        description=(body.description or "").strip() or None,
        system_prompt=(body.system_prompt or "").strip() or None,
        model_id=(body.model_id or "").strip() or None,
        a2a_discovery_url=(body.a2a_discovery_url or "").strip() or None,
        a2a_auth_type=(body.a2a_auth_type or "").strip() or None,
        a2a_auth_token=(body.a2a_auth_token or "").strip() or None,
        a2a_token_url=(body.a2a_token_url or "").strip() or None,
        a2a_user=(body.a2a_user or "").strip() or None,
        a2a_password=(body.a2a_password or "").strip() or None,
        a2a_scope=(body.a2a_scope or "").strip() or None,
        a2a_continuation_enabled=bool(body.a2a_continuation_enabled),
        a2a_continuation_extract_paths=json.dumps([
            p.strip() for p in (body.a2a_continuation_extract_paths or []) if isinstance(p, str) and p.strip()
        ]) if body.a2a_continuation_extract_paths is not None else json.dumps(["$.result.contextId", "$.contextId"]),
        a2a_continuation_inject_path=(body.a2a_continuation_inject_path or "").strip() or "$.params.message.contextId",
        delegation_input_mode=(body.delegation_input_mode or "supervisor_task").strip().lower(),
        response_mode=(body.response_mode or "supervised").strip().lower(),
        is_active=body.is_active,
        created_at=datetime.utcnow(),
    )
    db.add(worker)
    await db.commit()
    await db.refresh(worker)
    # Re-fetch with tool_mappings loaded
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(WorkerAgent).options(selectinload(WorkerAgent.tool_mappings)).where(WorkerAgent.id == worker.id)
    )
    worker = result.scalar_one()
    # Rebuild graph if in supervisor mode
    await _rebuild_graph_if_supervisor()
    return _worker_to_response(worker)


@router.put("/workers/{worker_id}")
async def update_worker(worker_id: int, body: WorkerAgentUpdate, db: AsyncSession = Depends(get_db)):
    """Update a worker agent."""
    result = await db.execute(select(WorkerAgent).where(WorkerAgent.id == worker_id))
    worker = result.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Worker not found")
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Worker name cannot be empty")
        # Check uniqueness (excluding self)
        dup = await db.execute(select(WorkerAgent).where(WorkerAgent.name == name, WorkerAgent.id != worker_id))
        if dup.scalar_one_or_none():
            raise HTTPException(status_code=409, detail=f"Worker '{name}' already exists")
        worker.name = name
    if body.description is not None:
        worker.description = body.description.strip() or None
    if body.system_prompt is not None:
        worker.system_prompt = body.system_prompt.strip() or None
    if body.model_id is not None:
        worker.model_id = body.model_id.strip() or None
    if body.a2a_discovery_url is not None:
        worker.a2a_discovery_url = body.a2a_discovery_url.strip() or None
    if body.a2a_auth_type is not None:
        worker.a2a_auth_type = body.a2a_auth_type.strip() or None
    if body.a2a_auth_token is not None:
        worker.a2a_auth_token = body.a2a_auth_token.strip() or None
    if body.a2a_token_url is not None:
        worker.a2a_token_url = body.a2a_token_url.strip() or None
    if body.a2a_user is not None:
        worker.a2a_user = body.a2a_user.strip() or None
    if body.a2a_password is not None:
        worker.a2a_password = body.a2a_password.strip() or None
    if body.a2a_scope is not None:
        worker.a2a_scope = body.a2a_scope.strip() or None
    if body.a2a_continuation_enabled is not None:
        worker.a2a_continuation_enabled = bool(body.a2a_continuation_enabled)
    if body.a2a_continuation_extract_paths is not None:
        worker.a2a_continuation_extract_paths = json.dumps([
            p.strip() for p in (body.a2a_continuation_extract_paths or []) if isinstance(p, str) and p.strip()
        ])
    if body.a2a_continuation_inject_path is not None:
        worker.a2a_continuation_inject_path = body.a2a_continuation_inject_path.strip() or None
    if body.delegation_input_mode is not None:
        worker.delegation_input_mode = body.delegation_input_mode.strip().lower()
    if body.response_mode is not None:
        worker.response_mode = body.response_mode.strip().lower()
    if body.is_active is not None:
        worker.is_active = body.is_active
    await db.commit()
    # Re-fetch with tool_mappings
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(WorkerAgent).options(selectinload(WorkerAgent.tool_mappings)).where(WorkerAgent.id == worker_id)
    )
    worker = result.scalar_one()
    await _rebuild_graph_if_supervisor()
    return _worker_to_response(worker)


@router.delete("/workers/{worker_id}")
async def delete_worker(worker_id: int, db: AsyncSession = Depends(get_db)):
    """Delete a worker agent and its tool mappings."""
    result = await db.execute(select(WorkerAgent).where(WorkerAgent.id == worker_id))
    worker = result.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Worker not found")
    await db.delete(worker)
    await db.commit()
    await _rebuild_graph_if_supervisor()
    return {"status": "deleted", "id": worker_id}


@router.put("/workers/{worker_id}/tools")
async def set_worker_tools(worker_id: int, body: dict, db: AsyncSession = Depends(get_db)):
    """Set the list of tool names assigned to a worker. Body: {"tools": ["tool1", "tool2"]}"""
    result = await db.execute(select(WorkerAgent).where(WorkerAgent.id == worker_id))
    worker = result.scalar_one_or_none()
    if not worker:
        raise HTTPException(status_code=404, detail="Worker not found")
    tool_names = body.get("tools", [])
    if not isinstance(tool_names, list):
        raise HTTPException(status_code=400, detail="tools must be a list of strings")
    # Delete existing mappings
    await db.execute(delete(WorkerAgentToolMapping).where(WorkerAgentToolMapping.worker_agent_id == worker_id))
    # Insert new mappings
    for name in tool_names:
        name = (name or "").strip()
        if name:
            db.add(WorkerAgentToolMapping(worker_agent_id=worker_id, tool_name=name))
    await db.commit()
    # Re-fetch
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(WorkerAgent).options(selectinload(WorkerAgent.tool_mappings)).where(WorkerAgent.id == worker_id)
    )
    worker = result.scalar_one()
    await _rebuild_graph_if_supervisor()
    return _worker_to_response(worker)


# --- Agent Mode (react / supervisor) ---

@router.get("/agent-mode")
async def get_agent_mode():
    """Get the current agent mode."""
    data = await get_app_settings()
    return {"mode": data.get("agent_mode", "react")}


@router.put("/agent-mode")
async def set_agent_mode(body: dict):
    """Set agent mode to 'react' or 'supervisor'. Triggers graph rebuild."""
    mode = (body.get("mode") or "").strip().lower()
    if mode not in ("react", "supervisor"):
        raise HTTPException(status_code=400, detail="mode must be 'react' or 'supervisor'")
    await set_app_settings({"agent_mode": mode})
    await ensure_graph_uses_current_tools()
    return {"mode": mode}


async def _rebuild_graph_if_supervisor():
    """Rebuild the agent graph if currently in supervisor mode (worker changes affect the graph)."""
    try:
        from app.app_settings import _settings_cache
        if _settings_cache.get("agent_mode") == "supervisor":
            await ensure_graph_uses_current_tools()
    except Exception:
        pass


ALLOWED_IMAGE_MIME_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
PDF_MIME_TYPE = "application/pdf"
MAX_ATTACHMENTS_PER_MESSAGE = 6  # Combined images + PDFs
# Keep this conservative to protect DB and request size. (UI already limits count; backend enforces size.)
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5MB
MAX_PDF_BYTES = 10 * 1024 * 1024  # 10MB
# OCI input_file file_url has a length limit; above this we fall back to text extraction
MAX_PDF_BYTES_FOR_DATA_URL = 2 * 1024 * 1024  # 2MB


def _mime_to_ext(mime_type: str | None) -> str:
    m = (mime_type or "").lower().strip()
    if m == "image/jpeg":
        return "jpg"
    if m == "image/png":
        return "png"
    if m == "image/webp":
        return "webp"
    if m == "image/gif":
        return "gif"
    return "bin"


def _ext_from_data_url(data_url: str) -> str:
    """
    Best-effort extension from `data:image/<type>;base64,...`.
    Falls back to bin when parsing fails.
    """
    if not isinstance(data_url, str):
        return "bin"
    s = data_url.strip()
    if not s.startswith("data:"):
        return "bin"
    header = s.split(",", 1)[0]
    mime = header[5:].split(";", 1)[0].strip()
    return _mime_to_ext(mime)


def _replace_data_image_urls_with_filenames(text: str) -> str:
    """
    Replace any `data:image/...` data URLs inside an arbitrary string with
    `[Image: image-<n>.<ext>]` placeholders.
    """
    if not isinstance(text, str) or "data:image/" not in text:
        return text

    # Match data URLs (stop at first whitespace or quote)
    pattern = re.compile(r"data:image/[^\\s\"']+")
    counter = {"n": 0}

    def repl(match: re.Match) -> str:
        counter["n"] += 1
        ext = _ext_from_data_url(match.group(0))
        return f"[Image: image-{counter['n']}.{ext}]"

    return pattern.sub(repl, text)


def _parse_image_data_url(data_url: str) -> Tuple[str, bytes]:
    """
    Parse a data URL like: data:image/png;base64,AAAA...
    Returns (mime_type, decoded_bytes). Raises HTTPException on invalid input.
    """
    if not isinstance(data_url, str) or not data_url.strip():
        raise HTTPException(status_code=400, detail="Invalid image data_url")
    s = data_url.strip()
    if not s.startswith("data:"):
        raise HTTPException(status_code=400, detail="Invalid image data_url (must start with data:)")
    try:
        header, b64 = s.split(",", 1)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid image data_url (missing comma)")
    header_lower = header.lower()
    if ";base64" not in header_lower:
        raise HTTPException(status_code=400, detail="Invalid image data_url (must be base64)")
    # header: data:<mime>;base64
    mime_part = header[5:].split(";", 1)[0].strip()
    if mime_part not in ALLOWED_IMAGE_MIME_TYPES:
        raise HTTPException(status_code=400, detail=f"Unsupported image type: {mime_part}")
    try:
        data = base64.b64decode(b64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid image base64 payload")
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail=f"Image too large (max {MAX_IMAGE_BYTES} bytes)")
    return mime_part, data


def _parse_pdf_data_url(data_url: str) -> Tuple[str, bytes]:
    """
    Parse a data URL like: data:application/pdf;base64,AAAA...
    Returns (mime_type, decoded_bytes). Raises HTTPException on invalid input.
    """
    if not isinstance(data_url, str) or not data_url.strip():
        raise HTTPException(status_code=400, detail="Invalid PDF data_url")
    s = data_url.strip()
    if not s.startswith("data:"):
        raise HTTPException(status_code=400, detail="Invalid PDF data_url (must start with data:)")
    try:
        header, b64 = s.split(",", 1)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid PDF data_url (missing comma)")
    header_lower = header.lower()
    if ";base64" not in header_lower:
        raise HTTPException(status_code=400, detail="Invalid PDF data_url (must be base64)")
    mime_part = header[5:].split(";", 1)[0].strip()
    if mime_part != PDF_MIME_TYPE:
        raise HTTPException(status_code=400, detail=f"Expected {PDF_MIME_TYPE}, got {mime_part}")
    try:
        data = base64.b64decode(b64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid PDF base64 payload")
    if len(data) > MAX_PDF_BYTES:
        raise HTTPException(status_code=400, detail=f"PDF too large (max {MAX_PDF_BYTES} bytes)")
    return mime_part, data


def _attachment_to_data_url(mime_type: str, data_bytes: bytes) -> str:
    """
    Convert stored attachment bytes to a data URL for use in image_url content parts.
    """
    b64 = base64.b64encode(data_bytes).decode("ascii")
    return f"data:{mime_type};base64,{b64}"


def _extract_text_from_pdf(data_bytes: bytes) -> str:
    """
    Extract text from PDF bytes. Returns empty string on failure.
    Used to send PDF content as text to OCI (data URLs are too long for input_file).
    """
    try:
        from pypdf import PdfReader  # type: ignore
        import io
        reader = PdfReader(io.BytesIO(data_bytes))
        parts = []
        for page in reader.pages:
            text = page.extract_text()
            if text and isinstance(text, str):
                parts.append(text.strip())
        return "\n\n".join(parts).strip() if parts else ""
    except (ImportError, Exception):
        return ""


def _make_thumbnail_bytes(mime_type: str, data: bytes) -> Optional[bytes]:
    """
    Best-effort thumbnail generator. Uses Pillow if available; otherwise returns None.
    """
    try:
        from PIL import Image  # type: ignore
        import io
    except Exception:
        return None
    try:
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGBA") if im.mode not in ("RGB", "RGBA") else im
            max_size = (320, 320)
            im.thumbnail(max_size)
            out = io.BytesIO()
            # Prefer keeping original mime when possible
            if mime_type == "image/png":
                im.save(out, format="PNG", optimize=True)
                return out.getvalue()
            if mime_type == "image/webp":
                im.save(out, format="WEBP", quality=70, method=6)
                return out.getvalue()
            if mime_type == "image/gif":
                # GIF thumbnails can be tricky; fallback to PNG thumbnail
                im.save(out, format="PNG", optimize=True)
                return out.getvalue()
            # default jpeg
            im_rgb = im.convert("RGB")
            im_rgb.save(out, format="JPEG", quality=75, optimize=True)
            return out.getvalue()
    except Exception:
        return None


def _normalize_tool_call_id(tool_id: str) -> str:
    """Canonical form for tool call id so 'fc_xxx' and 'xxx' match."""
    if not tool_id:
        return ""
    s = str(tool_id).strip()
    if s.startswith("fc_"):
        return s[3:] if len(s) > 3 else s
    return s


def _tool_calls_from_state_messages(messages: List[BaseMessage]) -> List[Dict[str, Any]]:
    """Derive tool_calls list from graph state messages (AIMessage with tool_calls + ToolMessages)."""
    tool_calls: List[Dict[str, Any]] = []
    pending_calls: List[Dict[str, Any]] = []  # {id, canonical_id, name, args}
    for msg in messages:
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            for i, tc in enumerate(msg.tool_calls):
                tc_id = tc.get("id", f"tc-{i}") if isinstance(tc, dict) else getattr(tc, "id", f"tc-{i}")
                name = tc.get("name", "") if isinstance(tc, dict) else getattr(tc, "name", "")
                args = tc.get("args", {}) if isinstance(tc, dict) else getattr(tc, "args", {})
                pending_calls.append({
                    "id": tc_id,
                    "canonical_id": _normalize_tool_call_id(tc_id),
                    "name": name,
                    "args": args,
                })
        elif isinstance(msg, ToolMessage):
            call_id = getattr(msg, "tool_call_id", None) or ""
            canonical_call_id = _normalize_tool_call_id(call_id)
            content = getattr(msg, "content", "") or ""
            extra = getattr(msg, "additional_kwargs", None) or {}
            invoked_at = extra.get("invoked_at")
            duration_ms = extra.get("duration_ms")
            matched = False
            for j, pc in enumerate(pending_calls):
                if pc["id"] == call_id or pc["canonical_id"] == canonical_call_id:
                    tool_calls.append({
                        "sequence": len(tool_calls) + 1,
                        "name": pc["name"],
                        "args": pc["args"],
                        "output": content,
                        "invoked_at": invoked_at,
                        "duration_ms": duration_ms,
                    })
                    pending_calls.pop(j)
                    matched = True
                    break
            if not matched and pending_calls:
                # Second pass: match by position (first unmatched ToolMessage -> first pending call)
                tool_calls.append({
                    "sequence": len(tool_calls) + 1,
                    "name": pending_calls[0]["name"],
                    "args": pending_calls[0]["args"],
                    "output": content,
                    "invoked_at": invoked_at,
                    "duration_ms": duration_ms,
                })
                pending_calls.pop(0)
    return tool_calls


def _tool_calls_from_raw_response(
    raw_tool_calls: List[Dict[str, Any]],
    messages: List[BaseMessage],
) -> List[Dict[str, Any]]:
    """Build tool_calls list from capture raw_response.tool_calls and match outputs to ToolMessages."""
    if not raw_tool_calls:
        return []
    tool_messages = [m for m in messages if isinstance(m, ToolMessage)]
    used_tool_msg_indices: set = set()
    result: List[Dict[str, Any]] = []
    for seq, raw in enumerate(raw_tool_calls, start=1):
        name = raw.get("name") or ""
        raw_args = raw.get("arguments") or raw.get("args") or "{}"
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args if isinstance(raw_args, dict) else {})
        except json.JSONDecodeError:
            args = {}
        raw_id = raw.get("id") or ""
        canonical_raw = _normalize_tool_call_id(raw_id)
        output = ""
        invoked_at = None
        duration_ms = None
        for ti, tm in enumerate(tool_messages):
            if ti in used_tool_msg_indices:
                continue
            call_id = getattr(tm, "tool_call_id", None) or ""
            if _normalize_tool_call_id(call_id) == canonical_raw or call_id == raw_id:
                output = getattr(tm, "content", "") or ""
                extra = getattr(tm, "additional_kwargs", None) or {}
                invoked_at = extra.get("invoked_at")
                duration_ms = extra.get("duration_ms")
                used_tool_msg_indices.add(ti)
                break
        if not output and len(tool_messages) > 0:
            for ti in range(len(tool_messages)):
                if ti not in used_tool_msg_indices:
                    tm = tool_messages[ti]
                    output = getattr(tm, "content", "") or ""
                    extra = getattr(tm, "additional_kwargs", None) or {}
                    invoked_at = extra.get("invoked_at")
                    duration_ms = extra.get("duration_ms")
                    used_tool_msg_indices.add(ti)
                    break
        result.append({
            "sequence": seq,
            "name": name,
            "args": args,
            "output": output,
            "invoked_at": invoked_at,
            "duration_ms": duration_ms,
        })
    return result


def _tool_calls_from_raw_response_dict(raw_response: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Build tool_calls list from a raw_response dict (no messages available).
    Used when serving execution-details and meta.tool_calls is empty.
    Checks raw_response['tool_calls'] first (accumulated list from agent), then raw_response['output'].
    Returns list in execution order with sequence, name, args, output (output empty when no messages).
    """
    if not isinstance(raw_response, dict):
        return []
    # 1) Prefer explicit accumulated tool_calls from agent
    raw_tc = raw_response.get("tool_calls")
    if isinstance(raw_tc, list) and raw_tc:
        result: List[Dict[str, Any]] = []
        for seq, raw in enumerate(raw_tc, start=1):
            name = raw.get("name") or ""
            raw_args = raw.get("arguments") or raw.get("args") or "{}"
            try:
                args = (
                    json.loads(raw_args)
                    if isinstance(raw_args, str)
                    else (raw_args if isinstance(raw_args, dict) else {})
                )
            except json.JSONDecodeError:
                args = {}
            result.append({"sequence": seq, "name": name, "args": args, "output": ""})
        return result
    # 2) Fallback: collect function_call items from response.output
    output = raw_response.get("output")
    items = _collect_function_call_items(output)
    if not items:
        return []
    result = []
    for seq, item in enumerate(items, start=1):
        name = item.get("name") or ""
        args = item.get("args") or {}
        result.append({"sequence": seq, "name": name, "args": args, "output": ""})
    return result


def _serialize_messages_for_execution_metadata(messages: List[BaseMessage]) -> List[Dict[str, Any]]:
    """Convert LangChain messages to a list of plain dicts (role, content, optional tool_calls) for storage."""
    out: List[Dict[str, Any]] = []
    for msg in messages:
        if isinstance(msg, HumanMessage):
            content = msg.content
            if isinstance(content, list):
                # Multimodal content: replace images with filenames, keep text.
                parts_out: List[str] = []
                img_idx = 0
                for part in content:
                    if isinstance(part, dict):
                        ptype = part.get("type")
                        if ptype == "text":
                            txt = part.get("text")
                            if isinstance(txt, str) and txt.strip():
                                parts_out.append(txt)
                            continue
                        if ptype == "image_url":
                            img_idx += 1
                            url = None
                            image_url = part.get("image_url")
                            if isinstance(image_url, dict):
                                url = image_url.get("url")
                            ext = _ext_from_data_url(url) if isinstance(url, str) else "bin"
                            parts_out.append(f"[Image: image-{img_idx}.{ext}]")
                            continue
                        if ptype == "file_url":
                            file_name = part.get("file_name") or "document.pdf"
                            parts_out.append(f"[File: {file_name}]")
                            continue
                    # Unknown part type: stringify but still redact any data URLs inside
                    parts_out.append(_replace_data_image_urls_with_filenames(str(part)))
                out.append({"role": "user", "content": "\n".join(parts_out).strip()})
            else:
                out.append({"role": "user", "content": content if isinstance(content, str) else _replace_data_image_urls_with_filenames(str(content))})
        elif isinstance(msg, AIMessage):
            content = msg.content
            entry: Dict[str, Any] = {
                "role": "assistant",
                "content": content if isinstance(content, str) else (str(content) if content else ""),
            }
            tool_calls = getattr(msg, "tool_calls", None)
            if tool_calls and isinstance(tool_calls, list):
                entry["tool_calls"] = [
                    {"name": (tc.get("name") if isinstance(tc, dict) else getattr(tc, "name", "")), "id": (tc.get("id") if isinstance(tc, dict) else getattr(tc, "id", ""))}
                    for tc in tool_calls
                ]
            out.append(entry)
        else:
            # ToolMessage or other: store as assistant follow-up or skip; for simplicity store role+content
            role = getattr(msg, "type", "assistant")
            if hasattr(role, "lower"):
                role = "assistant" if role != "human" else "user"
            else:
                role = "assistant"
            content = getattr(msg, "content", "") or ""
            out.append({"role": role, "content": content if isinstance(content, str) else str(content)})
    return out


# Pydantic models for request/response
class ServerCreate(BaseModel):
    name: str
    transport_type: str = 'sse'  # 'sse', 'stdio', or 'streamable_http'
    url: str | None = None
    api_key: str | None = None
    command: str | None = None
    args: str | None = None  # JSON string for arguments array
    env: str | None = None  # JSON string for environment variables dict
    cwd: str | None = None
    exclude_optional_params: bool = False
    include_in_llm: bool = True
    system_instruction: str | None = None
    oauth2_access_token_url: str | None = None
    oauth2_client_id: str | None = None
    oauth2_client_secret: str | None = None
    oauth2_scope: str | None = None

    @field_validator('transport_type')
    @classmethod
    def validate_transport_type(cls, v):
        if v not in ['sse', 'stdio', 'streamable_http']:
            raise ValueError("transport_type must be 'sse', 'stdio', or 'streamable_http'")
        return v
    
    @field_validator('args', 'env')
    @classmethod
    def validate_json_fields(cls, v, info):
        if v is None or v == '':
            return None
        try:
            parsed = json.loads(v)
            if info.field_name == 'args' and not isinstance(parsed, list):
                raise ValueError("args must be a JSON array")
            if info.field_name == 'env' and not isinstance(parsed, dict):
                raise ValueError("env must be a JSON object")
            return v  # Return original string, we'll parse it later
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON in {info.field_name}: {str(e)}")
    
    @model_validator(mode='after')
    def validate_transport_specific_fields(self):
        if self.transport_type in ('sse', 'streamable_http'):
            if not self.url:
                raise ValueError("url is required for SSE and streamable_http transport")
        elif self.transport_type == 'stdio':
            if not self.command:
                raise ValueError("command is required for Stdio transport")
        return self

    @model_validator(mode='after')
    def validate_oauth_fields(self):
        oauth_fields = [
            self.oauth2_access_token_url,
            self.oauth2_client_id,
            self.oauth2_client_secret,
            self.oauth2_scope,
        ]
        has_any = any(f and (f.strip() if isinstance(f, str) else True) for f in oauth_fields)
        if has_any:
            if not (self.oauth2_access_token_url and (self.oauth2_access_token_url or "").strip()):
                raise ValueError("oauth2_access_token_url is required when using OAuth 2.0")
            if not (self.oauth2_client_id and (self.oauth2_client_id or "").strip()):
                raise ValueError("oauth2_client_id is required when using OAuth 2.0")
            # oauth2_client_secret optional on update (leave blank to keep current)
        return self


class ServerResponse(BaseModel):
    id: int
    name: str
    transport_type: str
    url: str | None
    api_key: str | None
    command: str | None
    args: str | None
    env: str | None
    cwd: str | None
    is_active: bool
    exclude_optional_params: bool = False
    include_in_llm: bool = True
    system_instruction: str | None = None
    oauth2_access_token_url: str | None = None
    oauth2_client_id: str | None = None
    oauth2_scope: str | None = None
    # oauth2_client_secret is intentionally omitted from response

    class Config:
        from_attributes = True


class ConversationCreate(BaseModel):
    title: str = "New Conversation"
    user_name: str = "User"


class ConversationResponse(BaseModel):
    id: int
    title: str
    user_name: str
    created_at: str
    updated_at: str

    class Config:
        from_attributes = True


class ConversationUpdate(BaseModel):
    title: str


class MessageResponse(BaseModel):
    id: int
    role: str
    content: str
    created_at: str
    conversation_id: int
    attachments: Optional[List[Dict[str, Any]]] = None
    model_id: Optional[str] = None
    worker_sequence: Optional[List[Dict[str, Any]]] = None

    class Config:
        from_attributes = True


@router.get("/servers", response_model=List[ServerResponse])
async def get_servers(db: AsyncSession = Depends(get_db)):
    """Get all MCP servers."""
    result = await db.execute(select(MCPServer))
    servers = result.scalars().all()
    return servers


class ToolVisibilityUpdate(BaseModel):
    tool_name: str
    enabled: bool


@router.get("/servers/tools")
async def get_server_tools(db: AsyncSession = Depends(get_db)):
    """Get tools for all servers. Each tool includes full_name, enabled, description (display), and original_description."""
    try:
        all_tools = mcp_manager.get_all_server_tools()
        result = await db.execute(select(MCPServer))
        servers = result.scalars().all()
        include_by_server: Dict[str, bool] = {s.name: bool(getattr(s, "include_in_llm", True)) for s in servers}
        # Enrich each tool with full_name, enabled, description (override or original), original_description
        enriched: Dict[str, List[Dict[str, Any]]] = {}
        for server_name, tools_list in all_tools.items():
            server_include = include_by_server.get(server_name, True)
            enriched[server_name] = []
            for t in tools_list:
                full_name = _sanitize_tool_name_for_oci(server_name, t.get("name", ""))
                original_desc = t.get("description") or f"Tool from {server_name}"
                display_desc = get_tool_description_override(full_name) or original_desc
                tool_enabled = is_tool_enabled(full_name)
                approval = get_tool_approval_config_for_display(full_name)
                enriched[server_name].append({
                    **t,
                    "full_name": full_name,
                    "enabled": tool_enabled,
                    "server_include_in_llm": server_include,
                    "effective_enabled": bool(server_include and tool_enabled),
                    "description": display_desc,
                    "original_description": original_desc,
                    "require_approval": approval["require_approval"],
                    "primary_action_label": approval["primary_action_label"],
                    "secondary_action_label": approval["secondary_action_label"],
                })
        return {
            "status": "success",
            "server_tools": enriched
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting server tools: {str(e)}")


@router.patch("/servers/tools/visibility")
async def patch_tool_visibility(body: ToolVisibilityUpdate, db: AsyncSession = Depends(get_db)):
    """Update whether a tool is visible to the LLM. Persisted in DB."""
    try:
        await set_tool_visibility(body.tool_name, body.enabled, db)
        return {"status": "success", "tool_name": body.tool_name, "enabled": body.enabled}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error updating tool visibility: {str(e)}")


class ToolApprovalUpdate(BaseModel):
    tool_name: str
    require_approval: Optional[bool] = None
    primary_action_label: Optional[str] = None
    secondary_action_label: Optional[str] = None


@router.patch("/servers/tools/approval")
async def patch_tool_approval(body: ToolApprovalUpdate, db: AsyncSession = Depends(get_db)):
    """Update human-in-the-loop approval config for a tool. Persisted in DB."""
    try:
        # If only tool_name provided, we need current display config to preserve labels
        from app.tool_approval import get_tool_approval_config_for_display
        current = get_tool_approval_config_for_display(body.tool_name)
        require_approval = body.require_approval if body.require_approval is not None else current["require_approval"]
        primary = (body.primary_action_label or current["primary_action_label"] or "").strip() or "Approve"
        secondary = (body.secondary_action_label or current["secondary_action_label"] or "").strip() or "Reject"
        await set_tool_approval_config(
            body.tool_name,
            require_approval=require_approval,
            primary_action_label=primary,
            secondary_action_label=secondary,
            db=db,
        )
        return {
            "status": "success",
            "tool_name": body.tool_name,
            "require_approval": require_approval,
            "primary_action_label": primary,
            "secondary_action_label": secondary,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error updating tool approval: {str(e)}")


class ToolDescriptionUpdate(BaseModel):
    tool_name: str
    description: str


@router.patch("/servers/tools/description")
async def patch_tool_description(body: ToolDescriptionUpdate, db: AsyncSession = Depends(get_db)):
    """Update tool description override. Persisted in DB; used in LLM payload."""
    try:
        await set_tool_description_override(body.tool_name, body.description, db)
        return {"status": "success", "tool_name": body.tool_name}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error updating tool description: {str(e)}")


@router.delete("/servers/tools/description/{tool_name:path}")
async def delete_tool_description(tool_name: str, db: AsyncSession = Depends(get_db)):
    """Remove tool description override; tool reverts to original MCP description."""
    try:
        await delete_tool_description_override(tool_name, db)
        return {"status": "success", "tool_name": tool_name}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error deleting tool description override: {str(e)}")


@router.post("/servers", response_model=ServerResponse)
async def create_server(server: ServerCreate, db: AsyncSession = Depends(get_db)):
    """Create a new MCP server."""
    try:
        print(f"[API] Creating server: name={server.name}, transport_type={server.transport_type}")
        
        # Check if server with same name already exists
        existing = await db.execute(
            select(MCPServer).where(MCPServer.name == server.name)
        )
        if existing.scalar_one_or_none():
            raise HTTPException(status_code=400, detail="Server with this name already exists")
        
        # Normalize API key: empty string becomes None
        api_key = server.api_key if server.api_key and server.api_key.strip() else None
        
        # Normalize JSON fields: empty strings become None
        args = server.args if server.args and server.args.strip() else None
        env = server.env if server.env and server.env.strip() else None
        
        # Normalize system_instruction: empty string becomes None
        system_instruction = (server.system_instruction or "").strip() or None
        oauth2_access_token_url = (server.oauth2_access_token_url or "").strip() or None
        oauth2_client_id = (server.oauth2_client_id or "").strip() or None
        oauth2_client_secret = (server.oauth2_client_secret or "").strip() or None
        oauth2_scope = (server.oauth2_scope or "").strip() or None

        # Create new server
        db_server = MCPServer(
            name=server.name,
            transport_type=server.transport_type,
            url=server.url,
            api_key=api_key,
            command=server.command,
            args=args,
            env=env,
            cwd=server.cwd if server.cwd and server.cwd.strip() else None,
            is_active=True,
            exclude_optional_params=getattr(server, "exclude_optional_params", False),
            include_in_llm=getattr(server, "include_in_llm", True),
            system_instruction=system_instruction,
            oauth2_access_token_url=oauth2_access_token_url,
            oauth2_client_id=oauth2_client_id,
            oauth2_client_secret=oauth2_client_secret,
            oauth2_scope=oauth2_scope,
        )
        db.add(db_server)
        await db.commit()
        await db.refresh(db_server)
        
        print(f"[API] Server created successfully: id={db_server.id}, name={db_server.name}")
        return db_server
    except HTTPException:
        raise
    except Exception as e:
        print(f"[API] Error creating server: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Error creating server: {str(e)}")


@router.put("/servers/{server_id}", response_model=ServerResponse)
async def update_server(server_id: int, server: ServerCreate, db: AsyncSession = Depends(get_db)):
    """Update an existing MCP server."""
    # Get the server
    result = await db.execute(select(MCPServer).where(MCPServer.id == server_id))
    db_server = result.scalar_one_or_none()
    
    if not db_server:
        raise HTTPException(status_code=404, detail="Server not found")
    
    # Check if another server with the same name exists (excluding current server)
    existing = await db.execute(
        select(MCPServer).where(MCPServer.name == server.name, MCPServer.id != server_id)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Server with this name already exists")
    
    # Normalize API key: empty string becomes None
    api_key = server.api_key if server.api_key and server.api_key.strip() else None
    
    # Normalize JSON fields: empty strings become None
    args = server.args if server.args and server.args.strip() else None
    env = server.env if server.env and server.env.strip() else None

    # OAuth fields: update only when provided; leave client_secret unchanged when blank (keep current)
    db_server.oauth2_access_token_url = (server.oauth2_access_token_url or "").strip() or None
    db_server.oauth2_client_id = (server.oauth2_client_id or "").strip() or None
    if server.oauth2_client_secret is not None and (server.oauth2_client_secret or "").strip():
        db_server.oauth2_client_secret = (server.oauth2_client_secret or "").strip()
    elif not (server.oauth2_access_token_url or "").strip() and not (server.oauth2_client_id or "").strip():
        db_server.oauth2_client_secret = None  # Clear when OAuth is disabled
    db_server.oauth2_scope = (server.oauth2_scope or "").strip() or None

    # Update server
    db_server.name = server.name
    db_server.transport_type = server.transport_type
    db_server.url = server.url
    db_server.api_key = api_key
    db_server.command = server.command
    db_server.args = args
    db_server.env = env
    db_server.cwd = server.cwd if server.cwd and server.cwd.strip() else None
    db_server.exclude_optional_params = getattr(server, "exclude_optional_params", False)
    db_server.include_in_llm = getattr(server, "include_in_llm", True)
    db_server.system_instruction = (server.system_instruction or "").strip() or None

    await db.commit()
    await db.refresh(db_server)
    
    return db_server


@router.delete("/servers/{server_id}")
async def delete_server(server_id: int, db: AsyncSession = Depends(get_db)):
    """Delete an MCP server."""
    result = await db.execute(select(MCPServer).where(MCPServer.id == server_id))
    db_server = result.scalar_one_or_none()
    
    if not db_server:
        raise HTTPException(status_code=404, detail="Server not found")
    
    await db.execute(delete(MCPServer).where(MCPServer.id == server_id))
    await db.commit()
    
    return {"status": "success", "message": "Server deleted successfully"}


@router.post("/servers/refresh")
async def refresh_tools():
    """Refresh tools from all active MCP servers."""
    try:
        await mcp_manager.refresh_tools()
        from app.mcp_manager import ACTIVE_TOOLS
        return {
            "status": "success",
            "message": f"Refreshed tools from {len(mcp_manager._sessions)} servers",
            "tools_count": len(ACTIVE_TOOLS)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error refreshing tools: {str(e)}")


@router.get("/servers/connection-status")
async def get_connection_status():
    """Get connection status for all MCP servers."""
    try:
        statuses = mcp_manager.get_all_connection_statuses()
        return {
            "status": "success",
            "connections": statuses
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting connection status: {str(e)}")


@router.get("/servers/{server_name}/connection-status")
async def get_server_connection_status(server_name: str):
    """Get connection status for a specific MCP server."""
    try:
        status = mcp_manager.get_connection_status(server_name)
        if not status.get('has_session'):
            raise HTTPException(status_code=404, detail=f"Server {server_name} not found")
        return {
            "status": "success",
            "connection": status
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting connection status: {str(e)}")


@router.post("/conversations", response_model=ConversationResponse)
async def create_conversation(
    conversation: ConversationCreate,
    db: AsyncSession = Depends(get_db)
):
    """Create a new conversation."""
    db_conversation = Conversation(
        title=conversation.title,
        user_name=conversation.user_name,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow()
    )
    db.add(db_conversation)
    await db.commit()
    await db.refresh(db_conversation)
    
    return {
        "id": db_conversation.id,
        "title": db_conversation.title,
        "user_name": db_conversation.user_name,
        "created_at": db_conversation.created_at.isoformat(),
        "updated_at": db_conversation.updated_at.isoformat(),
    }


@router.get("/conversations", response_model=List[ConversationResponse])
async def get_conversations(db: AsyncSession = Depends(get_db)):
    """Get all conversations, ordered by updated_at (most recent first)."""
    result = await db.execute(
        select(Conversation)
        .order_by(desc(Conversation.updated_at))
    )
    conversations = result.scalars().all()
    
    return [
        {
            "id": conv.id,
            "title": conv.title,
            "user_name": conv.user_name,
            "created_at": conv.created_at.isoformat(),
            "updated_at": conv.updated_at.isoformat(),
        }
        for conv in conversations
    ]


@router.post("/conversations/cleanup")
async def cleanup_old_conversations(
    older_than_days: int = 7,
    use_created_at: bool = False,
    db: AsyncSession = Depends(get_db),
):
    """Delete conversations (and their messages and attachments) older than the given number of days."""
    cutoff = datetime.utcnow() - timedelta(days=older_than_days)
    column = Conversation.created_at if use_created_at else Conversation.updated_at
    result = await db.execute(select(Conversation).where(column < cutoff))
    conversations = result.scalars().all()
    for conversation in conversations:
        await db.delete(conversation)
    await db.commit()
    return {"deleted_count": len(conversations)}


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Delete a conversation and all its messages."""
    result = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id)
    )
    conversation = result.scalar_one_or_none()
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    
    await db.delete(conversation)
    await db.commit()
    return {"message": "Conversation deleted"}


@router.patch("/conversations/{conversation_id}", response_model=ConversationResponse)
async def update_conversation(
    conversation_id: int,
    body: ConversationUpdate,
    db: AsyncSession = Depends(get_db)
):
    """Update a conversation's title."""
    result = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id)
    )
    conversation = result.scalar_one_or_none()
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conversation.title = body.title
    conversation.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(conversation)
    return {
        "id": conversation.id,
        "title": conversation.title,
        "user_name": conversation.user_name,
        "created_at": conversation.created_at.isoformat(),
        "updated_at": conversation.updated_at.isoformat(),
    }


@router.get("/conversations/{conversation_id}/messages", response_model=List[MessageResponse])
async def get_conversation_messages(
    conversation_id: int,
    db: AsyncSession = Depends(get_db)
):
    """Get all messages for a specific conversation."""
    # Verify conversation exists
    conv_result = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id)
    )
    conversation = conv_result.scalar_one_or_none()
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    
    # Get messages for this conversation
    result = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.created_at)
    )
    messages = result.scalars().all()

    # Fetch attachments for all messages in one query, then group by message_id
    msg_ids = [m.id for m in messages]
    attachments_by_msg: Dict[int, List[Dict[str, Any]]] = {}
    if msg_ids:
        base_url = (settings.backend_url or "").strip().rstrip("/") or "http://localhost:8000"
        att_result = await db.execute(
            select(ChatMessageAttachment).where(ChatMessageAttachment.message_id.in_(msg_ids))
        )
        atts = att_result.scalars().all()
        for a in atts:
            att_dict: Dict[str, Any] = {
                "id": a.id,
                "mime_type": a.mime_type,
                "full_url": f"{base_url}/api/attachments/{a.id}",
            }
            if getattr(a, "file_name", None):
                att_dict["file_name"] = a.file_name
            if a.mime_type in ALLOWED_IMAGE_MIME_TYPES:
                att_dict["thumbnail_url"] = f"{base_url}/api/attachments/{a.id}/thumbnail"
            attachments_by_msg.setdefault(a.message_id, []).append(att_dict)
    
    out: List[Dict[str, Any]] = []
    for msg in messages:
        item: Dict[str, Any] = {
            "id": msg.id,
            "role": msg.role,
            "content": msg.content,
            "created_at": msg.created_at.isoformat(),
            "conversation_id": msg.conversation_id,
            "attachments": attachments_by_msg.get(msg.id) or [],
        }
        if msg.execution_metadata and msg.role == "assistant":
            try:
                meta = json.loads(msg.execution_metadata)
                if isinstance(meta, dict) and meta.get("model_id"):
                    item["model_id"] = meta["model_id"]
                if isinstance(meta, dict):
                    worker_execs = meta.get("worker_executions")
                    if isinstance(worker_execs, list) and worker_execs:
                        sequence: List[Dict[str, Any]] = []
                        for idx, we in enumerate(worker_execs, start=1):
                            if not isinstance(we, dict):
                                continue
                            worker_name = str(we.get("worker_name") or "").strip()
                            if not worker_name:
                                continue
                            tool_calls = we.get("tool_calls")
                            tool_count = len(tool_calls) if isinstance(tool_calls, list) else 0
                            duration_ms_raw = we.get("duration_ms")
                            duration_ms = int(duration_ms_raw) if isinstance(duration_ms_raw, (int, float)) else None
                            sequence.append({
                                "step": idx,
                                "worker_name": worker_name,
                                "tool_count": tool_count,
                                "duration_ms": duration_ms,
                            })
                        if sequence:
                            item["worker_sequence"] = sequence
            except (TypeError, ValueError):
                pass
        out.append(item)
    return out


@router.get("/attachments/{attachment_id}")
async def get_attachment_full(
    attachment_id: int,
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(ChatMessageAttachment).where(ChatMessageAttachment.id == attachment_id))
    att = res.scalar_one_or_none()
    if att is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    return Response(content=att.data_bytes, media_type=att.mime_type)


@router.get("/attachments/{attachment_id}/thumbnail")
async def get_attachment_thumbnail(
    attachment_id: int,
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(ChatMessageAttachment).where(ChatMessageAttachment.id == attachment_id))
    att = res.scalar_one_or_none()
    if att is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if att.mime_type not in ALLOWED_IMAGE_MIME_TYPES:
        raise HTTPException(status_code=404, detail="No thumbnail for non-image attachment")
    content = att.thumbnail_bytes if att.thumbnail_bytes else att.data_bytes
    return Response(content=content, media_type=att.mime_type)


@router.get("/conversations/{conversation_id}/messages/{message_id}/execution-details")
async def get_message_execution_details(
    conversation_id: int,
    message_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Get execution metadata (prompt, tool invocations) for an assistant message. On demand for popup."""
    conv_result = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id)
    )
    if conv_result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    msg_result = await db.execute(
        select(ChatMessage).where(
            ChatMessage.id == message_id,
            ChatMessage.conversation_id == conversation_id,
        )
    )
    msg = msg_result.scalar_one_or_none()
    if msg is None:
        raise HTTPException(status_code=404, detail="Message not found")
    if msg.role != "assistant":
        raise HTTPException(status_code=400, detail="Execution details are only available for assistant messages")
    if not msg.execution_metadata:
        raise HTTPException(status_code=404, detail="No execution details for this message")
    try:
        meta = json.loads(msg.execution_metadata)
    except (TypeError, ValueError):
        raise HTTPException(status_code=500, detail="Invalid execution metadata")
    # Defensive: sanitize any old rows that stored image data URLs in prompt_messages
    if isinstance(meta, dict) and isinstance(meta.get("prompt_messages"), list):
        for pm in meta["prompt_messages"]:
            if isinstance(pm, dict) and isinstance(pm.get("content"), str):
                pm["content"] = _replace_data_image_urls_with_filenames(pm["content"])
    # If tool_calls is empty but raw_response exists, derive tool_calls (in execution order) and persist
    if not meta.get("tool_calls") and isinstance(meta.get("raw_response"), dict):
        derived = _tool_calls_from_raw_response_dict(meta["raw_response"])
        if derived:
            meta["tool_calls"] = derived
            msg.execution_metadata = json.dumps(meta, default=_safe_json_default)
            await db.commit()
    return meta


@router.post("/chat")
async def chat_endpoint(request: dict, background_tasks: BackgroundTasks):
    """Chat endpoint that uses the agent with MCP tools and streams simple text."""
    async def generate_chat_responses():
        full_response = ""
        user_message_content = ""
        conversation_id = None
        is_first_message = False
        
        # Create a new database session for this request
        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            yield_limit_message = False
            try:
                # Extract conversation_id and messages from request
                conversation_id = request.get("conversation_id")
                messages_data = request.get("messages", [])
                user_message_id: Optional[int] = None
                
                # If no conversation_id provided, create a new conversation
                if not conversation_id:
                    db_conversation = Conversation(
                        title="New Conversation",
                        user_name="User",
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow()
                    )
                    db.add(db_conversation)
                    await db.commit()
                    await db.refresh(db_conversation)
                    conversation_id = db_conversation.id
                    is_first_message = True
                else:
                    # Verify conversation exists and update its updated_at
                    conv_result = await db.execute(
                        select(Conversation).where(Conversation.id == conversation_id)
                    )
                    conversation = conv_result.scalar_one_or_none()
                    if conversation:
                        conversation.updated_at = datetime.utcnow()
                        await db.commit()

                # If conversation_id was provided by client, check whether this is the first saved message.
                # This covers the web app flow that creates conversations via POST /api/conversations.
                if not is_first_message and conversation_id:
                    count_result = await db.execute(
                        select(func.count(ChatMessage.id)).where(ChatMessage.conversation_id == conversation_id)
                    )
                    existing_count = int(count_result.scalar() or 0)
                    is_first_message = existing_count == 0
                
                # Save the last user message to database
                if messages_data:
                    last_message = messages_data[-1]
                    if last_message.get("role") == "user":
                        user_message_content = last_message.get("content", "")
                        # Save user message to database
                        user_msg = ChatMessage(
                            role="user",
                            content=user_message_content,
                            created_at=datetime.utcnow(),
                            conversation_id=conversation_id
                        )
                        db.add(user_msg)
                        await db.commit()
                        await db.refresh(user_msg)
                        user_message_id = user_msg.id

                        if is_first_message and user_message_content.strip() and conversation_id:
                            background_tasks.add_task(
                                generate_and_save_conversation_title,
                                int(conversation_id),
                                user_message_content,
                            )

                        # Persist images and PDFs on the last user message as attachments
                        images = last_message.get("images") or []
                        files = last_message.get("files") or []
                        if not isinstance(images, list):
                            images = []
                        if not isinstance(files, list):
                            files = []
                        total_attachments = len(images) + len(files)
                        if total_attachments > MAX_ATTACHMENTS_PER_MESSAGE:
                            raise HTTPException(
                                status_code=400,
                                detail=f"Too many attachments (max {MAX_ATTACHMENTS_PER_MESSAGE} total)",
                            )
                        for img in images:
                            data_url = img.get("data_url") if isinstance(img, dict) else img
                            if not isinstance(data_url, str) or not data_url.strip():
                                continue
                            mime_type, data = _parse_image_data_url(data_url)
                            thumb = _make_thumbnail_bytes(mime_type, data)
                            db.add(
                                ChatMessageAttachment(
                                    message_id=user_msg.id,
                                    mime_type=mime_type,
                                    data_bytes=data,
                                    thumbnail_bytes=thumb,
                                    created_at=datetime.utcnow(),
                                )
                            )
                        for f in files:
                            data_url = f.get("data_url") if isinstance(f, dict) else f
                            file_name = (f.get("file_name") or "document.pdf") if isinstance(f, dict) else "document.pdf"
                            if not isinstance(data_url, str) or not data_url.strip():
                                continue
                            mime_type, data = _parse_pdf_data_url(data_url)
                            db.add(
                                ChatMessageAttachment(
                                    message_id=user_msg.id,
                                    mime_type=mime_type,
                                    data_bytes=data,
                                    thumbnail_bytes=None,
                                    file_name=file_name,
                                    created_at=datetime.utcnow(),
                                )
                            )
                        if images or files:
                            await db.commit()
                
                # Resolve model_id and model capabilities so we don't send image/PDF to models that don't support them
                model_id = (request.get("model_id") or "").strip() or "openai.gpt-4o"
                model_config_result = await db.execute(
                    select(ModelConfig).where(ModelConfig.model_id == model_id).limit(1)
                )
                model_config_row = model_config_result.scalar_one_or_none()
                model_image_input = model_config_row.image_input if model_config_row is not None else True
                model_pdf_input = model_config_row.pdf_input if model_config_row is not None else True

                # Build full conversation history for the LLM from the database so every user message
                # includes its image content (Base64) from attachments; UI continues to show filenames.
                # Skip image/PDF parts when the selected model does not support them (avoids provider errors e.g. ZDR).
                langchain_messages = []
                msg_result = await db.execute(
                    select(ChatMessage)
                    .where(ChatMessage.conversation_id == conversation_id)
                    .order_by(ChatMessage.created_at)
                )
                db_messages = msg_result.scalars().all()
                msg_ids = [m.id for m in db_messages]
                attachments_by_msg: Dict[int, List[Any]] = {}
                if msg_ids:
                    att_result = await db.execute(
                        select(ChatMessageAttachment).where(ChatMessageAttachment.message_id.in_(msg_ids))
                    )
                    atts = att_result.scalars().all()
                    for a in atts:
                        attachments_by_msg.setdefault(a.message_id, []).append(a)
                backend_url = (settings.backend_url or "").rstrip("/")
                for msg in db_messages:
                    if msg.role == "user":
                        content = msg.content or ""
                        atts = attachments_by_msg.get(msg.id) or []
                        if atts:
                            content_parts: List[dict] = [{"type": "text", "text": content}]
                            for a in atts:
                                if a.mime_type == PDF_MIME_TYPE:
                                    if not model_pdf_input:
                                        continue
                                    file_name = getattr(a, "file_name", None) or "document.pdf"
                                    if len(a.data_bytes) <= MAX_PDF_BYTES_FOR_DATA_URL:
                                        # Pass PDF as base64 data URL (same mechanism as images); OCI accepts up to length limit
                                        content_parts.append({"type": "file_url", "file_url": _attachment_to_data_url(a.mime_type, a.data_bytes), "file_name": file_name})
                                    else:
                                        # Large PDF: fall back to text extraction to avoid OCI "string too long"
                                        pdf_text = _extract_text_from_pdf(a.data_bytes)
                                        if pdf_text:
                                            content_parts.append({"type": "text", "text": f"Content of attached PDF ({file_name}):\n\n{pdf_text}"})
                                        else:
                                            # Send PDF as input_file (filename + file_data) instead of fallback text
                                            content_parts.append({"type": "file_url", "file_url": _attachment_to_data_url(a.mime_type, a.data_bytes), "file_name": file_name})
                                else:
                                    if not model_image_input:
                                        continue
                                    data_url = _attachment_to_data_url(a.mime_type, a.data_bytes)
                                    content_parts.append({"type": "image_url", "image_url": {"url": data_url}})
                            langchain_messages.append(HumanMessage(content=content_parts))
                        else:
                            langchain_messages.append(HumanMessage(content=content))
                    elif msg.role == "assistant":
                        langchain_messages.append(AIMessage(content=msg.content or ""))
                
                # 1. Refresh tools from all active MCP servers (mutates ACTIVE_TOOLS in place)
                print("[CHAT] Refreshing MCP tools...")
                await mcp_manager.refresh_tools()
                print("[CHAT] MCP tools refreshed, rebuilding graph...")
                # 2. Recreate graph so chatbot + ToolNode use the updated tool list
                await ensure_graph_uses_current_tools()
                print("[CHAT] Graph rebuilt successfully")
                
                # Build system prompt from MCP server settings (include_in_llm, system_instruction)
                mcp_result = await db.execute(select(MCPServer))
                servers = mcp_result.scalars().all()
                # Use admin-configured system prompt if set
                _app_settings = await get_app_settings()
                _custom_prompt = (_app_settings.get("system_prompt") or "").strip() or None
                system_prompt = build_system_prompt(servers, custom_template=_custom_prompt)
                
                # Log tools passed to LLM for verification
                from app.mcp_manager import ACTIVE_TOOLS
                from app.agent import get_all_tools
                all_tools = get_all_tools()
                print(f"[CHAT] Tools passed to LLM: {len(all_tools)} total ({len(ACTIVE_TOOLS)} from MCP)")
                for i, t in enumerate(all_tools):
                    print(f"  [{i+1}] {t.name}")
                
                # Serialize prompt for execution metadata (provider-agnostic)
                prompt_messages = _serialize_messages_for_execution_metadata(langchain_messages)

                # 3. Run agent with queue-based streaming (tokens from OCI path; non-OCI yields nothing until done)
                web_search_enabled = bool(request.get("web_search_enabled", False))
                stream_queue: Queue = Queue()
                thread_id = f"chat_{conversation_id}_{user_message_id or 0}"
                stream_config = {"configurable": {"thread_id": thread_id}}
                # Load supervisor prompt for supervisor-worker mode
                _supervisor_prompt_raw = (_app_settings.get("supervisor_prompt") or "").strip() or None
                loop = asyncio.get_running_loop()
                future = loop.run_in_executor(
                    None,
                    lambda: run_graph_streaming(
                        stream_queue,
                        langchain_messages,
                        main_loop=loop,
                        web_search_enabled=web_search_enabled,
                        system_prompt=system_prompt,
                        model_id=model_id,
                        stream_config=stream_config,
                        supervisor_prompt=_supervisor_prompt_raw,
                    ),
                )
                ended_with_pending_approval = False
                while True:
                    item = await loop.run_in_executor(None, stream_queue.get)
                    if item is STREAM_GRAPH_DONE:
                        break
                    if isinstance(item, dict) and item.get("type") == "stream_event":
                        event = item.get("event") or {}
                        if isinstance(event, dict):
                            yield _encode_stream_event_line(event)
                        continue
                    if isinstance(item, dict) and item.get("type") == PENDING_APPROVAL:
                        ended_with_pending_approval = True
                        pending_line = "\n" + json.dumps({
                            "type": "pending_approval",
                            "thread_id": item.get("thread_id", ""),
                            "conversation_id": conversation_id,
                            "payload": item.get("payload") or {},
                        }) + "\n"
                        yield pending_line
                        continue
                    if item is not None and not isinstance(item, dict):
                        full_response += item
                        yield item
                last_state, capture = await future

                if ended_with_pending_approval:
                    # Persist any streamed assistant content before HITL interrupt so partial worker
                    # outputs are not lost when the UI refreshes messages.
                    if full_response.strip() and conversation_id:
                        pending_meta: Dict[str, Any] = {
                            "prompt_messages": prompt_messages,
                            "tool_calls": [],
                            "model_id": model_id,
                            "pending_approval": True,
                        }
                        if isinstance(capture, dict):
                            if capture.get("mode"):
                                pending_meta["mode"] = capture["mode"]
                            if capture.get("supervisor_prompt"):
                                pending_meta["supervisor_prompt"] = capture["supervisor_prompt"]
                            if capture.get("worker_executions"):
                                pending_meta["worker_executions"] = capture["worker_executions"]
                        try:
                            assistant_msg = ChatMessage(
                                role="assistant",
                                content=full_response,
                                created_at=datetime.utcnow(),
                                conversation_id=conversation_id,
                                execution_metadata=json.dumps(pending_meta, default=_safe_json_default),
                            )
                            db.add(assistant_msg)
                            conv_result = await db.execute(
                                select(Conversation).where(Conversation.id == conversation_id)
                            )
                            conversation = conv_result.scalar_one_or_none()
                            if conversation:
                                conversation.updated_at = datetime.utcnow()
                            await db.commit()
                        except Exception:
                            # Best-effort persistence only; resume flow should continue regardless.
                            pass
                    # Do not run normal post-stream finalization; client will call /resume.
                    return

                # If no tokens were streamed (e.g. non-OCI or empty reply), yield full content once from final state
                if not full_response and last_state and last_state.get("messages"):
                    msgs = last_state["messages"]
                    if msgs:
                        last = msgs[-1]
                        if isinstance(last, AIMessage):
                            content = getattr(last, "content", None) or ""
                            if isinstance(content, str) and content.strip():
                                full_response = content
                                yield content
                # If still no content (model returned empty), yield a fallback so the user always sees a response
                if not full_response or not full_response.strip():
                    fallback = (
                        "I couldn't generate a response for that request. Please try again or rephrase your question."
                    )
                    full_response = fallback
                    yield fallback

                # When MAX_TOOL_INVOCATIONS was hit, show user-friendly message and still save with execution_metadata.
                # We set full_response here but yield it only after saving, so the client's loadMessages() sees the message.
                yield_limit_message = False
                messages = last_state.get("messages") or [] if last_state else []
                tool_invocation_count = sum(1 for m in messages if isinstance(m, ToolMessage))
                if tool_invocation_count >= MAX_TOOL_INVOCATIONS and (not full_response or not full_response.strip()):
                    full_response = (
                        f"Maximum number of tool invocations ({MAX_TOOL_INVOCATIONS}) reached for this question. "
                        "Execution has been stopped. Use the execution details icon below to view the full trace of prompts, responses, and tool calls."
                    )
                    yield_limit_message = True

                # Derive tool_calls from final state messages (AIMessage + ToolMessage pairs)
                tool_calls = _tool_calls_from_state_messages(last_state.get("messages") or [])

                # Fallback: if derived list is empty but capture has raw_response.tool_calls, build from that
                if not tool_calls and isinstance(capture, dict):
                    raw_response = capture.get("raw_response") or {}
                    raw_tc = raw_response.get("tool_calls") if isinstance(raw_response, dict) else None
                    if raw_tc and isinstance(raw_tc, list):
                        tool_calls = _tool_calls_from_raw_response(
                            raw_tc,
                            last_state.get("messages") or [],
                        )
                # Second fallback: derive from raw_response dict (e.g. accumulated list or output) so we persist order
                if not tool_calls and isinstance(capture, dict) and isinstance(capture.get("raw_response"), dict):
                    tool_calls = _tool_calls_from_raw_response_dict(capture["raw_response"])

                # Save assistant response to database after streaming completes.
                # Always persist execution_metadata (at least prompt_messages, tool_calls, model_id)
                # so the execution details popup can show content instead of 404.
                meta: Dict[str, Any] = {"prompt_messages": prompt_messages, "tool_calls": tool_calls, "model_id": model_id}
                if isinstance(capture, dict):
                    if "full_prompt" in capture:
                        meta["full_prompt"] = capture["full_prompt"]
                    if "raw_response" in capture:
                        meta["raw_response"] = capture["raw_response"]
                    # Supervisor-Worker mode fields
                    if capture.get("mode"):
                        meta["mode"] = capture["mode"]
                    if capture.get("supervisor_prompt"):
                        meta["supervisor_prompt"] = capture["supervisor_prompt"]
                    if capture.get("worker_executions"):
                        meta["worker_executions"] = capture["worker_executions"]
                try:
                    graph_mermaid = get_graph_mermaid()
                    if graph_mermaid:
                        meta["graph_mermaid"] = graph_mermaid
                except Exception:
                    pass
                execution_metadata_value = json.dumps(meta, default=_safe_json_default)
                if full_response and conversation_id:
                    assistant_msg = ChatMessage(
                        role="assistant",
                        content=full_response,
                        created_at=datetime.utcnow(),
                        conversation_id=conversation_id,
                        execution_metadata=execution_metadata_value,
                    )
                    db.add(assistant_msg)
                    # Update conversation's updated_at timestamp
                    conv_result = await db.execute(
                        select(Conversation).where(Conversation.id == conversation_id)
                    )
                    conversation = conv_result.scalar_one_or_none()
                    if conversation:
                        conversation.updated_at = datetime.utcnow()
                    await db.commit()

                # Yield limit message after save so the client sees it and loadMessages() will find it in DB
                if yield_limit_message and full_response:
                    yield full_response
                
            except Exception as e:
                import traceback
                logger = logging.getLogger("app.api")
                logger.exception("Chat request failed: %s", e)
                error_msg = f"Error in chat: {str(e)}\n{traceback.format_exc()}"
                # Send error as text so streaming client sees it
                yield f"\n\nError: {error_msg}"
                # Persist an assistant message with real error so user and Execution details see it
                if conversation_id:
                    fallback_content = (full_response or "").strip()
                    if not fallback_content:
                        fallback_content = (
                            "The request encountered an error. Please try again.\n\nError: "
                            + str(e)[:800]
                        )
                    execution_metadata_value = json.dumps({
                        "error": error_msg[:10000],
                        "error_type": type(e).__name__,
                    })
                    try:
                        assistant_msg = ChatMessage(
                            role="assistant",
                            content=fallback_content[:10000],
                            created_at=datetime.utcnow(),
                            conversation_id=conversation_id,
                            execution_metadata=execution_metadata_value,
                        )
                        db.add(assistant_msg)
                        conv_result = await db.execute(
                            select(Conversation).where(Conversation.id == conversation_id)
                        )
                        conv = conv_result.scalar_one_or_none()
                        if conv:
                            conv.updated_at = datetime.utcnow()
                        await db.commit()
                    except Exception:
                        pass
    
    return StreamingResponse(
        generate_chat_responses(),
        media_type="text/plain",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        }
    )


@router.post("/chat/resume")
async def chat_resume_endpoint(request: dict):
    """
    Resume the graph after a human-in-the-loop approval. Streams the rest of the response.
    Body: { "conversation_id": int, "thread_id": str, "resume": { "approved": bool }, "model_id"?: str }
    """
    conversation_id = request.get("conversation_id")
    thread_id = (request.get("thread_id") or "").strip()
    resume = request.get("resume")
    if conversation_id is None or not thread_id or not isinstance(resume, dict):
        raise HTTPException(status_code=400, detail="conversation_id, thread_id, and resume (object) are required")
    # Validate thread_id belongs to this conversation
    expected_prefix = f"chat_{conversation_id}_"
    if not thread_id.startswith(expected_prefix):
        raise HTTPException(status_code=400, detail="thread_id does not match conversation_id")
    model_id = (request.get("model_id") or "").strip() or "openai.gpt-4o"

    async def generate_resume_responses():
        full_response = ""
        execution_capture: Dict[str, Any] = {}
        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            try:
                mcp_result = await db.execute(select(MCPServer))
                servers = mcp_result.scalars().all()
                # Use admin-configured system prompt if set
                _app_settings_resume = await get_app_settings()
                _custom_prompt_resume = (_app_settings_resume.get("system_prompt") or "").strip() or None
                system_prompt = build_system_prompt(servers, custom_template=_custom_prompt_resume)
            except Exception:
                system_prompt = ""
        stream_queue: Queue = Queue()
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(
            None,
            lambda: run_graph_resume_streaming(
                stream_queue,
                thread_id,
                resume,
                main_loop=loop,
                system_prompt=system_prompt,
                model_id=model_id,
            ),
        )
        while True:
            item = await loop.run_in_executor(None, stream_queue.get)
            if item is STREAM_GRAPH_DONE:
                break
            if isinstance(item, dict) and item.get("type") == "stream_event":
                event = item.get("event") or {}
                if isinstance(event, dict):
                    yield _encode_stream_event_line(event)
                continue
            if isinstance(item, dict) and item.get("type") == PENDING_APPROVAL:
                pending_line = "\n" + json.dumps({
                    "type": "pending_approval",
                    "thread_id": item.get("thread_id", ""),
                    "conversation_id": conversation_id,
                    "payload": item.get("payload") or {},
                }) + "\n"
                yield pending_line
                continue
            if item is not None and not isinstance(item, dict):
                full_response += item
                yield item
        last_state, capture = await future
        if isinstance(capture, dict):
            execution_capture = capture
        # If we got a final assistant message, save it
        if full_response.strip() and conversation_id and last_state:
            msgs = last_state.get("messages") or []
            if msgs:
                last = msgs[-1]
                if isinstance(last, AIMessage):
                    content = getattr(last, "content", None) or ""
                    if isinstance(content, str) and content.strip():
                        full_response = content
        if full_response.strip() and conversation_id:
            async with AsyncSessionLocal() as db:
                try:
                    resume_meta_obj: Dict[str, Any] = {
                        "prompt_messages": [],
                        "tool_calls": [],
                        "model_id": model_id,
                        "resumed": True,
                    }
                    if execution_capture.get("mode"):
                        resume_meta_obj["mode"] = execution_capture["mode"]
                    if execution_capture.get("supervisor_prompt"):
                        resume_meta_obj["supervisor_prompt"] = execution_capture["supervisor_prompt"]
                    if execution_capture.get("worker_executions"):
                        resume_meta_obj["worker_executions"] = execution_capture["worker_executions"]
                    resume_meta = json.dumps(resume_meta_obj, default=_safe_json_default)
                    assistant_msg = ChatMessage(
                        role="assistant",
                        content=full_response[:10000],
                        created_at=datetime.utcnow(),
                        conversation_id=conversation_id,
                        execution_metadata=resume_meta,
                    )
                    db.add(assistant_msg)
                    conv_result = await db.execute(
                        select(Conversation).where(Conversation.id == conversation_id)
                    )
                    conv = conv_result.scalar_one_or_none()
                    if conv:
                        conv.updated_at = datetime.utcnow()
                    await db.commit()
                except Exception:
                    pass

    return StreamingResponse(
        generate_resume_responses(),
        media_type="text/plain",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


# ---------------------------------------------------------------------------
# SQL Sandbox: direct SQL execution & LLM re-analysis
# ---------------------------------------------------------------------------

SQL_REANALYZE_SYSTEM_PROMPT = """\
You are re-analyzing SQL query results that a user has manually edited and re-run \
via the SQL Sandbox feature.

Original user question: {original_question}
Edited SQL query:
```sql
{sql}
```
Query results (JSON, max 100 rows):
```json
{results}
```

Instructions:
1. Briefly explain what this query returns.
2. Highlight key insights from the data.
3. If the data is suitable for visualization, generate an appropriate Vega-Lite \
chart specification as a fenced JSON code block (```json ... ```).
"""


@router.post("/sql/execute")
async def sql_sandbox_execute(request: dict):
    """
    SQL Sandbox — execute a user-edited SQL query directly (bypasses the LLM).

    Layer 2 validation runs here; Layer 3 runs inside the MCP tool.
    Only SELECT / WITH queries are allowed.
    """
    from app.sql_validator import validate_read_only_sql
    from app.mcp_manager import ACTIVE_TOOLS

    sql = (request.get("sql") or "").strip()
    if not sql:
        raise HTTPException(status_code=400, detail="sql is required")

    # --- Layer 2: backend validation ---
    rejection = validate_read_only_sql(sql)
    if rejection is not None:
        raise HTTPException(status_code=400, detail=f"Read-only violation: {rejection}")

    # Find the execute_read_only_sql tool from ACTIVE_TOOLS
    tool = None
    for t in ACTIVE_TOOLS:
        if t.name.endswith("execute_read_only_sql"):
            tool = t
            break

    if tool is None:
        raise HTTPException(
            status_code=503,
            detail="NL2SQL MCP server is not connected. Please refresh tools in Settings.",
        )

    # Invoke the tool (Layer 3 validation runs inside the MCP server)
    try:
        result = await tool.ainvoke({"sql_query": sql})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"SQL execution failed: {str(e)}")

    # Parse the result — it comes back as a JSON string from MCP
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (json.JSONDecodeError, TypeError):
            pass

    return result


@router.post("/sql/reanalyze")
async def sql_sandbox_reanalyze(request: dict, background_tasks: BackgroundTasks):
    """
    SQL Sandbox — feed edited SQL + results back through the LLM for
    explanation, insights, and optional re-visualization.

    Streams the LLM response. Saves it as a new assistant message.
    """
    sql = (request.get("sql") or "").strip()
    results = request.get("results")
    conversation_id = request.get("conversation_id")
    original_question = request.get("original_question", "")
    model_id = (request.get("model_id") or "").strip() or "openai.gpt-4o"

    if not sql or results is None:
        raise HTTPException(status_code=400, detail="sql and results are required")

    # Build the dedicated reanalysis prompt
    results_json = json.dumps(results, default=_safe_json_default)[:8000]  # cap size
    reanalyze_prompt = SQL_REANALYZE_SYSTEM_PROMPT.format(
        original_question=original_question or "(not provided)",
        sql=sql,
        results=results_json,
    )

    # Build messages for the graph
    from langchain_core.messages import SystemMessage
    messages = [
        SystemMessage(content=reanalyze_prompt),
        HumanMessage(content="Please analyze the above SQL results, explain the data, highlight key insights, and generate a visualization if appropriate."),
    ]

    async def generate_reanalyze_responses():
        full_response = ""
        stream_queue: Queue = Queue()
        loop = asyncio.get_running_loop()

        future = loop.run_in_executor(
            None,
            lambda: run_graph_streaming(
                stream_queue,
                messages,
                main_loop=loop,
                web_search_enabled=False,
                system_prompt=reanalyze_prompt,
                model_id=model_id,
            ),
        )

        while True:
            item = await loop.run_in_executor(None, stream_queue.get)
            if item is STREAM_GRAPH_DONE:
                break
            if item is not None and not isinstance(item, dict):
                full_response += item
                yield item

        await future  # ensure completion

        # Save the LLM response as a new assistant message (include SQL + table + analysis)
        if full_response.strip() and conversation_id:
            # Build the same JSON-marker preamble the frontend uses for PaginatedTable
            cols = (results or {}).get("columns", [])
            rows_data = (results or {}).get("data", [])
            table_json = json.dumps({"_sandboxTable": True, "columns": cols, "data": rows_data}, default=_safe_json_default)
            preamble = (
                f"## \U0001f4dd SQL Sandbox \u2014 Edited Query\n\n"
                f"```sql\n{sql}\n```\n\n"
                f"### Results ({len(rows_data)} rows)\n\n"
                f"```json\n{table_json}\n```\n\n"
                f"### Analysis\n\n"
            )
            full_content = preamble + full_response

            from app.database import AsyncSessionLocal
            async with AsyncSessionLocal() as db:
                try:
                    meta = json.dumps({
                        "prompt_messages": [{"role": "system", "content": "(SQL Sandbox reanalysis)"}],
                        "tool_calls": [],
                        "model_id": model_id,
                        "sql_sandbox": True,
                        "edited_sql": sql,
                    }, default=_safe_json_default)
                    assistant_msg = ChatMessage(
                        role="assistant",
                        content=full_content[:15000],
                        created_at=datetime.utcnow(),
                        conversation_id=conversation_id,
                        execution_metadata=meta,
                    )
                    db.add(assistant_msg)
                    conv_result = await db.execute(
                        select(Conversation).where(Conversation.id == conversation_id)
                    )
                    conv = conv_result.scalar_one_or_none()
                    if conv:
                        conv.updated_at = datetime.utcnow()
                    await db.commit()
                except Exception:
                    pass

    return StreamingResponse(
        generate_reanalyze_responses(),
        media_type="text/plain",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


@router.get("/debug/tools")
async def debug_tools(
    refresh: bool = False,
    test_tool: str | None = None,
    test_args: str | None = None,
):
    """
    Debug MCP tools and sessions. Use ?refresh=1 to refresh tools first.
    Use ?test_tool=MockServer_get_weather&test_args={"city":"Mumbai","date":"today"}
    to invoke a tool and return the raw result.
    """
    from app.mcp_manager import ACTIVE_TOOLS, mcp_manager
    from app.agent import get_all_tools, ensure_graph_uses_current_tools

    if refresh:
        await mcp_manager.refresh_tools()
        await ensure_graph_uses_current_tools()

    all_tools = get_all_tools()
    tools_info = [
        {"name": str(t.name), "description": str(getattr(t, "description", None) or "")[:200]}
        for t in all_tools
    ]
    sessions = [str(s) for s in mcp_manager._sessions.keys()]

    out: Dict[str, Any] = {
        "tools_count": len(all_tools),
        "mcp_tools_count": len(ACTIVE_TOOLS),
        "tools": tools_info,
        "sessions": sessions,
    }

    if test_tool:
        try:
            args = json.loads(test_args) if isinstance(test_args, str) and test_args else {}
        except Exception:
            args = {}
        if not args and "get_weather" in test_tool.lower():
            args = {"city": "Mumbai", "date": "today"}
        tool_by_name = {t.name: t for t in all_tools}
        t = tool_by_name.get(test_tool)
        if not t:
            out["test_error"] = f"Tool not found: {test_tool!r}. Available: {[x['name'] for x in tools_info]}"
        else:
            try:
                # Ensure we await the coroutine properly
                if hasattr(t, 'ainvoke'):
                    res = await t.ainvoke(args)
                elif hasattr(t, 'invoke'):
                    res = t.invoke(args)
                else:
                    res = "Tool has no invoke/ainvoke method"
                
                # Ensure result is JSON-serializable
                if isinstance(res, (str, int, float, bool, type(None))):
                    res_str = res
                elif isinstance(res, dict):
                    res_str = json.dumps(res)
                elif isinstance(res, (list, tuple)):
                    res_str = json.dumps(list(res))
                else:
                    res_str = str(res)
                
                out["test_result"] = {
                    "output": res_str,
                    "tool": str(test_tool),
                    "args": args,
                }
            except Exception as e:
                import traceback
                out["test_error"] = str(e)
                out["test_traceback"] = traceback.format_exc()

    return out


@router.get("/messages")
async def get_messages(
    conversation_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
    db: AsyncSession = Depends(get_db)
):
    """Get chat messages from database, optionally filtered by conversation_id."""
    query = select(ChatMessage)
    
    if conversation_id:
        query = query.where(ChatMessage.conversation_id == conversation_id)
    
    result = await db.execute(
        query
        .order_by(ChatMessage.created_at)
        .limit(limit)
        .offset(offset)
    )
    messages = result.scalars().all()
    
    return [
        {
            "id": msg.id,
            "role": msg.role,
            "content": msg.content,
            "created_at": msg.created_at.isoformat() if msg.created_at else None,
            "conversation_id": msg.conversation_id,
        }
        for msg in messages
    ]
