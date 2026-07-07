from typing import List, Dict, Any, Optional, Tuple, Literal, Iterator
from queue import Queue
import asyncio
from fastapi import APIRouter, Depends, HTTPException, Response, BackgroundTasks
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import select, delete, desc, func, text
from sqlalchemy.ext.asyncio import AsyncSession
from langchain_core.messages import HumanMessage, AIMessage, BaseMessage, ToolMessage

import json
import base64
import logging
import re
import uuid
from urllib.parse import quote
import tempfile
import zipfile

from app.config import settings
from app.database import get_db, MCPServer, ChatMessage, Conversation, ChatMessageAttachment, ModelConfig, WorkerAgent, WorkerAgentToolMapping, Dashboard, DashboardVisualization, WorkflowDefinition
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
    PENDING_INTERRUPT,
    STREAM_EVENT_PREFIX,
    ensure_graph_uses_current_tools,
    get_graph_mermaid,
    _collect_function_call_items,
    MAX_TOOL_INVOCATIONS,
    build_system_prompt,
    DEFAULT_SYSTEM_PROMPT_TEMPLATE,
    DEFAULT_SUPERVISOR_PROMPT,
)
from app.services.title_generator import generate_and_save_conversation_title, generate_visualization_title
from app.services.dashboard_explainer import generate_visualization_explanation
from app.services.nl2sql_suggestions import generate_nl2sql_suggestions
from app.app_settings import get_app_settings, set_app_settings
from app.workflows.schemas import WorkflowDefinitionConfig
from app.workflows.validator import validate_workflow_config
from app.a2a_fusion import (
    build_a2a_headers,
    resolve_a2a_auth_token,
    search_fusion_agents,
)
from datetime import datetime, timedelta

ASSISTANT_CONTENT_MAX_CHARS = 100000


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


PENDING_ASSISTANT_PLACEHOLDER = "Generating response..."


def _interrupt_type(payload: Any) -> str:
    if not isinstance(payload, dict):
        return "approval"
    raw = str(payload.get("interrupt_type") or "").strip().lower()
    return raw or ("clarification" if payload.get("clarification_type") else "approval")


def _pending_interrupt_event_type(payload: Any) -> str:
    interrupt_type = _interrupt_type(payload)
    if interrupt_type == "clarification":
        return "pending_clarification"
    if interrupt_type == "agent_selection":
        return "pending_agent_selection"
    return "pending_approval"


def _build_pending_interrupt_line(payload: Dict[str, Any], *, thread_id: str, conversation_id: int) -> str:
    return "\n" + json.dumps({
        "type": _pending_interrupt_event_type(payload),
        "thread_id": thread_id,
        "conversation_id": conversation_id,
        "payload": payload,
    }, default=_safe_json_default) + "\n"


def _agent_selection_request_text(payload: Dict[str, Any]) -> str:
    agents = payload.get("agents") if isinstance(payload.get("agents"), list) else []
    count = len(agents)
    worker_name = str(payload.get("worker_name") or "Fusion").strip()
    if count > 1:
        return f"I found {count} {worker_name} agents that can handle this. Choose one to continue."
    return f"I found a {worker_name} agent that can handle this. Choose it to continue."


def _clarification_request_metadata(payload: Dict[str, Any], *, thread_id: str, model_id: str) -> Dict[str, Any]:
    clarification = {
        "thread_id": thread_id,
        "clarification_id": str(payload.get("clarification_id") or "").strip(),
        "clarification_type": str(payload.get("clarification_type") or "").strip(),
        "question": str(payload.get("question") or "").strip(),
        "options": payload.get("options") if isinstance(payload.get("options"), list) else [],
        "allow_free_text": bool(payload.get("allow_free_text")),
        "status": "pending",
    }
    if payload.get("metric_id"):
        clarification["metric_id"] = str(payload.get("metric_id") or "").strip()
    if payload.get("metric_label"):
        clarification["metric_label"] = str(payload.get("metric_label") or "").strip()
    if payload.get("resolved_subject_area"):
        clarification["resolved_subject_area"] = str(payload.get("resolved_subject_area") or "").strip()
    return {
        "model_id": model_id,
        "message_kind": "clarification_request",
        "thread_id": thread_id,
        "clarification": clarification,
    }


def _clarification_response_text(response: Dict[str, Any]) -> str:
    free_text = str(response.get("free_text") or "").strip()
    if free_text:
        return free_text
    label = str(response.get("label") or "").strip()
    if label:
        return label
    return str(response.get("value") or "").strip()


def _clarification_response_metadata(
    payload: Dict[str, Any],
    response: Dict[str, Any],
    *,
    thread_id: str,
) -> Dict[str, Any]:
    clarification_type = str(payload.get("clarification_type") or "").strip()
    selected_text = _clarification_response_text(response)
    clarification: Dict[str, Any] = {
        "thread_id": thread_id,
        "clarification_id": str(payload.get("clarification_id") or "").strip(),
        "clarification_type": clarification_type,
        "selected_value": str(response.get("value") or "").strip(),
        "selected_label": selected_text,
        "status": "resolved",
    }
    free_text = str(response.get("free_text") or "")
    if free_text.strip():
        clarification["free_text"] = free_text
    if clarification_type == "subject_area_ambiguous":
        clarification["resolved_subject_area"] = str(response.get("value") or selected_text).strip()
    if clarification_type == "missing_timeframe":
        clarification["resolved_timeframe"] = str(response.get("value") or selected_text).strip()
    return {
        "message_kind": "clarification_response",
        "thread_id": thread_id,
        "clarification": clarification,
    }


def _resolve_assistant_response_text(full_response: str, last_state: Optional[Dict[str, Any]]) -> str:
    text = (full_response or "").strip()
    if not text and last_state and last_state.get("messages"):
        msgs = last_state["messages"]
        if msgs:
            last = msgs[-1]
            if isinstance(last, AIMessage):
                content = getattr(last, "content", None) or ""
                if isinstance(content, str) and content.strip():
                    text = content.strip()
    if not text:
        messages = last_state.get("messages") or [] if isinstance(last_state, dict) else []
        tool_invocation_count = sum(1 for m in messages if isinstance(m, ToolMessage))
        if tool_invocation_count >= MAX_TOOL_INVOCATIONS:
            return (
                f"Maximum number of tool invocations ({MAX_TOOL_INVOCATIONS}) reached for this question. "
                "Execution has been stopped. Use the execution details icon below to view the full trace of prompts, responses, and tool calls."
            )
        return "I couldn't generate a response for that request. Please try again or rephrase your question."
    return text


def _resolve_resumed_assistant_response_text(full_response: str, last_state: Optional[Dict[str, Any]]) -> str:
    text = (full_response or "").strip()
    if text:
        return text
    if last_state and last_state.get("messages"):
        msgs = last_state["messages"]
        for msg in reversed(msgs):
            if isinstance(msg, AIMessage):
                content = getattr(msg, "content", None) or ""
                if isinstance(content, str) and content.strip():
                    return content.strip()
    return ""


def _nl2sql_result_cap_notice(artifacts: Optional[Dict[str, Any]]) -> str:
    if not isinstance(artifacts, dict) or artifacts.get("result_truncated") is not True:
        return ""
    raw_message = str(artifacts.get("message") or "").strip()
    if raw_message:
        message = raw_message
    else:
        row_limit = artifacts.get("row_limit")
        try:
            row_limit = int(row_limit) if row_limit is not None else 100
        except Exception:
            row_limit = 100
        message = f"More records exist. Results were capped to the first {row_limit} rows."
    return f"> **Result limit:** {message}"


def _ensure_nl2sql_result_cap_notice(text: str, artifacts: Optional[Dict[str, Any]]) -> str:
    notice = _nl2sql_result_cap_notice(artifacts)
    if not notice:
        return text
    normalized = (text or "").lower()
    if "more records exist" in normalized and ("capped" in normalized or "first 100 rows" in normalized):
        return text
    return f"{(text or '').rstrip()}\n\n{notice}".strip()


def _nl2sql_result_table_block(artifacts: Optional[Dict[str, Any]]) -> str:
    if not isinstance(artifacts, dict):
        return ""
    rows = artifacts.get("result_rows")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return ""
    columns = list(rows[0].keys())
    table_json = json.dumps(
        {"_sandboxTable": True, "columns": columns, "data": rows},
        default=_safe_json_default,
    )
    return (
        f"### Complete Results ({len(rows)} rows)\n\n"
        "```json\n"
        f"{table_json}\n"
        "```"
    )


def _ensure_complete_nl2sql_result_table(text: str, artifacts: Optional[Dict[str, Any]]) -> str:
    table_block = _nl2sql_result_table_block(artifacts)
    if not table_block:
        return text
    if '"_sandboxTable": true' in (text or ""):
        return text

    raw = (text or "").strip()
    table_pattern = re.compile(
        r"(?m)(^\|.*\|\s*\n^\|[\s:|.-]+\|\s*\n(?:^\|.*\|\s*\n?)+)"
    )
    match = table_pattern.search(raw)
    if match:
        return f"{raw[:match.start()].rstrip()}\n\n{table_block}\n\n{raw[match.end():].lstrip()}".strip()

    viz_heading = re.search(r"(?im)^##\s+The Visualization\s*$", raw)
    if viz_heading:
        return f"{raw[:viz_heading.start()].rstrip()}\n\n{table_block}\n\n{raw[viz_heading.start():].lstrip()}".strip()
    return f"{raw.rstrip()}\n\n{table_block}".strip()


def _is_vega_lite_spec(value: Any) -> bool:
    return isinstance(value, dict) and "vega-lite" in str(value.get("$schema") or "").lower()


def _has_visualization_intent(text: str, user_question: str = "") -> bool:
    combined = f"{user_question or ''}\n{text or ''}".lower()
    return any(
        token in combined
        for token in (
            "visualization",
            "visualisation",
            "chart",
            "graph",
            "plot",
            "vega",
            "the visualization",
        )
    )


def _strip_vega_blocks_and_partial_visualization(text: str) -> str:
    raw = text or ""

    def _replace_fenced_block(match: re.Match[str]) -> str:
        block = match.group(0)
        body = match.group(2) or ""
        if "vega-lite" in body.lower() or '"$schema"' in body:
            return ""
        return block

    cleaned = re.sub(
        r"```([A-Za-z0-9_-]+)?\s*\n([\s\S]*?)```",
        _replace_fenced_block,
        raw,
    )

    lower = cleaned.lower()
    fence_idx = lower.rfind("```")
    if fence_idx >= 0:
        tail = cleaned[fence_idx:]
        if "vega-lite" in tail.lower() or '"$schema"' in tail:
            heading_match = None
            for match in re.finditer(r"(?im)^#{1,3}\s+the visualization\s*$", cleaned[:fence_idx]):
                heading_match = match
            cut_idx = heading_match.start() if heading_match else fence_idx
            cleaned = cleaned[:cut_idx]

    cleaned = re.sub(
        r"(?ims)^#{1,3}\s+the visualization\s*\n\s*$",
        "",
        cleaned,
    )
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _pick_preferred_numeric_field(numeric_fields: List[str]) -> Optional[str]:
    for field in numeric_fields:
        if str(field).upper() not in {"YEAR", "MONTH", "QUARTER", "PERIOD"}:
            return field
    return numeric_fields[0] if numeric_fields else None


def _artifact_rows(artifacts: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    rows = artifacts.get("result_rows")
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows
    return None


def _find_row_field(rows: List[Dict[str, Any]], preferred: Optional[Any], *fallback_tokens: str) -> Optional[str]:
    if not rows:
        return None
    keys = [str(key) for key in rows[0].keys()]
    by_upper = {key.upper(): key for key in keys}
    if preferred:
        matched = by_upper.get(str(preferred).upper())
        if matched:
            return matched
    for token in fallback_tokens:
        token_upper = token.upper()
        exact = by_upper.get(token_upper)
        if exact:
            return exact
        for key in keys:
            if token_upper in key.upper():
                return key
    return None


def _spec_references_field(value: Any, field: Optional[str]) -> bool:
    if not field:
        return False
    target = str(field).lower()
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() == "field" and str(child).lower() == target:
                return True
            if _spec_references_field(child, field):
                return True
    elif isinstance(value, list):
        return any(_spec_references_field(item, field) for item in value)
    return False


def _entity_month_metric_vega_spec_from_artifacts(
    artifacts: Dict[str, Any],
    *,
    title: str = "Entity by Month",
) -> Optional[Dict[str, Any]]:
    rows = _artifact_rows(artifacts)
    if not rows:
        return None

    fields_by_type = _collect_fields_by_type(rows)
    numeric_fields = fields_by_type.get("numeric", [])
    entity_field = _find_row_field(rows, artifacts.get("entity_field"), "ENTITY_NAME", "ENTITY")
    value_field = _find_row_field(rows, artifacts.get("value_field"))
    if not value_field or _infer_field_type(rows, value_field) != "quantitative":
        value_field = _pick_preferred_numeric_field(numeric_fields)
    if not entity_field or not value_field:
        return None

    year_field = _find_row_field(rows, None, "YEAR")
    month_field = _find_row_field(rows, None, "MONTH")
    value_title = str(value_field).replace("_", " ").title()

    if year_field and month_field:
        return {
            "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
            "title": title,
            "data": {"values": rows},
            "transform": [
                {
                    "calculate": f"datum['{year_field}'] + '-' + (datum['{month_field}'] < 10 ? '0' : '') + datum['{month_field}']",
                    "as": "YEAR_MONTH",
                }
            ],
            "mark": {"type": "rect", "tooltip": True},
            "width": "container",
            "height": {"step": 22},
            "encoding": {
                "x": {"field": "YEAR_MONTH", "type": "ordinal", "title": "Month", "sort": None},
                "y": {
                    "field": entity_field,
                    "type": "nominal",
                    "title": "Entity",
                    "sort": {"field": value_field, "op": "sum", "order": "descending"},
                },
                "color": {
                    "field": value_field,
                    "type": "quantitative",
                    "aggregate": "sum",
                    "title": value_title,
                    "scale": {"scheme": "blues"},
                },
                "tooltip": [
                    {"field": entity_field, "type": "nominal", "title": "Entity"},
                    {"field": year_field, "type": "ordinal", "title": "Year"},
                    {"field": month_field, "type": "ordinal", "title": "Month"},
                    {"field": value_field, "type": "quantitative", "aggregate": "sum", "title": value_title, "format": ",.2f"},
                ],
            },
        }

    return {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "title": title,
        "data": {"values": rows},
        "mark": {"type": "bar", "tooltip": True},
        "width": "container",
        "height": {"step": 22},
        "encoding": {
            "y": {
                "field": entity_field,
                "type": "nominal",
                "title": "Entity",
                "sort": {"field": value_field, "op": "sum", "order": "descending"},
            },
            "x": {"field": value_field, "type": "quantitative", "aggregate": "sum", "title": value_title},
            "tooltip": [
                {"field": entity_field, "type": "nominal", "title": "Entity"},
                {"field": value_field, "type": "quantitative", "aggregate": "sum", "title": value_title, "format": ",.2f"},
            ],
        },
    }


def _repair_entity_aware_vega_spec(
    artifacts: Dict[str, Any],
    spec: Optional[Dict[str, Any]],
    *,
    title: str = "Visualization",
) -> Optional[Dict[str, Any]]:
    rows = _artifact_rows(artifacts)
    if not rows:
        return spec
    entity_field = _find_row_field(rows, artifacts.get("entity_field"), "ENTITY_NAME", "ENTITY")
    value_field = _find_row_field(rows, artifacts.get("value_field"))
    if not value_field or _infer_field_type(rows, value_field) != "quantitative":
        value_field = _pick_preferred_numeric_field(_collect_fields_by_type(rows).get("numeric", []))
    year_field = _find_row_field(rows, None, "YEAR")
    month_field = _find_row_field(rows, None, "MONTH")
    if not entity_field or not value_field:
        return spec
    if year_field and month_field and _is_vega_lite_spec(spec) and _spec_references_field(spec, entity_field):
        return spec
    if year_field and month_field and _is_vega_lite_spec(spec) and not _spec_references_field(spec, entity_field):
        return _entity_month_metric_vega_spec_from_artifacts(artifacts, title=title) or spec
    if not _is_vega_lite_spec(spec):
        return _entity_month_metric_vega_spec_from_artifacts(artifacts, title=title)
    return spec


def _fallback_vega_spec_from_nl2sql_artifacts(
    artifacts: Dict[str, Any],
    *,
    title: str = "Visualization",
) -> Optional[Dict[str, Any]]:
    entity_spec = _entity_month_metric_vega_spec_from_artifacts(artifacts, title=title)
    if _is_vega_lite_spec(entity_spec):
        return entity_spec

    rows = _artifact_rows(artifacts)
    if not rows:
        return None

    fields_by_type = _collect_fields_by_type(rows)
    numeric_fields = fields_by_type.get("numeric", [])
    categorical_fields = fields_by_type.get("categorical", [])
    temporal_fields = fields_by_type.get("temporal", [])
    if not numeric_fields:
        return None

    y_field = _pick_preferred_numeric_field(numeric_fields)
    if not y_field:
        return None

    upper_fields = {str(field).upper(): field for field in rows[0].keys()}
    month_field = upper_fields.get("MONTH")
    year_field = upper_fields.get("YEAR")
    category_field = categorical_fields[0] if categorical_fields else None

    if temporal_fields:
        x_field = temporal_fields[0]
        chart_type = "line"
    elif month_field and category_field:
        x_field = str(month_field)
        chart_type = "line"
    elif categorical_fields:
        x_field = categorical_fields[0]
        chart_type = "bar"
        if len(categorical_fields) >= 2:
            category_field = categorical_fields[1]
            chart_type = "grouped_bar"
    elif len(numeric_fields) >= 2:
        x_field = numeric_fields[0]
        y_field = numeric_fields[1]
        chart_type = "scatter"
    else:
        return None

    spec = _build_vega_spec(
        rows,
        title,
        chart_type,
        x_field,
        y_field,
        category_field,
    )
    if month_field and year_field:
        spec.setdefault("transform", [])
        if isinstance(spec["transform"], list):
            spec["transform"].insert(
                0,
                {
                    "calculate": f"datum['{year_field}'] + '-' + (datum['{month_field}'] < 10 ? '0' : '') + datum['{month_field}']",
                    "as": "YEAR_MONTH",
                },
            )
        encoding = spec.get("encoding")
        if isinstance(encoding, dict):
            encoding["x"] = {"field": "YEAR_MONTH", "type": "ordinal", "sort": None}
    return spec if _is_vega_lite_spec(spec) else None


def _ensure_complete_visualization_block(
    text: str,
    artifacts: Optional[Dict[str, Any]],
    *,
    user_question: str = "",
) -> str:
    if not isinstance(artifacts, dict):
        return text

    spec = artifacts.get("vega_spec")
    if not _is_vega_lite_spec(spec):
        if not _has_visualization_intent(text, user_question):
            return text
        spec = _fallback_vega_spec_from_nl2sql_artifacts(artifacts)
    spec = _repair_entity_aware_vega_spec(artifacts, spec)
    if not _is_vega_lite_spec(spec):
        return text
    artifacts["vega_spec"] = spec

    cleaned = _strip_vega_blocks_and_partial_visualization(text)
    return f"{cleaned.rstrip()}\n\n## The Visualization\n\n_Visualization generated below._".strip()


def _build_assistant_execution_metadata(
    prompt_messages: List[Dict[str, Any]],
    model_id: str,
    last_state: Optional[Dict[str, Any]],
    capture: Optional[Dict[str, Any]],
    *,
    pending: bool = False,
    pending_approval: bool = False,
    pending_interrupt_type: Optional[str] = None,
) -> Dict[str, Any]:
    tool_calls = _tool_calls_from_state_messages(last_state.get("messages") or []) if isinstance(last_state, dict) else []
    if not tool_calls and isinstance(capture, dict):
        raw_response = capture.get("raw_response") or {}
        raw_tc = raw_response.get("tool_calls") if isinstance(raw_response, dict) else None
        if raw_tc and isinstance(raw_tc, list):
            tool_calls = _tool_calls_from_raw_response(
                raw_tc,
                last_state.get("messages") or [] if isinstance(last_state, dict) else [],
            )
    if not tool_calls and isinstance(capture, dict) and isinstance(capture.get("raw_response"), dict):
        tool_calls = _tool_calls_from_raw_response_dict(capture["raw_response"])

    meta: Dict[str, Any] = {
        "prompt_messages": prompt_messages,
        "tool_calls": tool_calls,
        "model_id": model_id,
    }
    if pending:
        meta["pending"] = True
    if pending_approval:
        meta["pending_approval"] = True
    if pending_interrupt_type:
        meta["pending_interrupt_type"] = pending_interrupt_type
    if isinstance(capture, dict):
        if "full_prompt" in capture:
            meta["full_prompt"] = capture["full_prompt"]
        if "raw_response" in capture:
            meta["raw_response"] = capture["raw_response"]
        if capture.get("mode"):
            meta["mode"] = capture["mode"]
        if capture.get("supervisor_prompt"):
            meta["supervisor_prompt"] = capture["supervisor_prompt"]
        if capture.get("worker_executions"):
            meta["worker_executions"] = capture["worker_executions"]
        if capture.get("workflow_steps"):
            meta["workflow_steps"] = capture["workflow_steps"]
        if capture.get("workflow_visualization"):
            meta["workflow_visualization"] = capture["workflow_visualization"]
        if isinstance(capture.get("nl2sql_artifacts"), dict):
            meta["nl2sql_artifacts"] = capture["nl2sql_artifacts"]
        if isinstance(capture.get("clarification_context_used"), list) and capture.get("clarification_context_used"):
            meta["clarification_context_used"] = capture["clarification_context_used"]
        if capture.get("resolved_subject_area"):
            meta["resolved_subject_area"] = capture["resolved_subject_area"]
        if capture.get("resolved_timeframe"):
            meta["resolved_timeframe"] = capture["resolved_timeframe"]
    try:
        graph_mermaid = ""
        if isinstance(capture, dict) and capture.get("mode") == "workflow":
            graph_mermaid = _workflow_steps_mermaid(capture.get("workflow_steps"))
        if not graph_mermaid:
            graph_mermaid = get_graph_mermaid()
        if graph_mermaid:
            meta["graph_mermaid"] = graph_mermaid
    except Exception:
        pass
    return meta


def _workflow_steps_mermaid(workflow_steps: Any) -> str:
    if not isinstance(workflow_steps, list):
        return ""
    tool_steps = [
        step for step in workflow_steps
        if isinstance(step, dict) and step.get("type") == "tool"
    ]
    final_steps = [
        step for step in workflow_steps
        if isinstance(step, dict) and step.get("id") == "final_answer"
    ]
    if not tool_steps and not final_steps:
        return ""

    lines = [
        "---",
        "config:",
        "  flowchart:",
        "    curve: linear",
        "---",
        "graph TD;",
        '  __start__(["__start__"])',
    ]
    prev = "__start__"
    for index, step in enumerate(tool_steps, start=1):
        node_id = f"step_{index}"
        label = str(step.get("id") or f"Step {index}").replace('"', "'")
        tool_name = str(step.get("tool_name") or "").replace('"', "'")
        status = str(step.get("status") or "").replace('"', "'")
        display = f"{index}. {label}"
        if tool_name:
            display += f"<br/>{tool_name}"
        if status:
            display += f"<br/>{status}"
        lines.append(f'  {node_id}["{display}"]')
        lines.append(f"  {prev} --> {node_id};")
        prev = node_id
    if final_steps:
        status = str(final_steps[-1].get("status") or "").replace('"', "'")
        display = "Final answer" + (f"<br/>{status}" if status else "")
        lines.append(f'  final_answer["{display}"]')
        lines.append(f"  {prev} --> final_answer;")
        prev = "final_answer"
    lines.append('  __end__(["__end__"])')
    lines.append(f"  {prev} --> __end__;")
    return "\n".join(lines)


def _collect_nl2sql_tool_context(
    last_state: Optional[Dict[str, Any]],
    capture: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    if isinstance(capture, dict):
        worker_execs = capture.get("worker_executions")
        if isinstance(worker_execs, list) and worker_execs:
            flattened: List[Dict[str, Any]] = []
            for execution in worker_execs:
                if not isinstance(execution, dict):
                    continue
                tool_calls = execution.get("tool_calls")
                if not isinstance(tool_calls, list):
                    continue
                for call in tool_calls:
                    if not isinstance(call, dict):
                        continue
                    name = str(call.get("name") or "")
                    if not name:
                        continue
                    flattened.append(call)
            if flattened:
                return flattened

    tool_calls = _tool_calls_from_state_messages(last_state.get("messages") or []) if isinstance(last_state, dict) else []
    if tool_calls:
        return tool_calls
    if isinstance(capture, dict):
        raw_response = capture.get("raw_response")
        if isinstance(raw_response, dict):
            return _tool_calls_from_raw_response_dict(raw_response)
    return []


def _extract_latest_primary_user_question(db_messages: List[Any]) -> str:
    for msg in reversed(db_messages or []):
        if getattr(msg, "role", None) != "user":
            continue
        meta = {}
        raw_meta = getattr(msg, "execution_metadata", None)
        if raw_meta:
            try:
                meta = json.loads(raw_meta)
            except Exception:
                meta = {}
        if isinstance(meta, dict) and str(meta.get("message_kind") or "").strip() == "clarification_response":
            continue
        if isinstance(meta, dict) and str(meta.get("message_kind") or "").strip() == "agent_selection_response":
            continue
        content = str(getattr(msg, "content", "") or "").strip()
        if content:
            return content
    return ""


async def _save_or_update_assistant_message(
    conversation_id: int,
    *,
    assistant_message_id: Optional[int],
    content: str,
    execution_metadata: Dict[str, Any],
    created_at: Optional[datetime] = None,
) -> Optional[int]:
    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        assistant_msg = None
        if assistant_message_id is not None:
            msg_result = await db.execute(select(ChatMessage).where(ChatMessage.id == assistant_message_id))
            assistant_msg = msg_result.scalar_one_or_none()

        if assistant_msg is None:
            assistant_msg = ChatMessage(
                role="assistant",
                content=content[:ASSISTANT_CONTENT_MAX_CHARS],
                created_at=created_at or datetime.utcnow(),
                conversation_id=conversation_id,
                execution_metadata=json.dumps(execution_metadata, default=_safe_json_default),
            )
            db.add(assistant_msg)
            await db.flush()
        else:
            assistant_msg.content = content[:ASSISTANT_CONTENT_MAX_CHARS]
            assistant_msg.execution_metadata = json.dumps(execution_metadata, default=_safe_json_default)

        conv_result = await db.execute(select(Conversation).where(Conversation.id == conversation_id))
        conversation = conv_result.scalar_one_or_none()
        if conversation:
            conversation.updated_at = datetime.utcnow()
        await db.commit()
        return int(assistant_msg.id) if getattr(assistant_msg, "id", None) is not None else assistant_message_id


def _apply_normalized_message_metadata(item: Dict[str, Any], meta: Dict[str, Any]) -> None:
    if not isinstance(meta, dict):
        return
    message_kind = str(meta.get("message_kind") or "").strip()
    if message_kind:
        item["message_kind"] = message_kind
    clarification = meta.get("clarification")
    if isinstance(clarification, dict):
        item["clarification"] = clarification
    clarification_context_used = meta.get("clarification_context_used")
    if isinstance(clarification_context_used, list) and clarification_context_used:
        item["clarification_context_used"] = clarification_context_used


router = APIRouter(prefix="/api", tags=["api"])


# --- App settings (GET/PUT) ---
class AppSettingsUpdate(BaseModel):
    system_prompt: Optional[str] = None
    execution_details_enabled: Optional[bool] = None
    sql_sandbox_enabled: Optional[bool] = None
    dashboards_enabled: Optional[bool] = None
    clipboard_image_paste_enabled: Optional[bool] = None
    file_upload_enabled: Optional[bool] = None
    web_search_enabled: Optional[bool] = None


def _setting_enabled(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if not text:
        return default
    return text in {"1", "true", "yes", "on"}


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
    data["execution_details_enabled"] = _setting_enabled(data.get("execution_details_enabled"), True)
    data["sql_sandbox_enabled"] = _setting_enabled(data.get("sql_sandbox_enabled"), True)
    data["dashboards_enabled"] = _setting_enabled(data.get("dashboards_enabled"), True)
    data["clipboard_image_paste_enabled"] = _setting_enabled(data.get("clipboard_image_paste_enabled"), True)
    data["file_upload_enabled"] = _setting_enabled(data.get("file_upload_enabled"), True)
    data["web_search_enabled"] = _setting_enabled(data.get("web_search_enabled"), True)
    return data


@router.put("/settings")
async def put_settings(body: AppSettingsUpdate):
    """Update app settings. Currently only system_prompt is writable."""
    data = body.model_dump(exclude_unset=True)
    if "system_prompt" in data:
        data["system_prompt"] = (data["system_prompt"] or "").strip()
    for key in ("execution_details_enabled", "sql_sandbox_enabled", "dashboards_enabled", "clipboard_image_paste_enabled", "file_upload_enabled", "web_search_enabled"):
        if key in data:
            data[key] = "true" if bool(data[key]) else "false"
    await set_app_settings(data)
    return await get_settings()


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
    a2a_catalog_url: str | None = None
    a2a_search_query: str | None = None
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
    a2a_catalog_url: str | None = None
    a2a_search_query: str | None = None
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
    a2a_catalog_url: str | None
    a2a_search_query: str | None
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


class FusionAgentSearchRequest(BaseModel):
    catalog_url: str
    query: str = ""
    a2a_auth_type: str | None = None
    a2a_auth_token: str | None = None
    a2a_token_url: str | None = None
    a2a_user: str | None = None
    a2a_password: str | None = None
    a2a_scope: str | None = None


class DashboardCreate(BaseModel):
    name: str
    user_name: Optional[str] = "John Doe"


class DashboardUpdate(BaseModel):
    name: str


class DashboardResponse(BaseModel):
    id: int
    name: str
    user_name: str
    created_at: str
    updated_at: str


class DashboardVizCreate(BaseModel):
    title: str
    sql_query: str
    viz_type: Literal[
        "bar",
        "grouped_bar",
        "stacked_bar",
        "normalized_stacked_bar",
        "line",
        "area",
        "point",
        "scatter_bubble",
        "histogram",
        "heatmap",
        "kpi",
        "pie",
        "table",
    ] = "bar"
    x_field: Optional[str] = None
    y_field: Optional[str] = None
    z_field: Optional[str] = None
    size: Literal["small", "medium", "large"] = "medium"
    vega_spec: Optional[Dict[str, Any]] = None


class DashboardVizUpdate(BaseModel):
    title: Optional[str] = None
    sql_query: Optional[str] = None
    viz_type: Optional[Literal[
        "bar",
        "grouped_bar",
        "stacked_bar",
        "normalized_stacked_bar",
        "line",
        "area",
        "point",
        "scatter_bubble",
        "histogram",
        "heatmap",
        "kpi",
        "pie",
        "table",
    ]] = None
    x_field: Optional[str] = None
    y_field: Optional[str] = None
    z_field: Optional[str] = None
    size: Optional[Literal["small", "medium", "large"]] = None
    order_index: Optional[int] = None
    vega_spec: Optional[Dict[str, Any]] = None


class DashboardReorderItem(BaseModel):
    id: int
    order_index: int


class DashboardReorderRequest(BaseModel):
    items: List[DashboardReorderItem]


class DashboardSuggestRequest(BaseModel):
    sql_query: str
    user_question: Optional[str] = None


class DashboardSettingUpdate(BaseModel):
    sql_tool_name: str


class DashboardExplainRequest(BaseModel):
    title: str
    sql_query: str
    viz_type: Optional[str] = None
    x_field: Optional[str] = None
    y_field: Optional[str] = None
    z_field: Optional[str] = None
    rows: List[Dict[str, Any]]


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
        "a2a_catalog_url": getattr(worker, "a2a_catalog_url", None),
        "a2a_search_query": getattr(worker, "a2a_search_query", None),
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


def _dashboard_to_response(d: Dashboard) -> Dict[str, Any]:
    return {
        "id": d.id,
        "name": d.name,
        "user_name": d.user_name,
        "created_at": d.created_at.isoformat() if d.created_at else "",
        "updated_at": d.updated_at.isoformat() if d.updated_at else "",
    }


async def _next_table_id(db: AsyncSession, model, id_attr) -> int:
    result = await db.execute(select(func.max(id_attr)))
    return int(result.scalar() or 0) + 1


def _normalize_rows_from_sql_result(result: Any) -> List[Dict[str, Any]]:
    """Best-effort normalization of NL2SQL execute_read_only_sql output into list-of-dicts."""
    if isinstance(result, list):
        if result and isinstance(result[0], dict):
            return result
        return []
    if not isinstance(result, dict):
        return []

    # Common shapes seen across MCP adapters
    rows = result.get("rows")
    cols = result.get("columns")
    if isinstance(rows, list):
        if rows and isinstance(rows[0], dict):
            return rows
        if rows and isinstance(rows[0], list) and isinstance(cols, list):
            out: List[Dict[str, Any]] = []
            for r in rows:
                if isinstance(r, list):
                    out.append({str(cols[i]): r[i] if i < len(r) else None for i in range(len(cols))})
            return out
        return []

    data = result.get("data")
    if isinstance(data, list):
        if data and isinstance(data[0], dict):
            return data
        if data and isinstance(data[0], list) and isinstance(cols, list):
            out2: List[Dict[str, Any]] = []
            for r in data:
                if isinstance(r, list):
                    out2.append({str(cols[i]): r[i] if i < len(r) else None for i in range(len(cols))})
            return out2
    if isinstance(result.get("result"), list) and result["result"] and isinstance(result["result"][0], dict):
        return result["result"]
    return []


def _looks_numeric(value: Any) -> bool:
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        try:
            float(value.replace(",", ""))
            return True
        except Exception:
            return False
    return False


def _looks_datetime(value: Any) -> bool:
    if isinstance(value, datetime):
        return True
    if not isinstance(value, str):
        return False
    s = value.strip()
    if not s:
        return False
    patterns = ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d", "%d-%b-%y", "%d-%b-%Y")
    for p in patterns:
        try:
            datetime.strptime(s, p)
            return True
        except Exception:
            continue
    return False


def _infer_field_type(rows: List[Dict[str, Any]], field: Optional[str]) -> str:
    if not field or not rows:
        return "nominal"
    values = [r.get(field) for r in rows[:60] if r.get(field) is not None]
    if not values:
        return "nominal"
    numeric_count = sum(1 for v in values if _looks_numeric(v))
    datetime_count = sum(1 for v in values if _looks_datetime(v))
    if datetime_count >= max(1, len(values) // 2):
        return "temporal"
    if numeric_count >= max(1, len(values) // 2):
        return "quantitative"
    return "nominal"


def _should_use_series_color(rows: List[Dict[str, Any]], z_field: Optional[str], x_field: Optional[str]) -> bool:
    if not z_field or not rows:
        return False
    z_values = [r.get(z_field) for r in rows if r.get(z_field) is not None]
    if not z_values:
        return False
    unique_z = len(set(z_values))
    # Single series does not need color split.
    if unique_z <= 1:
        return False
    # Too many series creates noise.
    if unique_z > 12:
        return False
    # If almost every row has a unique series key, line won't visibly connect.
    if unique_z >= max(2, int(len(z_values) * 0.7)):
        return False
    # If x is present, ensure at least one series has >1 point to draw a line.
    if x_field:
        counts: Dict[Any, int] = {}
        for r in rows:
            z = r.get(z_field)
            x = r.get(x_field)
            if z is None or x is None:
                continue
            counts[z] = counts.get(z, 0) + 1
        if counts and max(counts.values()) < 2:
            return False
    return True


def _pick_fields_for_viz(rows: List[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    if not rows:
        return {"x": None, "y": None, "z": None}
    sample = rows[0]
    keys = [str(k) for k in sample.keys()]
    numeric = []
    categorical = []
    for k in keys:
        values = [r.get(k) for r in rows[:30]]
        num_count = sum(1 for v in values if _looks_numeric(v))
        if num_count >= max(1, len(values) // 2):
            numeric.append(k)
        else:
            categorical.append(k)
    temporal = [k for k in keys if _infer_field_type(rows, k) == "temporal"]
    x = categorical[0] if categorical else (temporal[0] if temporal else (keys[0] if keys else None))
    y = numeric[0] if numeric else (keys[1] if len(keys) > 1 else None)
    z = categorical[1] if len(categorical) > 1 else None
    n2 = numeric[1] if len(numeric) > 1 else None
    return {"x": x, "y": y, "z": z, "n2": n2}


def _collect_fields_by_type(rows: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    if not rows:
        return {"numeric": [], "categorical": [], "temporal": []}
    keys = [str(k) for k in rows[0].keys()]
    numeric: List[str] = []
    categorical: List[str] = []
    temporal: List[str] = []
    for k in keys:
        t = _infer_field_type(rows, k)
        if t == "quantitative":
            numeric.append(k)
        elif t == "temporal":
            temporal.append(k)
        else:
            categorical.append(k)
    return {"numeric": numeric, "categorical": categorical, "temporal": temporal}


def _build_vega_spec(
    rows: List[Dict[str, Any]],
    title: str,
    viz_type: str,
    x_field: Optional[str],
    y_field: Optional[str],
    z_field: Optional[str] = None,
) -> Dict[str, Any]:
    fields_by_type = _collect_fields_by_type(rows)
    numeric_fields = fields_by_type.get("numeric", [])
    categorical_fields = fields_by_type.get("categorical", [])
    base: Dict[str, Any] = {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "title": title,
        "data": {"values": rows},
        "width": "container",
        "height": 320,
    }
    nominal_color = {
        "field": x_field or y_field or "",
        "type": "nominal",
        "legend": None,
        "scale": {"scheme": "tableau10"},
    }
    if viz_type == "table":
        return {
            **base,
            "mark": "text",
            "encoding": {
                "text": {"field": y_field or x_field or ""},
                "y": {"field": x_field or y_field or "", "type": "nominal"},
            },
        }
    if viz_type == "pie":
        return {
            **base,
            "mark": {"type": "arc", "innerRadius": 40},
            "encoding": {
                "theta": {"field": y_field or x_field or "", "type": "quantitative"},
                "color": {"field": x_field or y_field or "", "type": "nominal"},
                **({"tooltip": [{"field": x_field}, {"field": y_field}]} if x_field and y_field else {}),
            },
        }
    if viz_type == "kpi":
        metric_field = y_field if (y_field and _infer_field_type(rows, y_field) == "quantitative") else (numeric_fields[0] if numeric_fields else y_field or x_field or "")
        return {
            **base,
            "mark": {"type": "text", "fontSize": 48, "fontWeight": "bold", "align": "center", "baseline": "middle"},
            "transform": [{"aggregate": [{"op": "sum", "field": metric_field, "as": "value"}]}],
            "encoding": {
                "text": {"field": "value", "type": "quantitative", "format": ",.2f"},
            },
            "width": "container",
            "height": 180,
        }
    if viz_type == "histogram":
        metric_field = x_field if (x_field and _infer_field_type(rows, x_field) == "quantitative") else (y_field if (y_field and _infer_field_type(rows, y_field) == "quantitative") else (numeric_fields[0] if numeric_fields else ""))
        if not metric_field:
            viz_type = "bar"
        else:
            return {
                **base,
                "mark": "bar",
                "encoding": {
                    "x": {"field": metric_field, "type": "quantitative", "bin": True},
                    "y": {"aggregate": "count", "type": "quantitative"},
                    "tooltip": [{"field": metric_field, "type": "quantitative"}],
                },
            }
    if viz_type == "heatmap":
        # Uses x + z as two dimensions and y as metric intensity.
        x_dim = x_field or (categorical_fields[0] if categorical_fields else "")
        y_dim = z_field or (categorical_fields[1] if len(categorical_fields) > 1 else "")
        metric_field = y_field if (y_field and _infer_field_type(rows, y_field) == "quantitative") else (numeric_fields[0] if numeric_fields else "")
        if not (x_dim and y_dim and metric_field):
            viz_type = "bar"
        else:
            return {
                **base,
                "mark": "rect",
                "encoding": {
                    "x": {"field": x_dim, "type": "nominal"},
                    "y": {"field": y_dim, "type": "nominal"},
                    "color": {"field": metric_field, "type": "quantitative", "aggregate": "sum"},
                    "tooltip": [{"field": x_dim}, {"field": y_dim}, {"field": metric_field}],
                },
            }
    if viz_type == "scatter_bubble":
        x_num = x_field if (x_field and _infer_field_type(rows, x_field) == "quantitative") else (numeric_fields[0] if numeric_fields else None)
        y_num = y_field if (y_field and _infer_field_type(rows, y_field) == "quantitative" and y_field != x_num) else (numeric_fields[1] if len(numeric_fields) > 1 else None)
        if not x_num:
            x_num = y_field if y_field and _infer_field_type(rows, y_field) == "quantitative" else None
        if not y_num:
            y_num = numeric_fields[0] if numeric_fields and numeric_fields[0] != x_num else None
        if not (x_num and y_num):
            viz_type = "point"
        else:
            size_field = None
            if len(numeric_fields) > 2:
                for nf in numeric_fields:
                    if nf not in (x_num, y_num):
                        size_field = nf
                        break
            use_color_series = _should_use_series_color(rows, z_field, x_field)
            enc: Dict[str, Any] = {
                "x": {"field": x_num, "type": "quantitative"},
                "y": {"field": y_num, "type": "quantitative"},
                "tooltip": [{"field": f} for f in [x_num, y_num, z_field, size_field] if f],
            }
            if use_color_series:
                enc["color"] = {"field": z_field or "", "type": "nominal"}
            if size_field:
                enc["size"] = {"field": size_field, "type": "quantitative"}
            return {
                **base,
                "mark": {"type": "circle", "opacity": 0.75, "stroke": "#111827", "strokeWidth": 0.4},
                "encoding": enc,
            }
    if viz_type == "grouped_bar":
        # Grouped bars need a usable series split field; fallback to bar if unavailable.
        use_group = _should_use_series_color(rows, z_field, x_field)
        if not use_group:
            viz_type = "bar"
        else:
            return {
                **base,
                "mark": "bar",
                "encoding": {
                    "x": {"field": x_field or y_field or "", "type": _infer_field_type(rows, x_field or y_field)},
                    "xOffset": {"field": z_field or ""},
                    "y": {"field": y_field or x_field or "", "type": "quantitative"},
                    "color": {"field": z_field or "", "type": "nominal", "scale": {"scheme": "tableau10"}},
                    "tooltip": [{"field": f} for f in [x_field, y_field, z_field] if f],
                },
            }
    if viz_type == "stacked_bar":
        # Stacked bars also depend on a meaningful series field.
        use_stack = _should_use_series_color(rows, z_field, x_field)
        if not use_stack:
            viz_type = "bar"
        else:
            return {
                **base,
                "mark": "bar",
                "encoding": {
                    "x": {"field": x_field or y_field or "", "type": _infer_field_type(rows, x_field or y_field)},
                    "y": {"field": y_field or x_field or "", "type": "quantitative", "stack": "zero"},
                    "color": {"field": z_field or "", "type": "nominal", "scale": {"scheme": "tableau10"}},
                    "tooltip": [{"field": f} for f in [x_field, y_field, z_field] if f],
                },
            }
    if viz_type == "normalized_stacked_bar":
        use_stack = _should_use_series_color(rows, z_field, x_field)
        if not use_stack:
            viz_type = "bar"
        else:
            return {
                **base,
                "mark": "bar",
                "encoding": {
                    "x": {"field": x_field or y_field or "", "type": _infer_field_type(rows, x_field or y_field)},
                    "y": {"field": y_field or x_field or "", "type": "quantitative", "stack": "normalize"},
                    "color": {"field": z_field or "", "type": "nominal", "scale": {"scheme": "tableau10"}},
                    "tooltip": [{"field": f} for f in [x_field, y_field, z_field] if f],
                },
            }
    mark: Any = viz_type if viz_type in ("bar", "line", "area", "point") else "bar"
    x_type = _infer_field_type(rows, x_field or y_field)
    if viz_type == "line":
        # For line charts, categorical sequence renders better as ordinal.
        if x_type == "nominal":
            x_type = "ordinal"
        mark = {"type": "line", "point": True}
    use_color_series = _should_use_series_color(rows, z_field, x_field)
    encoding: Dict[str, Any] = {
        "x": {"field": x_field or y_field or "", "type": x_type},
        "y": {"field": y_field or x_field or "", "type": "quantitative"},
    }
    if use_color_series:
        encoding["color"] = {"field": z_field, "type": "nominal", "scale": {"scheme": "tableau10"}}
    elif mark == "bar":
        encoding["color"] = nominal_color
    tooltip_fields = [x_field, y_field]
    if use_color_series:
        tooltip_fields.append(z_field)
    encoding["tooltip"] = [{"field": f} for f in tooltip_fields if f]
    return {**base, "mark": mark, "encoding": encoding}


async def _get_dashboard_sql_tool_name() -> str:
    app_settings = await get_app_settings()
    return (app_settings.get("dashboard_sql_tool_name") or "").strip()


async def _resolve_dashboard_sql_tool():
    from app.mcp_manager import ACTIVE_TOOLS
    preferred = await _get_dashboard_sql_tool_name()
    tool = None
    if preferred:
        for t in ACTIVE_TOOLS:
            if t.name == preferred:
                tool = t
                break
    if tool is None:
        for t in ACTIVE_TOOLS:
            if t.name.lower().endswith("execute_read_only_sql"):
                tool = t
                break
    return tool


async def _execute_dashboard_sql(sql_query: str) -> Any:
    from app.sql_validator import validate_read_only_sql, normalize_read_only_sql
    normalized_sql = normalize_read_only_sql(sql_query)
    rejection = validate_read_only_sql(normalized_sql)
    if rejection is not None:
        raise HTTPException(status_code=400, detail=f"Read-only violation: {rejection}")
    tool = await _resolve_dashboard_sql_tool()
    if tool is None:
        raise HTTPException(status_code=503, detail="No SQL execution tool available for dashboards")
    try:
        result = await tool.ainvoke({"sql_query": normalized_sql})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Dashboard SQL execution failed: {str(e)}")
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except Exception:
            pass
    return result


@router.get("/workers")
async def get_workers(db: AsyncSession = Depends(get_db)):
    """Get all worker agents with their tool assignments."""
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(WorkerAgent).options(selectinload(WorkerAgent.tool_mappings)).order_by(WorkerAgent.id)
    )
    workers = result.scalars().all()
    return [_worker_to_response(w) for w in workers]


@router.post("/workers/fusion-agents/search")
async def preview_fusion_agents(body: FusionAgentSearchRequest):
    """Preview Fusion A2A catalog matches for settings/test configuration."""
    import httpx

    catalog_url = (body.catalog_url or "").strip()
    if not catalog_url:
        raise HTTPException(status_code=400, detail="Fusion discover/search URL is required")

    def _search() -> list[dict]:
        auth_type = (body.a2a_auth_type or "").strip() or None
        auth_token = (body.a2a_auth_token or "").strip() or None
        with httpx.Client(timeout=15.0) as client:
            if auth_type and auth_type.lower() == "bearer":
                auth_token = resolve_a2a_auth_token(
                    client,
                    auth_type=auth_type,
                    auth_token=auth_token,
                    token_url=(body.a2a_token_url or "").strip() or None,
                    user=(body.a2a_user or "").strip() or None,
                    password=(body.a2a_password or "").strip() or None,
                    scope=(body.a2a_scope or "").strip() or None,
                )
            headers = build_a2a_headers(auth_type, auth_token)
            return search_fusion_agents(
                client,
                catalog_url=catalog_url,
                query=(body.query or "").strip(),
                headers=headers,
            )

    try:
        return {"agents": await asyncio.to_thread(_search)}
    except httpx.HTTPStatusError as exc:
        detail = f"Fusion catalog returned HTTP {exc.response.status_code}"
        raise HTTPException(status_code=502, detail=detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to search Fusion agent catalog: {exc}") from exc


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
        a2a_catalog_url=(body.a2a_catalog_url or "").strip() or None,
        a2a_search_query=(body.a2a_search_query or "").strip() or None,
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
    fields_set = body.model_fields_set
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
    if "a2a_discovery_url" in fields_set:
        worker.a2a_discovery_url = (body.a2a_discovery_url or "").strip() or None
    if "a2a_catalog_url" in fields_set:
        worker.a2a_catalog_url = (body.a2a_catalog_url or "").strip() or None
    if "a2a_search_query" in fields_set:
        worker.a2a_search_query = (body.a2a_search_query or "").strip() or None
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


# --- Dashboards ---

@router.get("/dashboards")
async def get_dashboards(user_name: str = "John Doe", db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Dashboard).where(Dashboard.user_name == user_name).order_by(Dashboard.updated_at.desc(), Dashboard.id.desc())
    )
    dashboards = result.scalars().all()
    return [_dashboard_to_response(d) for d in dashboards]


@router.post("/dashboards")
async def create_dashboard(body: DashboardCreate, db: AsyncSession = Depends(get_db)):
    name = (body.name or "").strip()
    user_name = (body.user_name or "John Doe").strip() or "John Doe"
    if not name:
        raise HTTPException(status_code=400, detail="Dashboard name is required")
    existing = await db.execute(
        select(Dashboard).where(Dashboard.user_name == user_name, Dashboard.name == name)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"Dashboard '{name}' already exists")
    next_id = await _next_table_id(db, Dashboard, Dashboard.id)
    d = Dashboard(id=next_id, name=name, user_name=user_name, created_at=datetime.utcnow(), updated_at=datetime.utcnow())
    db.add(d)
    await db.commit()
    await db.refresh(d)
    return _dashboard_to_response(d)


@router.get("/dashboards/{dashboard_id}")
async def get_dashboard(dashboard_id: int, user_name: str = "John Doe", db: AsyncSession = Depends(get_db)):
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(Dashboard)
        .options(selectinload(Dashboard.visualizations))
        .where(Dashboard.id == dashboard_id, Dashboard.user_name == user_name)
    )
    d = result.scalar_one_or_none()
    if not d:
        raise HTTPException(status_code=404, detail="Dashboard not found")
    return {
        **_dashboard_to_response(d),
        "visualizations": [
            {
                "id": v.id,
                "title": v.title,
                "sql_query": v.sql_query,
                "viz_type": v.viz_type,
                "x_field": v.x_field,
                "y_field": v.y_field,
                "z_field": v.z_field,
                "size": v.size,
                "order_index": v.order_index,
                "vega_spec": json.loads(v.vega_spec) if v.vega_spec else {},
            }
            for v in sorted(d.visualizations, key=lambda x: (x.order_index, x.id))
        ],
    }


@router.put("/dashboards/{dashboard_id}")
async def update_dashboard(dashboard_id: int, body: DashboardUpdate, user_name: str = "John Doe", db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Dashboard).where(Dashboard.id == dashboard_id, Dashboard.user_name == user_name))
    d = result.scalar_one_or_none()
    if not d:
        raise HTTPException(status_code=404, detail="Dashboard not found")
    new_name = (body.name or "").strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="Dashboard name is required")
    dup = await db.execute(
        select(Dashboard).where(Dashboard.user_name == user_name, Dashboard.name == new_name, Dashboard.id != dashboard_id)
    )
    if dup.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"Dashboard '{new_name}' already exists")
    d.name = new_name
    d.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(d)
    return _dashboard_to_response(d)


@router.delete("/dashboards/{dashboard_id}")
async def delete_dashboard(dashboard_id: int, user_name: str = "John Doe", db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Dashboard).where(Dashboard.id == dashboard_id, Dashboard.user_name == user_name))
    d = result.scalar_one_or_none()
    if not d:
        raise HTTPException(status_code=404, detail="Dashboard not found")
    await db.delete(d)
    await db.commit()
    return {"status": "deleted", "id": dashboard_id}


@router.get("/dashboard-sql-tools")
async def get_dashboard_sql_tools():
    from app.mcp_manager import ACTIVE_TOOLS
    tools = [
        {"name": t.name, "description": str(getattr(t, "description", "") or "")[:200]}
        for t in ACTIVE_TOOLS
        if "sql" in t.name.lower() or t.name.lower().endswith("execute_read_only_sql")
    ]
    current = await _get_dashboard_sql_tool_name()
    return {"tools": tools, "selected": current}


@router.put("/dashboard-sql-tools")
async def set_dashboard_sql_tool(body: DashboardSettingUpdate):
    name = (body.sql_tool_name or "").strip()
    await set_app_settings({"dashboard_sql_tool_name": name})
    return {"selected": name}


@router.post("/dashboards/suggestions")
async def get_dashboard_suggestions(body: DashboardSuggestRequest, user_name: str = "John Doe", db: AsyncSession = Depends(get_db)):
    from app.sql_validator import normalize_read_only_sql
    sql_query = normalize_read_only_sql((body.sql_query or "").strip())
    if not sql_query:
        raise HTTPException(status_code=400, detail="sql_query is required")
    raw = await _execute_dashboard_sql(sql_query)
    rows = _normalize_rows_from_sql_result(raw)
    fields = _pick_fields_for_viz(rows)
    fields_by_type = _collect_fields_by_type(rows)
    numeric_fields = fields_by_type.get("numeric", [])
    categorical_fields = fields_by_type.get("categorical", [])
    can_split_series = _should_use_series_color(rows, fields.get("z"), fields.get("x"))
    base_viz_type = "grouped_bar" if (fields.get("y") and can_split_series) else ("bar" if fields.get("y") else "table")
    generated_title = await generate_visualization_title(
        body.user_question,
        sql_query,
        base_viz_type,
        fields.get("x"),
        fields.get("y"),
    )
    default_title = (generated_title or "Visualization").strip()[:120] or "Visualization"

    if fields.get("y"):
        candidates = ["bar", "line", "point"]
        if can_split_series:
            candidates = ["grouped_bar", "stacked_bar", "normalized_stacked_bar"] + candidates
        if len(categorical_fields) >= 2 and len(numeric_fields) >= 1:
            candidates.append("heatmap")
        if len(numeric_fields) >= 1:
            candidates.extend(["histogram", "kpi"])
        if len(numeric_fields) >= 2:
            candidates.append("scatter_bubble")
    else:
        candidates = ["table"]
        if len(numeric_fields) >= 1:
            candidates.extend(["histogram", "kpi"])
        if len(categorical_fields) >= 2 and len(numeric_fields) >= 1:
            candidates.append("heatmap")
        if len(numeric_fields) >= 2:
            candidates.append("scatter_bubble")

    # Keep order but de-duplicate
    deduped_candidates: List[str] = []
    seen: set[str] = set()
    for c in candidates:
        if c not in seen:
            seen.add(c)
            deduped_candidates.append(c)
    candidates = deduped_candidates
    suggestions = []
    for vt in candidates:
        sx = fields.get("x")
        sy = fields.get("y")
        sz = fields.get("z")
        if vt == "scatter_bubble":
            sx = numeric_fields[0] if len(numeric_fields) > 0 else sx
            sy = numeric_fields[1] if len(numeric_fields) > 1 else (numeric_fields[0] if len(numeric_fields) > 0 else sy)
            sz = categorical_fields[0] if categorical_fields else sz
        elif vt == "histogram":
            sx = numeric_fields[0] if numeric_fields else (sy or sx)
            sy = None
            sz = None
        elif vt == "kpi":
            sy = numeric_fields[0] if numeric_fields else sy
            sx = None
            sz = None
        elif vt == "heatmap":
            sx = categorical_fields[0] if len(categorical_fields) > 0 else sx
            sz = categorical_fields[1] if len(categorical_fields) > 1 else sz
            sy = numeric_fields[0] if numeric_fields else sy

        suggestions.append({
            "title": default_title,
            "viz_type": vt,
            "x_field": sx,
            "y_field": sy,
            "z_field": sz,
            "size": "medium",
            "vega_spec": _build_vega_spec(rows, default_title, vt, sx, sy, sz),
        })

    dashboards_result = await db.execute(
        select(Dashboard).where(Dashboard.user_name == user_name).order_by(Dashboard.updated_at.desc(), Dashboard.id.desc())
    )
    dashboards = dashboards_result.scalars().all()

    return {
        "rows_preview_count": len(rows),
        "columns": list(rows[0].keys()) if rows else [],
        "suggestions": suggestions,
        "dashboards": [_dashboard_to_response(d) for d in dashboards],
    }


@router.post("/dashboards/{dashboard_id}/visualizations")
async def create_dashboard_visualization(
    dashboard_id: int,
    body: DashboardVizCreate,
    user_name: str = "John Doe",
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Dashboard).where(Dashboard.id == dashboard_id, Dashboard.user_name == user_name))
    d = result.scalar_one_or_none()
    if not d:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    from app.sql_validator import normalize_read_only_sql
    sql_query = normalize_read_only_sql((body.sql_query or "").strip())
    if not sql_query:
        raise HTTPException(status_code=400, detail="sql_query is required")
    raw = await _execute_dashboard_sql(sql_query)
    rows = _normalize_rows_from_sql_result(raw)
    fields = _pick_fields_for_viz(rows)
    x_field = body.x_field or fields.get("x")
    y_field = body.y_field or fields.get("y")
    z_field = body.z_field or fields.get("z")
    viz_type = (body.viz_type or "bar").strip().lower()
    title_input = (body.title or "").strip()
    if title_input:
        title = title_input[:255]
    else:
        title = (await generate_visualization_title(
            None,
            sql_query,
            viz_type,
            x_field,
            y_field,
        ))[:255]
        if not title:
            title = "Visualization"
    size = (body.size or "medium").strip().lower()
    if size not in ("small", "medium", "large"):
        size = "medium"

    if body.vega_spec is not None:
        vega_spec = body.vega_spec
    else:
        vega_spec = _build_vega_spec(rows, title, viz_type, x_field, y_field, z_field)

    order_result = await db.execute(
        select(func.max(DashboardVisualization.order_index)).where(DashboardVisualization.dashboard_id == dashboard_id)
    )
    next_order = int(order_result.scalar() or 0) + 1
    next_id = await _next_table_id(db, DashboardVisualization, DashboardVisualization.id)
    v = DashboardVisualization(
        id=next_id,
        dashboard_id=dashboard_id,
        title=title,
        sql_query=sql_query,
        vega_spec=json.dumps(vega_spec, default=_safe_json_default),
        viz_type=viz_type,
        x_field=x_field,
        y_field=y_field,
        z_field=z_field,
        size=size,
        order_index=next_order,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    d.updated_at = datetime.utcnow()
    db.add(v)
    await db.commit()
    await db.refresh(v)
    return {
        "id": v.id,
        "dashboard_id": v.dashboard_id,
        "title": v.title,
        "sql_query": v.sql_query,
        "viz_type": v.viz_type,
        "x_field": v.x_field,
        "y_field": v.y_field,
        "z_field": v.z_field,
        "size": v.size,
        "order_index": v.order_index,
        "vega_spec": json.loads(v.vega_spec) if v.vega_spec else {},
    }


@router.put("/dashboards/{dashboard_id}/visualizations/{viz_id}")
async def update_dashboard_visualization(
    dashboard_id: int,
    viz_id: int,
    body: DashboardVizUpdate,
    user_name: str = "John Doe",
    db: AsyncSession = Depends(get_db),
):
    dashboard_result = await db.execute(select(Dashboard).where(Dashboard.id == dashboard_id, Dashboard.user_name == user_name))
    dashboard = dashboard_result.scalar_one_or_none()
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")
    result = await db.execute(
        select(DashboardVisualization).where(DashboardVisualization.id == viz_id, DashboardVisualization.dashboard_id == dashboard_id)
    )
    v = result.scalar_one_or_none()
    if not v:
        raise HTTPException(status_code=404, detail="Visualization not found")

    if body.title is not None:
        v.title = (body.title or "").strip()[:255] or v.title
    if body.sql_query is not None:
        from app.sql_validator import normalize_read_only_sql
        v.sql_query = normalize_read_only_sql((body.sql_query or "").strip()) or v.sql_query
    if body.viz_type is not None:
        v.viz_type = body.viz_type
    if body.x_field is not None:
        v.x_field = body.x_field
    if body.y_field is not None:
        v.y_field = body.y_field
    if body.z_field is not None:
        v.z_field = body.z_field
    if body.size is not None:
        v.size = body.size
    if body.order_index is not None:
        v.order_index = int(body.order_index)
    if body.vega_spec is not None:
        v.vega_spec = json.dumps(body.vega_spec, default=_safe_json_default)

    v.updated_at = datetime.utcnow()
    dashboard.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(v)
    return {"status": "updated", "id": v.id}


@router.put("/dashboards/{dashboard_id}/visualizations/reorder")
async def reorder_dashboard_visualizations(
    dashboard_id: int,
    body: DashboardReorderRequest,
    user_name: str = "John Doe",
    db: AsyncSession = Depends(get_db),
):
    dashboard_result = await db.execute(select(Dashboard).where(Dashboard.id == dashboard_id, Dashboard.user_name == user_name))
    dashboard = dashboard_result.scalar_one_or_none()
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")
    id_to_order = {int(i.id): int(i.order_index) for i in body.items}
    result = await db.execute(select(DashboardVisualization).where(DashboardVisualization.dashboard_id == dashboard_id))
    items = result.scalars().all()
    for v in items:
        if v.id in id_to_order:
            v.order_index = id_to_order[v.id]
            v.updated_at = datetime.utcnow()
    dashboard.updated_at = datetime.utcnow()
    await db.commit()
    return {"status": "ok"}


@router.delete("/dashboards/{dashboard_id}/visualizations/{viz_id}")
async def delete_dashboard_visualization(
    dashboard_id: int,
    viz_id: int,
    user_name: str = "John Doe",
    db: AsyncSession = Depends(get_db),
):
    dashboard_result = await db.execute(select(Dashboard).where(Dashboard.id == dashboard_id, Dashboard.user_name == user_name))
    dashboard = dashboard_result.scalar_one_or_none()
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")
    result = await db.execute(
        select(DashboardVisualization).where(DashboardVisualization.id == viz_id, DashboardVisualization.dashboard_id == dashboard_id)
    )
    v = result.scalar_one_or_none()
    if not v:
        raise HTTPException(status_code=404, detail="Visualization not found")
    await db.delete(v)
    dashboard.updated_at = datetime.utcnow()
    await db.commit()
    return {"status": "deleted", "id": viz_id}


@router.get("/dashboards/{dashboard_id}/runtime")
async def get_dashboard_runtime(
    dashboard_id: int,
    user_name: str = "John Doe",
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(Dashboard)
        .options(selectinload(Dashboard.visualizations))
        .where(Dashboard.id == dashboard_id, Dashboard.user_name == user_name)
    )
    dashboard = result.scalar_one_or_none()
    if not dashboard:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    visualizations_out: List[Dict[str, Any]] = []
    for v in sorted(dashboard.visualizations, key=lambda x: (x.order_index, x.id)):
        runtime_error = None
        rows: List[Dict[str, Any]] = []
        try:
            raw = await _execute_dashboard_sql(v.sql_query)
            rows = _normalize_rows_from_sql_result(raw)
        except Exception as e:
            runtime_error = str(e)
        try:
            stored_spec = json.loads(v.vega_spec) if v.vega_spec else {}
        except Exception:
            stored_spec = {}
        if isinstance(stored_spec, dict):
            stored_spec["data"] = {"values": rows}
            if "title" not in stored_spec or not stored_spec.get("title"):
                stored_spec["title"] = v.title
        visualizations_out.append({
            "id": v.id,
            "title": v.title,
            "sql_query": v.sql_query,
            "viz_type": v.viz_type,
            "x_field": v.x_field,
            "y_field": v.y_field,
            "z_field": v.z_field,
            "size": v.size,
            "order_index": v.order_index,
            "vega_spec": stored_spec,
            "rows_count": len(rows),
            "runtime_error": runtime_error,
        })

    return {
        **_dashboard_to_response(dashboard),
        "visualizations": visualizations_out,
    }


@router.post("/dashboards/explain")
async def explain_dashboard_visualization(body: DashboardExplainRequest):
    rows = [
        row for row in (body.rows or [])
        if isinstance(row, dict)
    ]
    if not rows:
        raise HTTPException(status_code=400, detail="Visualization data is required for explanation")

    explanation = await generate_visualization_explanation(
        title=body.title or "",
        sql_query=body.sql_query or "",
        viz_type=body.viz_type or "",
        x_field=body.x_field,
        y_field=body.y_field,
        z_field=body.z_field,
        rows=rows,
    )
    return explanation


# --- Agent Mode (react / supervisor / workflow) ---

@router.get("/agent-mode")
async def get_agent_mode():
    """Get the current agent mode."""
    data = await get_app_settings()
    return {
        "mode": data.get("agent_mode", "react"),
        "active_workflow_slug": data.get("active_workflow_slug", "nl2sql_optional_visualization"),
    }


@router.put("/agent-mode")
async def set_agent_mode(body: dict):
    """Set agent mode to 'react', 'supervisor', or 'workflow'. Triggers graph rebuild."""
    mode = (body.get("mode") or "").strip().lower()
    if mode not in ("react", "supervisor", "workflow"):
        raise HTTPException(status_code=400, detail="mode must be 'react', 'supervisor', or 'workflow'")
    await set_app_settings({"agent_mode": mode})
    await ensure_graph_uses_current_tools()
    return await get_agent_mode()


def _parse_workflow_definition(row: WorkflowDefinition) -> WorkflowDefinitionConfig:
    try:
        raw = json.loads(row.definition_json or "{}")
        return WorkflowDefinitionConfig.model_validate(raw)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Invalid workflow definition for {row.slug}: {e}")


def _workflow_to_response(row: WorkflowDefinition, active_slug: str | None = None) -> Dict[str, Any]:
    config = _parse_workflow_definition(row)
    return {
        "id": row.id,
        "slug": row.slug,
        "name": row.name,
        "description": row.description or "",
        "is_builtin": bool(row.is_builtin),
        "is_enabled": bool(row.is_enabled),
        "is_active": row.slug == active_slug,
        "definition": config.model_dump(),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.get("/workflows")
async def get_workflows(db: AsyncSession = Depends(get_db)):
    data = await get_app_settings()
    active_slug = data.get("active_workflow_slug", "nl2sql_optional_visualization")
    result = await db.execute(select(WorkflowDefinition).order_by(WorkflowDefinition.id))
    rows = result.scalars().all()
    return {
        "active_workflow_slug": active_slug,
        "workflows": [_workflow_to_response(row, active_slug) for row in rows],
    }


@router.get("/workflows/tools")
async def get_workflow_tools():
    from app.agent import get_all_tools
    tools = []
    for tool in get_all_tools():
        tools.append({
            "name": tool.name,
            "description": getattr(tool, "description", "") or "",
        })
    return {"tools": tools}


@router.get("/workflows/{workflow_id}")
async def get_workflow(workflow_id: int, db: AsyncSession = Depends(get_db)):
    data = await get_app_settings()
    row = (await db.execute(select(WorkflowDefinition).where(WorkflowDefinition.id == workflow_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return _workflow_to_response(row, data.get("active_workflow_slug"))


@router.put("/workflows/{workflow_id}")
async def update_workflow(workflow_id: int, body: dict, db: AsyncSession = Depends(get_db)):
    row = (await db.execute(select(WorkflowDefinition).where(WorkflowDefinition.id == workflow_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Workflow not found")

    config = _parse_workflow_definition(row).safe_update(body.get("definition") if isinstance(body.get("definition"), dict) else body)
    row.definition_json = json.dumps(config.model_dump(), default=_safe_json_default)
    row.updated_at = datetime.utcnow()
    if isinstance(body.get("is_enabled"), bool):
        row.is_enabled = bool(body["is_enabled"])
    await db.commit()
    await db.refresh(row)
    await ensure_graph_uses_current_tools()
    data = await get_app_settings()
    return _workflow_to_response(row, data.get("active_workflow_slug"))


@router.post("/workflows/{workflow_id}/validate")
async def validate_workflow(workflow_id: int, db: AsyncSession = Depends(get_db)):
    row = (await db.execute(select(WorkflowDefinition).where(WorkflowDefinition.id == workflow_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    config = _parse_workflow_definition(row)
    from app.agent import get_all_tools
    tool_names = {tool.name for tool in get_all_tools()}
    return validate_workflow_config(config, tool_names)


@router.put("/workflows/active/{slug}")
async def set_active_workflow(slug: str, db: AsyncSession = Depends(get_db)):
    clean_slug = (slug or "").strip()
    row = (await db.execute(select(WorkflowDefinition).where(WorkflowDefinition.slug == clean_slug))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not row.is_enabled:
        raise HTTPException(status_code=400, detail="Workflow is disabled")
    await set_app_settings({"active_workflow_slug": clean_slug})
    await ensure_graph_uses_current_tools()
    return {"active_workflow_slug": clean_slug}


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
    auth_type: str | None = None  # none, bearer, oauth_client_credentials, password_grant
    token_url: str | None = None
    token_username: str | None = None
    token_password: str | None = None
    token_grant_type: str | None = None
    token_request_format: str | None = None  # json or form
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

    @field_validator('auth_type')
    @classmethod
    def validate_auth_type(cls, v):
        if v is None or v == '':
            return None
        v = v.strip().lower()
        if v not in ['none', 'bearer', 'oauth_client_credentials', 'password_grant']:
            raise ValueError("auth_type must be 'none', 'bearer', 'oauth_client_credentials', or 'password_grant'")
        return v

    @field_validator('token_request_format')
    @classmethod
    def validate_token_request_format(cls, v):
        if v is None or v == '':
            return None
        v = v.strip().lower()
        if v not in ['json', 'form']:
            raise ValueError("token_request_format must be 'json' or 'form'")
        return v

    @model_validator(mode='after')
    def validate_oauth_fields(self):
        if self.auth_type in (None, 'none', 'bearer', 'password_grant'):
            return self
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
    auth_type: str | None = None
    token_url: str | None = None
    token_username: str | None = None
    token_grant_type: str | None = None
    token_request_format: str | None = None
    oauth2_access_token_url: str | None = None
    oauth2_client_id: str | None = None
    oauth2_scope: str | None = None
    # token_password and oauth2_client_secret are intentionally omitted from response

    class Config:
        from_attributes = True


class ConversationCreate(BaseModel):
    title: str = "New Conversation"
    user_name: str = "User"


def _normalize_mcp_auth_type(server: ServerCreate, existing: MCPServer | None = None) -> str:
    requested = (server.auth_type or "").strip()
    if requested:
        return requested
    if existing is not None and getattr(existing, "auth_type", None):
        return str(existing.auth_type)
    if (server.oauth2_access_token_url or "").strip() or (server.oauth2_client_id or "").strip():
        return "oauth_client_credentials"
    if (server.api_key or "").strip():
        return "bearer"
    return "none"


def _validate_mcp_auth_request(server: ServerCreate, auth_type: str, existing: MCPServer | None = None) -> None:
    if auth_type == "oauth_client_credentials":
        if not (server.oauth2_access_token_url or getattr(existing, "oauth2_access_token_url", None) or "").strip():
            raise HTTPException(status_code=400, detail="Access token URL is required for OAuth client credentials")
        if not (server.oauth2_client_id or getattr(existing, "oauth2_client_id", None) or "").strip():
            raise HTTPException(status_code=400, detail="Client ID is required for OAuth client credentials")
        if existing is None and not (server.oauth2_client_secret or "").strip():
            raise HTTPException(status_code=400, detail="Client secret is required for OAuth client credentials")
    elif auth_type == "password_grant":
        if not (server.token_url or getattr(existing, "token_url", None) or "").strip():
            raise HTTPException(status_code=400, detail="Token URL is required for username/password token auth")
        if not (server.token_username or getattr(existing, "token_username", None) or "").strip():
            raise HTTPException(status_code=400, detail="Username is required for username/password token auth")
        if existing is None and not (server.token_password or "").strip():
            raise HTTPException(status_code=400, detail="Password is required for username/password token auth")
    elif auth_type == "bearer":
        if existing is None and not (server.api_key or "").strip():
            raise HTTPException(status_code=400, detail="Bearer token/API key is required for bearer auth")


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
    is_pending: Optional[bool] = None
    worker_sequence: Optional[List[Dict[str, Any]]] = None
    nl2sql_artifacts: Optional[Dict[str, Any]] = None
    message_kind: Optional[str] = None
    clarification: Optional[Dict[str, Any]] = None
    clarification_context_used: Optional[List[Dict[str, Any]]] = None

    class Config:
        from_attributes = True


class SqlExportCreate(BaseModel):
    sql_query: str
    user_question: Optional[str] = None
    source_type: Literal["nl2sql", "sandbox"] = "nl2sql"
    conversation_id: Optional[int] = None
    message_id: Optional[str] = None
    submitted_by: Optional[str] = "John Doe"


class SqlExportJobResponse(BaseModel):
    job_id: str
    source_type: str
    conversation_id: Optional[int] = None
    message_id: Optional[str] = None
    user_question: Optional[str] = None
    submitted_by: Optional[str] = None
    status: str
    object_name: str
    file_name: str
    retention_days: int
    error_message: Optional[str] = None
    created_at: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    expires_at: Optional[str] = None
    deleted_at: Optional[str] = None


class SqlExportListResponse(BaseModel):
    jobs: List[SqlExportJobResponse]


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
        auth_type = _normalize_mcp_auth_type(server)
        _validate_mcp_auth_request(server, auth_type)
        token_url = (server.token_url or "").strip() or None
        token_username = (server.token_username or "").strip() or None
        token_password = (server.token_password or "").strip() or None
        token_grant_type = (server.token_grant_type or "").strip() or ("password" if auth_type == "password_grant" else None)
        token_request_format = (server.token_request_format or "").strip() or ("json" if auth_type == "password_grant" else None)
        oauth2_access_token_url = (server.oauth2_access_token_url or "").strip() or None
        oauth2_client_id = (server.oauth2_client_id or "").strip() or None
        oauth2_client_secret = (server.oauth2_client_secret or "").strip() or None
        oauth2_scope = (server.oauth2_scope or "").strip() or None
        if auth_type != "bearer":
            api_key = None
        if auth_type != "oauth_client_credentials":
            oauth2_access_token_url = None
            oauth2_client_id = None
            oauth2_client_secret = None
            oauth2_scope = None
        if auth_type != "password_grant":
            token_url = None
            token_username = None
            token_password = None
            token_grant_type = None
            token_request_format = None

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
            auth_type=auth_type,
            token_url=token_url,
            token_username=token_username,
            token_password=token_password,
            token_grant_type=token_grant_type,
            token_request_format=token_request_format,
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

    auth_type = _normalize_mcp_auth_type(server, db_server)
    _validate_mcp_auth_request(server, auth_type, db_server)

    db_server.auth_type = auth_type
    if auth_type == "bearer":
        db_server.api_key = api_key
        db_server.oauth2_access_token_url = None
        db_server.oauth2_client_id = None
        db_server.oauth2_client_secret = None
        db_server.oauth2_scope = None
        db_server.token_url = None
        db_server.token_username = None
        db_server.token_password = None
        db_server.token_grant_type = None
        db_server.token_request_format = None
    elif auth_type == "oauth_client_credentials":
        db_server.api_key = None
        db_server.oauth2_access_token_url = (server.oauth2_access_token_url or "").strip() or db_server.oauth2_access_token_url
        db_server.oauth2_client_id = (server.oauth2_client_id or "").strip() or db_server.oauth2_client_id
        if server.oauth2_client_secret is not None and (server.oauth2_client_secret or "").strip():
            db_server.oauth2_client_secret = (server.oauth2_client_secret or "").strip()
        db_server.oauth2_scope = (server.oauth2_scope or "").strip() or None
        db_server.token_url = None
        db_server.token_username = None
        db_server.token_password = None
        db_server.token_grant_type = None
        db_server.token_request_format = None
    elif auth_type == "password_grant":
        db_server.api_key = None
        db_server.oauth2_access_token_url = None
        db_server.oauth2_client_id = None
        db_server.oauth2_client_secret = None
        db_server.oauth2_scope = None
        db_server.token_url = (server.token_url or "").strip() or db_server.token_url
        db_server.token_username = (server.token_username or "").strip() or db_server.token_username
        if server.token_password is not None and (server.token_password or "").strip():
            db_server.token_password = (server.token_password or "").strip()
        db_server.token_grant_type = (server.token_grant_type or "").strip() or "password"
        db_server.token_request_format = (server.token_request_format or "").strip() or "json"
    else:
        db_server.api_key = None
        db_server.oauth2_access_token_url = None
        db_server.oauth2_client_id = None
        db_server.oauth2_client_secret = None
        db_server.oauth2_scope = None
        db_server.token_url = None
        db_server.token_username = None
        db_server.token_password = None
        db_server.token_grant_type = None
        db_server.token_request_format = None

    # Update server
    db_server.name = server.name
    db_server.transport_type = server.transport_type
    db_server.url = server.url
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
        .order_by(ChatMessage.created_at, ChatMessage.id)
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
        if msg.execution_metadata:
            try:
                meta = json.loads(msg.execution_metadata)
                if isinstance(meta, dict) and meta.get("model_id"):
                    item["model_id"] = meta["model_id"]
                if isinstance(meta, dict):
                    _apply_normalized_message_metadata(item, meta)
                    if bool(meta.get("pending")) or bool(meta.get("pending_approval")):
                        item["is_pending"] = True
                    if isinstance(meta.get("nl2sql_artifacts"), dict):
                        item["nl2sql_artifacts"] = meta["nl2sql_artifacts"]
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
                            tool_names: List[str] = []
                            if isinstance(tool_calls, list):
                                for tc in tool_calls:
                                    if not isinstance(tc, dict):
                                        continue
                                    name = str(tc.get("name") or "").strip()
                                    if name:
                                        tool_names.append(name)
                            duration_ms_raw = we.get("duration_ms")
                            duration_ms = int(duration_ms_raw) if isinstance(duration_ms_raw, (int, float)) else None
                            sequence.append({
                                "step": idx,
                                "worker_name": worker_name,
                                "tool_count": tool_count,
                                "tool_names": tool_names,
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
    app_settings = await get_app_settings()
    if not _setting_enabled(app_settings.get("execution_details_enabled"), True):
        raise HTTPException(status_code=404, detail="Execution details are disabled")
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
                user_message_content = ""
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
                    .order_by(ChatMessage.created_at, ChatMessage.id)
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
                web_search_requested = bool(request.get("web_search_enabled", False))
                web_search_globally_enabled = _setting_enabled(_app_settings.get("web_search_enabled"), True)
                web_search_enabled = web_search_requested and web_search_globally_enabled
                stream_queue: Queue = Queue()
                thread_id = f"chat_{conversation_id}_{user_message_id or 0}"
                stream_config = {"configurable": {"thread_id": thread_id}}
                pending_meta = {
                    "prompt_messages": prompt_messages,
                    "tool_calls": [],
                    "model_id": model_id,
                    "pending": True,
                    "thread_id": thread_id,
                }
                assistant_msg = ChatMessage(
                    role="assistant",
                    content=PENDING_ASSISTANT_PLACEHOLDER,
                    created_at=datetime.utcnow(),
                    conversation_id=conversation_id,
                    execution_metadata=json.dumps(pending_meta, default=_safe_json_default),
                )
                db.add(assistant_msg)
                await db.commit()
                await db.refresh(assistant_msg)
                assistant_message_id = int(assistant_msg.id)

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
                persistence_state: Dict[str, Any] = {
                    "full_response": "",
                    "pending_interrupt": None,
                }
                ended_with_pending_interrupt = False
                while True:
                    item = await loop.run_in_executor(None, stream_queue.get)
                    if item is STREAM_GRAPH_DONE:
                        break
                    if isinstance(item, dict) and item.get("type") == "stream_event":
                        event = item.get("event") or {}
                        if isinstance(event, dict):
                            yield _encode_stream_event_line(event)
                        continue
                    if isinstance(item, dict) and item.get("type") == PENDING_INTERRUPT:
                        ended_with_pending_interrupt = True
                        pending_payload = item.get("payload") or {}
                        persistence_state["pending_interrupt"] = pending_payload
                        pending_line = _build_pending_interrupt_line(
                            pending_payload if isinstance(pending_payload, dict) else {},
                            thread_id=str(item.get("thread_id") or ""),
                            conversation_id=int(conversation_id),
                        )
                        yield pending_line
                        continue
                    if item is not None and not isinstance(item, dict):
                        full_response += item
                        persistence_state["full_response"] = full_response
                        yield item

                last_state: Optional[Dict[str, Any]] = None
                capture: Dict[str, Any] = {}
                persisted_response = ""
                persisted_error: Optional[str] = None
                try:
                    last_state_raw, capture_raw = await future
                    last_state = last_state_raw if isinstance(last_state_raw, dict) else {}
                    capture = capture_raw if isinstance(capture_raw, dict) else {}
                    pending_interrupt = (
                        persistence_state.get("pending_interrupt")
                        if isinstance(persistence_state.get("pending_interrupt"), dict)
                        else None
                    )
                    final_text = _resolve_assistant_response_text(
                        str(persistence_state.get("full_response") or ""),
                        last_state,
                    )
                    if isinstance(capture.get("nl2sql_artifacts"), dict) and not pending_interrupt:
                        question_for_suggestions = str(user_message_content or "").strip()
                        tool_context = _collect_nl2sql_tool_context(last_state, capture)
                        llm_suggestions = await generate_nl2sql_suggestions(
                            question_for_suggestions,
                            final_text,
                            capture["nl2sql_artifacts"],
                            tool_context,
                        )
                        if llm_suggestions:
                            capture["nl2sql_artifacts"]["suggestions"] = llm_suggestions
                        final_text = _ensure_complete_visualization_block(
                            final_text,
                            capture.get("nl2sql_artifacts") if isinstance(capture.get("nl2sql_artifacts"), dict) else None,
                            user_question=question_for_suggestions,
                        )
                        final_text = _ensure_nl2sql_result_cap_notice(
                            final_text,
                            capture.get("nl2sql_artifacts") if isinstance(capture.get("nl2sql_artifacts"), dict) else None,
                        )
                        final_text = _ensure_complete_nl2sql_result_table(
                            final_text,
                            capture.get("nl2sql_artifacts") if isinstance(capture.get("nl2sql_artifacts"), dict) else None,
                        )
                    pending_interrupt_type = _interrupt_type(pending_interrupt) if pending_interrupt else None
                    if pending_interrupt and pending_interrupt_type == "clarification":
                        final_text = str(pending_interrupt.get("question") or "").strip() or final_text
                        execution_meta = _clarification_request_metadata(
                            pending_interrupt,
                            thread_id=thread_id,
                            model_id=model_id,
                        )
                    else:
                        execution_meta = _build_assistant_execution_metadata(
                            prompt_messages,
                            model_id,
                            last_state,
                            capture,
                            pending=bool(pending_interrupt),
                            pending_approval=bool(pending_interrupt and pending_interrupt_type == "approval"),
                            pending_interrupt_type=pending_interrupt_type,
                        )
                        if pending_interrupt and pending_interrupt_type == "agent_selection":
                            final_text = _agent_selection_request_text(pending_interrupt)
                        elif pending_interrupt and pending_interrupt_type == "approval" and not final_text.strip():
                            final_text = "Awaiting your approval for the suggested action below."

                    await _save_or_update_assistant_message(
                        int(conversation_id),
                        assistant_message_id=assistant_message_id,
                        content=final_text,
                        execution_metadata=execution_meta,
                    )
                    persisted_response = final_text
                    streamed_text = str(persistence_state.get("full_response") or "").strip()
                    if streamed_text and final_text.startswith(streamed_text):
                        appended_text = final_text[len(streamed_text):]
                        if appended_text.strip():
                            full_response = final_text
                            persistence_state["full_response"] = final_text
                            yield appended_text
                except Exception as e:
                    import traceback

                    error_msg = f"Error in chat: {str(e)}\n{traceback.format_exc()}"
                    fallback_content = str(persistence_state.get("full_response") or "").strip()
                    if not fallback_content:
                        fallback_content = (
                            "The request encountered an error. Please try again.\n\nError: "
                            + str(e)[:800]
                        )
                    await _save_or_update_assistant_message(
                        int(conversation_id),
                        assistant_message_id=assistant_message_id,
                        content=fallback_content[:ASSISTANT_CONTENT_MAX_CHARS],
                        execution_metadata={
                            "error": error_msg[:10000],
                            "error_type": type(e).__name__,
                            "model_id": model_id,
                        },
                    )
                    persisted_response = fallback_content[:ASSISTANT_CONTENT_MAX_CHARS]
                    persisted_error = error_msg

                if ended_with_pending_interrupt:
                    # Do not run normal post-stream finalization; client will call /resume.
                    return

                if persisted_error:
                    yield f"\n\nError: {persisted_error}"
                    return

                if (not full_response or not full_response.strip()) and persisted_response:
                    full_response = persisted_response
                    yield persisted_response
                
            except asyncio.CancelledError:
                return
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
                    try:
                        await _save_or_update_assistant_message(
                            int(conversation_id),
                            assistant_message_id=locals().get("assistant_message_id"),
                            content=fallback_content[:ASSISTANT_CONTENT_MAX_CHARS],
                            execution_metadata={
                                "error": error_msg[:10000],
                                "error_type": type(e).__name__,
                                "model_id": locals().get("model_id", "openai.gpt-4o"),
                            },
                        )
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
    Resume the graph after an approval or clarification interrupt.
    Body:
      { "conversation_id": int, "thread_id": str, "resume": { "approved": bool }, "model_id"?: str }
      { "conversation_id": int, "thread_id": str, "resume": { "clarification_response": { "value": str, "label"?: str, "free_text"?: str } }, "model_id"?: str }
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
    if isinstance(resume.get("clarification_response"), dict):
        resume_interrupt_type = "clarification"
    elif isinstance(resume.get("agent_selection"), dict):
        resume_interrupt_type = "agent_selection"
    else:
        resume_interrupt_type = "approval"

    async def generate_resume_responses():
        full_response = ""
        execution_capture: Dict[str, Any] = {}
        resume_context_used: Optional[Dict[str, Any]] = None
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
                logger.exception("Failed to build resume system prompt for conversation %s", conversation_id)
            if resume_interrupt_type == "agent_selection":
                try:
                    selection = resume.get("agent_selection") or {}
                    selected_name = str(selection.get("name") or selection.get("id") or "Fusion agent").strip()
                    selected_id = str(selection.get("id") or "").strip()
                    content = f"Selected Fusion agent: {selected_name}"
                    if selected_id and selected_id != selected_name:
                        content += f" ({selected_id})"
                    user_msg = ChatMessage(
                        role="user",
                        content=content[:10000],
                        created_at=datetime.utcnow(),
                        conversation_id=conversation_id,
                        execution_metadata=json.dumps({
                            "message_kind": "agent_selection_response",
                            "thread_id": thread_id,
                            "agent_selection": selection,
                        }, default=_safe_json_default),
                    )
                    db.add(user_msg)
                    conv_result = await db.execute(
                        select(Conversation).where(Conversation.id == conversation_id)
                    )
                    conv = conv_result.scalar_one_or_none()
                    if conv:
                        conv.updated_at = datetime.utcnow()
                    await db.commit()
                except Exception:
                    logger.exception(
                        "Failed to persist Fusion agent selection before resume for conversation=%s thread_id=%s",
                        conversation_id,
                        thread_id,
                    )
            if resume_interrupt_type == "clarification":
                try:
                    clarification_response = resume.get("clarification_response") or {}
                    msg_result = await db.execute(
                        select(ChatMessage)
                        .where(ChatMessage.conversation_id == conversation_id)
                        .order_by(desc(ChatMessage.created_at), desc(ChatMessage.id))
                    )
                    candidate_messages = msg_result.scalars().all()
                    pending_request: Optional[ChatMessage] = None
                    pending_meta: Dict[str, Any] = {}
                    for candidate in candidate_messages:
                        if candidate.role != "assistant" or not candidate.execution_metadata:
                            continue
                        try:
                            meta_obj = json.loads(candidate.execution_metadata)
                        except (TypeError, ValueError):
                            continue
                        clarification = meta_obj.get("clarification") if isinstance(meta_obj, dict) else None
                        if not isinstance(clarification, dict):
                            continue
                        if (
                            str(meta_obj.get("message_kind") or "").strip() == "clarification_request"
                            and str(clarification.get("thread_id") or "").strip() == thread_id
                            and str(clarification.get("status") or "").strip().lower() == "pending"
                        ):
                            pending_request = candidate
                            pending_meta = meta_obj
                            break

                    if pending_request is not None:
                        response_meta = _clarification_response_metadata(
                            pending_meta.get("clarification") if isinstance(pending_meta.get("clarification"), dict) else {},
                            clarification_response if isinstance(clarification_response, dict) else {},
                            thread_id=thread_id,
                        )
                        clarification = pending_meta.get("clarification") if isinstance(pending_meta.get("clarification"), dict) else {}
                        clarification.update(response_meta["clarification"])
                        clarification["question"] = str(clarification.get("question") or pending_request.content or "").strip()
                        clarification["options"] = clarification.get("options") if isinstance(clarification.get("options"), list) else []
                        pending_meta["clarification"] = clarification
                        pending_meta["pending"] = False
                        pending_request.execution_metadata = json.dumps(pending_meta, default=_safe_json_default)

                        response_text = _clarification_response_text(
                            clarification_response if isinstance(clarification_response, dict) else {}
                        )
                        user_msg = ChatMessage(
                            role="user",
                            content=response_text[:10000],
                            created_at=datetime.utcnow(),
                            conversation_id=conversation_id,
                            execution_metadata=json.dumps(response_meta, default=_safe_json_default),
                        )
                        db.add(user_msg)
                        resume_context_used = response_meta.get("clarification")

                        conv_result = await db.execute(
                            select(Conversation).where(Conversation.id == conversation_id)
                        )
                        conv = conv_result.scalar_one_or_none()
                        if conv:
                            conv.updated_at = datetime.utcnow()
                        await db.commit()
                    else:
                        logger.warning(
                            "No pending clarification request found for conversation=%s thread_id=%s during resume",
                            conversation_id,
                            thread_id,
                        )
                except Exception:
                    logger.exception(
                        "Failed to persist clarification resolution before resume for conversation=%s thread_id=%s",
                        conversation_id,
                        thread_id,
                    )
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
            if isinstance(item, dict) and item.get("type") == PENDING_INTERRUPT:
                pending_payload = item.get("payload") or {}
                pending_line = _build_pending_interrupt_line(
                    pending_payload if isinstance(pending_payload, dict) else {},
                    thread_id=str(item.get("thread_id") or ""),
                    conversation_id=int(conversation_id),
                )
                yield pending_line
                continue
            if item is not None and not isinstance(item, dict):
                full_response += item
                yield item
        last_state, capture = await future
        if isinstance(capture, dict):
            execution_capture = capture
        final_text = _resolve_resumed_assistant_response_text(full_response, last_state if isinstance(last_state, dict) else None)
        if final_text.strip() and conversation_id:
            async with AsyncSessionLocal() as db:
                try:
                    primary_user_question = ""
                    if isinstance(execution_capture.get("nl2sql_artifacts"), dict):
                        msg_result = await db.execute(
                            select(ChatMessage)
                            .where(ChatMessage.conversation_id == conversation_id)
                            .order_by(ChatMessage.created_at, ChatMessage.id)
                        )
                        primary_user_question = _extract_latest_primary_user_question(msg_result.scalars().all())
                        tool_context = _collect_nl2sql_tool_context(
                            last_state if isinstance(last_state, dict) else None,
                            execution_capture,
                        )
                        llm_suggestions = await generate_nl2sql_suggestions(
                            primary_user_question,
                            final_text,
                            execution_capture["nl2sql_artifacts"],
                            tool_context,
                        )
                        if llm_suggestions:
                            execution_capture["nl2sql_artifacts"]["suggestions"] = llm_suggestions
                        final_text = _ensure_complete_visualization_block(
                            final_text,
                            execution_capture.get("nl2sql_artifacts") if isinstance(execution_capture.get("nl2sql_artifacts"), dict) else None,
                            user_question=primary_user_question,
                        )
                        final_text = _ensure_nl2sql_result_cap_notice(
                            final_text,
                            execution_capture.get("nl2sql_artifacts") if isinstance(execution_capture.get("nl2sql_artifacts"), dict) else None,
                        )
                        final_text = _ensure_complete_nl2sql_result_table(
                            final_text,
                            execution_capture.get("nl2sql_artifacts") if isinstance(execution_capture.get("nl2sql_artifacts"), dict) else None,
                        )
                    resume_meta_obj = _build_assistant_execution_metadata(
                        [],
                        model_id,
                        last_state if isinstance(last_state, dict) else None,
                        execution_capture,
                    )
                    resume_meta_obj["resumed"] = True
                    if resume_interrupt_type == "clarification":
                        if resume_context_used:
                            resume_meta_obj["clarification_context_used"] = [resume_context_used]
                        if resume_context_used and resume_context_used.get("resolved_subject_area"):
                            resume_meta_obj["resolved_subject_area"] = resume_context_used["resolved_subject_area"]
                        if resume_context_used and resume_context_used.get("resolved_timeframe"):
                            resume_meta_obj["resolved_timeframe"] = resume_context_used["resolved_timeframe"]
                    resume_meta = json.dumps(resume_meta_obj, default=_safe_json_default)
                    assistant_msg = ChatMessage(
                        role="assistant",
                        content=final_text[:ASSISTANT_CONTENT_MAX_CHARS],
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
                    streamed_text = (full_response or "").strip()
                    if streamed_text and final_text.startswith(streamed_text):
                        appended_text = final_text[len(streamed_text):]
                        if appended_text.strip():
                            full_response = final_text
                            yield appended_text
                except Exception:
                    logger.exception(
                        "Failed to persist resumed assistant message for conversation=%s thread_id=%s",
                        conversation_id,
                        thread_id,
                    )

    return StreamingResponse(
        generate_resume_responses(),
        media_type="text/plain",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


# ---------------------------------------------------------------------------
# SQL full-result exports and SQL Sandbox direct execution

def _sql_export_enabled() -> bool:
    return bool(getattr(settings, "nl2sql_export_enabled", True))


def _sql_export_package_prefix() -> str:
    owner = (getattr(settings, "nl2sql_export_package_owner", "NL2SQL") or "NL2SQL").strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9_#$]{0,127}", owner):
        raise HTTPException(status_code=500, detail="Invalid NL2SQL export package owner configuration")
    return f"{owner}.NL2SQL_EXPORT_PKG"


def _sql_export_retention_days() -> int:
    try:
        days = int(getattr(settings, "nl2sql_export_retention_days", 7) or 7)
    except Exception:
        days = 7
    return max(1, days)


def _normalize_export_job(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = {}
    if not isinstance(raw, dict):
        raw = {}
    return {
        "job_id": str(raw.get("job_id") or ""),
        "source_type": str(raw.get("source_type") or "nl2sql"),
        "conversation_id": raw.get("conversation_id"),
        "message_id": None if raw.get("message_id") is None else str(raw.get("message_id")),
        "user_question": None if raw.get("user_question") is None else str(raw.get("user_question")),
        "submitted_by": None if raw.get("submitted_by") is None else str(raw.get("submitted_by")),
        "status": str(raw.get("status") or "UNKNOWN"),
        "object_name": str(raw.get("object_name") or ""),
        "file_name": str(raw.get("file_name") or ""),
        "retention_days": int(raw.get("retention_days") or _sql_export_retention_days()),
        "error_message": None if raw.get("error_message") is None else str(raw.get("error_message")),
        "created_at": raw.get("created_at"),
        "started_at": raw.get("started_at"),
        "completed_at": raw.get("completed_at"),
        "expires_at": raw.get("expires_at"),
        "deleted_at": raw.get("deleted_at"),
        "_object_uri": raw.get("object_uri"),
    }


async def _call_sql_export_function(db: AsyncSession, function_name: str, params: Dict[str, Any]) -> Any:
    package = _sql_export_package_prefix()
    if function_name == "submit_export_job":
        stmt = text(f"""
            DECLARE
                l_payload CLOB;
            BEGIN
                l_payload := {package}.submit_export_job(
                    p_job_id => :job_id,
                    p_sql_query => :sql_query,
                    p_user_question => :user_question,
                    p_source_type => :source_type,
                    p_conversation_id => :conversation_id,
                    p_message_id => :message_id,
                    p_submitted_by => :submitted_by,
                    p_object_uri => :object_uri,
                    p_object_name => :object_name,
                    p_file_name => :file_name,
                    p_retention_days => :retention_days,
                    p_credential_name => :credential_name
                );
            END;
        """)
        legacy_stmt = text(f"""
            DECLARE
                l_payload CLOB;
            BEGIN
                l_payload := {package}.submit_export_job(
                    p_job_id => :job_id,
                    p_sql_query => :sql_query,
                    p_source_type => :source_type,
                    p_conversation_id => :conversation_id,
                    p_message_id => :message_id,
                    p_submitted_by => :submitted_by,
                    p_object_uri => :object_uri,
                    p_object_name => :object_name,
                    p_file_name => :file_name,
                    p_retention_days => :retention_days,
                    p_credential_name => :credential_name
                );
            END;
        """)
    elif function_name == "get_export_job":
        stmt = text(f"SELECT {package}.get_export_job(p_job_id => :job_id) AS payload FROM dual")
        legacy_stmt = None
    elif function_name == "list_export_jobs":
        stmt = text(f"SELECT {package}.list_export_jobs(p_limit => :limit) AS payload FROM dual")
        legacy_stmt = None
    elif function_name == "mark_export_deleted":
        stmt = text(f"""
            DECLARE
                l_payload CLOB;
            BEGIN
                l_payload := {package}.mark_export_deleted(p_job_id => :job_id);
            END;
        """)
        legacy_stmt = None
    else:
        raise HTTPException(status_code=500, detail="Invalid SQL export function")

    try:
        try:
            result = await db.execute(stmt, params)
        except Exception as e:
            if function_name != "submit_export_job" or legacy_stmt is None or "PLS-00306" not in str(e):
                raise
            await db.rollback()
            result = await db.execute(legacy_stmt, params)
        if function_name in {"submit_export_job", "mark_export_deleted"}:
            await db.commit()
            result = await db.execute(
                text(f"SELECT {package}.get_export_job(p_job_id => :job_id) AS payload FROM dual"),
                {"job_id": params.get("job_id")},
            )
        payload = result.scalar_one()
        if hasattr(payload, "read"):
            payload = payload.read()
        return payload
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"SQL export package call failed: {str(e)}")


def _get_object_storage_client_and_namespace() -> Tuple[Any, str]:
    try:
        import oci
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"OCI Python SDK is not installed: {str(e)}")

    region = (getattr(settings, "nl2sql_export_region", "") or getattr(settings, "region", "") or "ap-hyderabad-1").strip()
    configured_namespace = (getattr(settings, "nl2sql_export_namespace", "") or "").strip()
    try:
        config = oci.config.from_file(settings.oci_config_file, settings.oci_profile)
        if region:
            config["region"] = region
        client = oci.object_storage.ObjectStorageClient(config)
        namespace = configured_namespace or client.get_namespace().data
        if not namespace:
            raise RuntimeError("Object Storage namespace could not be resolved")
        return client, namespace
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to initialize Object Storage client: {str(e)}")


def _build_sql_export_object_target(job_id: str, source_type: str, conversation_id: Optional[int]) -> Tuple[str, str, str]:
    client, namespace = _get_object_storage_client_and_namespace()
    # Keep the client initialization here to fail fast before scheduling the DB job.
    del client
    region = (getattr(settings, "nl2sql_export_region", "") or getattr(settings, "region", "") or "ap-hyderabad-1").strip()
    bucket = (getattr(settings, "nl2sql_export_bucket", "") or "talk2everything").strip()
    prefix = (getattr(settings, "nl2sql_export_object_prefix", "") or "nl2sql-exports").strip().strip("/")
    date_path = datetime.utcnow().strftime("%Y/%m/%d")
    object_name = f"{prefix}/{date_path}/{job_id}.csv.gz" if prefix else f"{date_path}/{job_id}.csv.gz"
    file_prefix = "sandbox" if source_type == "sandbox" else "nl2sql"
    del file_prefix, conversation_id
    file_name = f"{job_id}.csv.gz"
    object_uri = (
        f"https://objectstorage.{region}.oraclecloud.com/n/{namespace}/b/{bucket}/o/"
        f"{quote(object_name, safe='/')}"
    )
    return object_uri, object_name, file_name


async def _get_sql_export_job_or_404(db: AsyncSession, job_id: str) -> Dict[str, Any]:
    payload = await _call_sql_export_function(db, "get_export_job", {"job_id": job_id})
    job = _normalize_export_job(payload)
    if not job.get("job_id"):
        raise HTTPException(status_code=404, detail="Export job not found")
    await _hydrate_sql_export_job_question(db, job)
    return job


async def _resolve_sql_export_question(db: AsyncSession, job: Dict[str, Any]) -> str:
    conversation_id = job.get("conversation_id")
    if conversation_id is None:
        return ""
    try:
        conversation_id_int = int(conversation_id)
    except Exception:
        return ""

    result = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id_int)
        .order_by(ChatMessage.created_at, ChatMessage.id)
    )
    messages = result.scalars().all()
    if not messages:
        return ""

    message_id = str(job.get("message_id") or "").strip()
    if message_id:
        match = re.search(r"(\d+)$", message_id)
        if match:
            target_id = int(match.group(1))
            for index, msg in enumerate(messages):
                if int(getattr(msg, "id", 0) or 0) == target_id:
                    return _extract_latest_primary_user_question(messages[:index])

    return _extract_latest_primary_user_question(messages)


async def _hydrate_sql_export_job_question(db: AsyncSession, job: Dict[str, Any]) -> Dict[str, Any]:
    if str(job.get("user_question") or "").strip():
        return job
    question = await _resolve_sql_export_question(db, job)
    if question:
        job["user_question"] = question
    return job


def _sql_export_object_stem(object_name: str) -> str:
    return object_name[:-7] if object_name.endswith(".csv.gz") else object_name


def _list_sql_export_object_names(client: Any, namespace: str, bucket: str, object_name: str) -> List[str]:
    stem = _sql_export_object_stem(object_name)
    names: List[str] = []
    start: Optional[str] = None
    while True:
        response = client.list_objects(namespace, bucket, prefix=stem, start=start)
        for obj in response.data.objects or []:
            name = str(getattr(obj, "name", "") or "")
            if name == object_name or name.startswith(f"{stem}_"):
                names.append(name)
        start = getattr(response.data, "next_start_with", None)
        if not start:
            break
    return sorted(set(names))


@router.post("/sql/exports", response_model=SqlExportJobResponse)
async def create_sql_export_job(body: SqlExportCreate, db: AsyncSession = Depends(get_db)):
    if not _sql_export_enabled():
        raise HTTPException(status_code=403, detail="SQL exports are disabled")
    from app.sql_validator import validate_read_only_sql, normalize_read_only_sql

    sql = normalize_read_only_sql((body.sql_query or "").strip())
    if not sql:
        raise HTTPException(status_code=400, detail="sql_query is required")
    rejection = validate_read_only_sql(sql)
    if rejection is not None:
        raise HTTPException(status_code=400, detail=f"Read-only violation: {rejection}")

    job_id = uuid.uuid4().hex
    object_uri, object_name, file_name = _build_sql_export_object_target(job_id, body.source_type, body.conversation_id)
    payload = await _call_sql_export_function(
        db,
        "submit_export_job",
        {
            "job_id": job_id,
            "sql_query": sql,
            "user_question": (body.user_question or "").strip() or None,
            "source_type": body.source_type,
            "conversation_id": body.conversation_id,
            "message_id": body.message_id,
            "submitted_by": (body.submitted_by or "John Doe").strip() or "John Doe",
            "object_uri": object_uri,
            "object_name": object_name,
            "file_name": file_name,
            "retention_days": _sql_export_retention_days(),
            "credential_name": getattr(settings, "nl2sql_export_credential_name", "OCI$RESOURCE_PRINCIPAL"),
        },
    )
    job = _normalize_export_job(payload)
    if not str(job.get("user_question") or "").strip() and body.user_question:
        job["user_question"] = body.user_question.strip()
    await _hydrate_sql_export_job_question(db, job)
    return job


@router.get("/sql/exports", response_model=SqlExportListResponse)
async def list_sql_export_jobs(limit: int = 50, submitted_by: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    if not _sql_export_enabled():
        raise HTTPException(status_code=403, detail="SQL exports are disabled")
    limit = max(1, min(int(limit or 50), 200))
    payload = await _call_sql_export_function(db, "list_export_jobs", {"limit": limit})
    try:
        raw_jobs = json.loads(payload) if isinstance(payload, str) else payload
    except Exception:
        raw_jobs = []
    jobs = [_normalize_export_job(item) for item in raw_jobs] if isinstance(raw_jobs, list) else []
    if submitted_by:
        submitted_by_norm = submitted_by.strip().lower()
        jobs = [
            job for job in jobs
            if str(job.get("submitted_by") or "").strip().lower() == submitted_by_norm
        ]
    for job in jobs:
        await _hydrate_sql_export_job_question(db, job)
    return {"jobs": jobs}


@router.get("/sql/exports/{job_id}", response_model=SqlExportJobResponse)
async def get_sql_export_job(job_id: str, db: AsyncSession = Depends(get_db)):
    if not _sql_export_enabled():
        raise HTTPException(status_code=403, detail="SQL exports are disabled")
    return await _get_sql_export_job_or_404(db, job_id)


@router.get("/sql/exports/{job_id}/download")
async def download_sql_export_job(job_id: str, db: AsyncSession = Depends(get_db)):
    if not _sql_export_enabled():
        raise HTTPException(status_code=403, detail="SQL exports are disabled")
    job = await _get_sql_export_job_or_404(db, job_id)
    if str(job.get("status") or "").upper() != "SUCCEEDED":
        raise HTTPException(status_code=409, detail="Export is not ready for download")
    object_name = str(job.get("object_name") or "")
    file_name = str(job.get("file_name") or f"{job_id}.csv.gz")
    if not object_name:
        raise HTTPException(status_code=404, detail="Export object is missing")

    client, namespace = _get_object_storage_client_and_namespace()
    bucket = (getattr(settings, "nl2sql_export_bucket", "") or "talk2everything").strip()
    try:
        object_names = _list_sql_export_object_names(client, namespace, bucket, object_name)
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Export object could not be listed: {str(e)}")
    if not object_names:
        raise HTTPException(status_code=404, detail="Export object could not be found")

    if len(object_names) > 1:
        zip_file_name = file_name[:-7] + ".zip" if file_name.endswith(".csv.gz") else f"{file_name}.zip"

        def iter_zip() -> Iterator[bytes]:
            spool = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
            try:
                with zipfile.ZipFile(spool, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
                    for generated_name in object_names:
                        response = client.get_object(namespace, bucket, generated_name)
                        archive_name = generated_name.rsplit("/", 1)[-1]
                        try:
                            with archive.open(archive_name, "w") as dest:
                                for chunk in response.data.raw.stream(1024 * 1024, decode_content=False):
                                    if chunk:
                                        dest.write(chunk)
                        finally:
                            try:
                                response.data.raw.close()
                            except Exception:
                                pass
                spool.seek(0)
                while True:
                    chunk = spool.read(1024 * 1024)
                    if not chunk:
                        break
                    yield chunk
            finally:
                spool.close()

        return StreamingResponse(
            iter_zip(),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{zip_file_name}"'},
        )

    try:
        response = client.get_object(namespace, bucket, object_names[0])
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Export object could not be read: {str(e)}")

    def iter_object() -> Iterator[bytes]:
        try:
            for chunk in response.data.raw.stream(1024 * 1024, decode_content=False):
                if chunk:
                    yield chunk
        finally:
            try:
                response.data.raw.close()
            except Exception:
                pass

    return StreamingResponse(
        iter_object(),
        media_type="application/gzip",
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )


@router.delete("/sql/exports/{job_id}", response_model=SqlExportJobResponse)
async def delete_sql_export_job(job_id: str, db: AsyncSession = Depends(get_db)):
    if not _sql_export_enabled():
        raise HTTPException(status_code=403, detail="SQL exports are disabled")
    job = await _get_sql_export_job_or_404(db, job_id)
    status = str(job.get("status") or "").upper()
    if status == "RUNNING":
        raise HTTPException(status_code=409, detail="Cannot delete an export while it is running")

    object_name = str(job.get("object_name") or "")
    if object_name and status == "SUCCEEDED":
        client, namespace = _get_object_storage_client_and_namespace()
        bucket = (getattr(settings, "nl2sql_export_bucket", "") or "talk2everything").strip()
        try:
            for generated_name in _list_sql_export_object_names(client, namespace, bucket, object_name):
                client.delete_object(namespace, bucket, generated_name)
        except Exception as e:
            status_code = getattr(e, "status", None)
            if status_code != 404:
                raise HTTPException(status_code=500, detail=f"Failed to delete export object: {str(e)}")

    payload = await _call_sql_export_function(db, "mark_export_deleted", {"job_id": job_id})
    return _normalize_export_job(payload)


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
Query results JSON. If it includes `truncated: true`, more records exist and only
the first `row_limit` rows were returned:
```json
{results}
```

Instructions:
1. Briefly explain what this query returns.
2. Highlight key insights from the data.
3. If `truncated` is true, clearly state that the visible results are capped and
that more records exist. Do not claim an exact total unless it is present in the JSON.
4. If the data is suitable for visualization, generate an appropriate Vega-Lite \
chart specification as a fenced JSON code block (```json ... ```).
"""


@router.post("/sql/execute")
async def sql_sandbox_execute(request: dict):
    """
    SQL Sandbox — execute a user-edited SQL query directly (bypasses the LLM).

    Layer 2 validation runs here; Layer 3 runs inside the MCP tool.
    Only SELECT / WITH queries are allowed.
    """
    app_settings = await get_app_settings()
    if not _setting_enabled(app_settings.get("sql_sandbox_enabled"), True):
        raise HTTPException(status_code=403, detail="SQL sandbox is disabled")
    from app.sql_validator import validate_read_only_sql, normalize_read_only_sql
    from app.mcp_manager import ACTIVE_TOOLS

    sql = normalize_read_only_sql((request.get("sql") or "").strip())
    if not sql:
        raise HTTPException(status_code=400, detail="sql is required")

    # --- Layer 2: backend validation ---
    rejection = validate_read_only_sql(sql)
    if rejection is not None:
        raise HTTPException(status_code=400, detail=f"Read-only violation: {rejection}")

    # Find the execute_read_only_sql tool from ACTIVE_TOOLS
    tool = None
    for t in ACTIVE_TOOLS:
        if t.name.lower().endswith("execute_read_only_sql"):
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
    app_settings = await get_app_settings()
    if not _setting_enabled(app_settings.get("sql_sandbox_enabled"), True):
        raise HTTPException(status_code=403, detail="SQL sandbox is disabled")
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
            result_truncated = bool((results or {}).get("truncated") is True)
            row_limit = (results or {}).get("row_limit")
            try:
                row_limit = int(row_limit) if row_limit is not None else 100
            except Exception:
                row_limit = 100
            result_message = str((results or {}).get("message") or "").strip()
            if not result_message and result_truncated:
                result_message = f"More records exist. Results were capped to the first {row_limit} rows."
            table_json = json.dumps({"_sandboxTable": True, "columns": cols, "data": rows_data}, default=_safe_json_default)
            result_heading = (
                f"### Results ({len(rows_data)} rows, capped)"
                if result_truncated
                else f"### Results ({len(rows_data)} rows)"
            )
            capped_note = f"\n\n> **Result limit:** {result_message}" if result_truncated else ""
            preamble = (
                f"## \U0001f4dd SQL Sandbox \u2014 Edited Query\n\n"
                f"```sql\n{sql}\n```\n\n"
                f"{result_heading}{capped_note}\n\n"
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
        .order_by(ChatMessage.created_at, ChatMessage.id)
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
