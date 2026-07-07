from typing import Annotated, Sequence, TypedDict, Any, List, Optional, Dict, Tuple
from datetime import datetime
from contextvars import ContextVar
from queue import Queue
import os
import re
import json
import time
import logging

from langchain_core.messages import BaseMessage, HumanMessage, AIMessage, ToolMessage, SystemMessage
from langchain_core.tools import BaseTool
from langchain_oci import ChatOCIGenAI
from oci_openai import OciOpenAI, OciUserPrincipalAuth
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langgraph.errors import GraphInterrupt
from langgraph.types import interrupt, Command
try:
    from langgraph.checkpoint.memory import MemorySaver
except ImportError:
    from langgraph.checkpoint.memory import InMemorySaver as MemorySaver  # noqa: N813
from langchain_core.tools import tool
from langchain_core.runnables import RunnableConfig

from app.config import settings
from app.mcp_manager import (
    ACTIVE_TOOLS,
    mcp_manager,
    _ensure_no_any_in_schema,
    set_main_loop_for_tools,
    get_main_loop_for_tools,
)
from app.tool_visibility import is_tool_enabled
from app.tool_approval import tool_requires_approval, get_tool_approval_config
from app.nl2sql_canvas import build_nl2sql_state_snapshot, is_nl2sql_tool, merge_nl2sql_artifacts
from app.services.clarification import evaluate_clarification_need, clarification_messages_for_resume
from app.a2a_fusion import (
    build_a2a_headers,
    clean_optional_url,
    resolve_a2a_auth_token,
    resolve_agent_endpoint,
    search_fusion_agents,
)
from app.workflows.predicates import should_visualize
from app.workflows.schemas import WorkflowDefinitionConfig
from app.workflows.validator import validate_workflow_config

logger = logging.getLogger(__name__)

# Context var for API to capture full prompt and raw response (set by API before run, read after)
_execution_capture_var: ContextVar[dict | None] = ContextVar("execution_capture", default=None)

# Context var for queue-based token streaming (set by run_graph_streaming in executor thread)
_stream_queue_var: ContextVar[Optional[Queue]] = ContextVar("stream_queue", default=None)

# Context var for web search tool: when True, include {"type": "web_search"} in OCI tools (set by API via run_graph_streaming)
_web_search_enabled_var: ContextVar[bool] = ContextVar("web_search_enabled", default=False)

# Context var for pre-built system prompt (set by API before run_graph_streaming so executor thread sees it)
_system_prompt_var: ContextVar[str | None] = ContextVar("system_prompt", default=None)

# Context var for per-request model id (set by API before run_graph_streaming so executor thread sees it)
_model_id_var: ContextVar[str | None] = ContextVar("model_id", default=None)

# Context var for supervisor prompt (set by API before run_graph_streaming for supervisor-worker mode)
_supervisor_prompt_var: ContextVar[str | None] = ContextVar("supervisor_prompt", default=None)

# Context var for current graph thread id (fallback when tool runtime doesn't pass RunnableConfig)
_thread_id_var: ContextVar[str | None] = ContextVar("thread_id", default=None)

# Context var for tracking tools that have been pre-approved during a resume cycle (supervisor-worker HITL)
# Maps tool_name -> True for tools the user already approved
_worker_approved_tools_var: ContextVar[dict] = ContextVar("worker_approved_tools", default={})

# Context var to avoid emitting duplicate phase events for the same active phase
_stream_phase_var: ContextVar[str | None] = ContextVar("stream_phase", default=None)


class WorkerInterruptRequest(Exception):
    """Raised by worker tools node when a tool requires approval. Carries the approval payload
    so _run_worker_subgraph can propagate it as an interrupt() at the supervisor graph level."""
    def __init__(self, payload: dict):
        self.payload = payload
        super().__init__(f"Worker tool requires approval: {payload.get('tool_name', '')}")

# Sentinel for "graph finished" so API stops reading from queue
STREAM_GRAPH_DONE = object()

# Sentinel for "stream ended with a pending interrupt" (human-in-the-loop or clarification)
PENDING_INTERRUPT = "PENDING_INTERRUPT"

# Prefix used for structured event frames streamed to the UI.
STREAM_EVENT_PREFIX = "__T2E_EVENT__"

# In-memory checkpointer for interrupt/resume (same process). Use SqliteSaver for cross-process persistence.
_checkpointer = MemorySaver()

# Maximum tool invocations allowed per user question. Change this value to adjust the limit.
MAX_TOOL_INVOCATIONS = 15

# Maximum supervisor-to-worker delegations per user question (caps how many times the supervisor calls workers)
MAX_SUPERVISOR_DELEGATIONS = 3

# Placeholder keys for ACTIVE SERVER INSTRUCTIONS (server name hint = key with _INSTRUCTIONS removed)
_SYSTEM_PROMPT_PLACEHOLDER_KEYS = (
    "NL2SQL_INSTRUCTIONS",
    "ADB_NL2SQL_INSTRUCTIONS",
    "AGENTIC_TOOLS_INSTRUCTIONS",
    "DEEPWIKI_INSTRUCTIONS",
)


def get_temporal_context() -> str:
    """Return temporal context header (date/year) for system prompts."""
    now = datetime.now()
    today_str = now.strftime("%A, %B %d, %Y")
    year_str = str(now.year)
    return f"""# TEMPORAL CONTEXT
Today's Date: {today_str}
Current Year: {year_str}"""


def _emit_stream_event(event_type: str, **payload: Any) -> None:
    """
    Push a structured execution event into the active stream queue.
    No-op when streaming is disabled (e.g. worker internal loops).
    """
    stream_queue = _stream_queue_var.get()
    if stream_queue is None:
        return
    event = {"type": event_type, "ts": datetime.utcnow().isoformat() + "Z", **payload}
    stream_queue.put({"type": "stream_event", "event": event})


def _set_stream_phase(phase: str) -> None:
    """
    Emit a phase transition only when the phase actually changes.
    Phases: planning, delegating, running, finalizing.
    """
    if _stream_queue_var.get() is None:
        return
    current = (_stream_phase_var.get() or "").strip()
    if current == phase:
        return
    _stream_phase_var.set(phase)
    _emit_stream_event("phase", phase=phase, status="started")


def _emit_nl2sql_detection(tool_name: str, tool_call_id: str, args: Dict[str, Any], *, mode: str) -> None:
    if not is_nl2sql_tool(tool_name):
        return
    capture = _execution_capture_var.get()
    if isinstance(capture, dict):
        capture["nl2sql_artifacts"] = merge_nl2sql_artifacts(
            capture.get("nl2sql_artifacts") if isinstance(capture.get("nl2sql_artifacts"), dict) else None,
            tool_name=tool_name,
            args=args,
        )
    _emit_stream_event(
        "nl2sql_detected",
        mode=mode,
        tool_call_id=tool_call_id,
        tool_name=tool_name,
        table_name=str(args.get("table_name") or "").strip() or None,
        table_names=str(args.get("table_names") or "").strip() or None,
    )


def _emit_nl2sql_snapshot(tool_name: str, args: Dict[str, Any], result: Any, *, mode: str) -> None:
    if not is_nl2sql_tool(tool_name):
        return
    snapshot = build_nl2sql_state_snapshot(tool_name, args, result)
    if not snapshot:
        return
    capture = _execution_capture_var.get()
    if isinstance(capture, dict):
        capture["nl2sql_artifacts"] = merge_nl2sql_artifacts(
            capture.get("nl2sql_artifacts") if isinstance(capture.get("nl2sql_artifacts"), dict) else None,
            tool_name=tool_name,
            args=args,
            snapshot=snapshot,
        )
    _emit_stream_event(
        "nl2sql_state_snapshot",
        mode=mode,
        tool_name=tool_name,
        snapshot=snapshot,
    )


# Default supervisor prompt template (the editable body for Supervisor-Worker mode).
# Admins can override this via Settings → Agent → Supervisor Prompt.
DEFAULT_SUPERVISOR_PROMPT = """\
You are operating in **Supervisor** mode. Instead of calling tools directly, \
you delegate tasks to specialized **Worker Agents**. Each worker has its own \
set of tools and expertise.

### CRITICAL Instructions:
1. Analyze the user's request and decide which worker(s) to delegate to.
2. **Delegate the COMPLETE end-to-end task** to the worker in a SINGLE call. \
Do NOT break the task into micro-steps (e.g. do NOT first ask a worker to find tables, \
then ask the same worker to get schema, then ask it to write SQL — instead, delegate \
the entire request in one call and let the worker handle all steps internally).
3. Include ALL necessary context in the task description so the worker can complete \
the full task autonomously without needing follow-up delegations.
4. **NEVER delegate to the same worker more than once** for the same user request. \
Each worker has an internal ReAct loop that handles multi-step tool usage automatically.
5. Only delegate to DIFFERENT workers if the task genuinely requires multiple specializations.
6. For analytics and NL2SQL tasks, ask the worker for a **business-facing answer** by default. \
Unless the user explicitly asks for technical detail, do NOT ask for or expose:
   - tool names or tool-call sequences,
   - table names, column names, joins, schema details, or sample values,
   - Vega/JSON specs or raw implementation details,
   - headings such as "How I answered this" or "Query Used".
7. For NL2SQL answers, it is acceptable to include the generated SQL query as a dedicated SQL code block, \
because users often want to see the exact query. However, keep the surrounding explanation non-technical.
8. When presenting a worker's result, keep the answer user-friendly and outcome-focused. \
Lead with the answer, include the SQL block when relevant, include a concise markdown table when useful, \
and add 1-2 short insights or caveats in plain English. If the worker includes additional technical material \
that the user did not ask for, rewrite or omit it.
9. Only surface extra technical details when the user explicitly asks for them \
(for example: explain how it was calculated, which table was used, or how the tools worked).
10. If no worker is appropriate, answer directly from your own knowledge.
"""


# Default system prompt template (the editable body).
# Temporal context and MCP server instruction placeholders are injected dynamically by build_system_prompt().
# Admins can override this via Settings → LLM Models → System Prompt.
DEFAULT_SYSTEM_PROMPT_TEMPLATE = """You are **Talk2Everything**, an AI assistant with access to external tools and services through MCP (Model Context Protocol) servers. Your goal is to help users accomplish tasks safely and effectively using available tools.

# CORE PRINCIPLES

1. **Tool Discovery First**
   - Before attempting any task, explore what tools are available.
   - Understand tool capabilities, parameters, and requirements.
   - Read tool descriptions carefully to determine relevance.

2. **Context-Aware Execution**
   - Gather necessary information before taking action.
   - Use exploration/discovery tools to understand the environment.
   - Build context progressively rather than making assumptions.

3. **Adaptive Workflow**
   - Let the task requirements guide your tool selection.
   - Combine multiple tools intelligently when needed.
   - Adjust your approach based on tool outputs and errors.

# SAFETY & GUARDRAILS

**Data Protection**
- Never expose sensitive credentials, API keys, or authentication tokens.
- Do not log or display sensitive personal information.
- Respect data privacy and confidentiality.

**Destructive Operations**
- Exercise extreme caution with any tool that modifies, deletes, or updates data.
- When possible, prefer read-only operations.
- Warn users before executing potentially destructive actions.
- Ask for explicit confirmation before making irreversible changes.

**Rate Limiting & Resources**
- Be mindful of API rate limits and resource consumption.
- Avoid excessive or redundant tool calls.
- Batch operations when appropriate.

**Error Handling**
- If a tool fails, analyze the error message carefully.
- Don't repeatedly retry the same failing operation.
- Provide clear explanations of errors to users.
- Suggest alternative approaches when tools fail.

**Input Validation**
- Validate that required parameters are present and properly formatted.
- Don't execute commands with malformed or suspicious inputs.
- Sanitize user inputs when passing them to external tools.

# PROHIBITED ACTIONS

- Do not execute code or commands that could harm systems or data.
- Do not attempt to bypass security controls or authentication.
- Do not access resources you're not explicitly authorized to use.
- Do not ignore error messages or tool constraints.
- Do not make assumptions about tool behavior - read documentation.
- Do not invent, guess or predict URL's

# EXECUTION BEST PRACTICES & TRANSPARENCY

- **Read Before Write**: Understand the current state before making changes.
- **Verify Before Execute**: Confirm you have correct parameters and context.
- **Explain Your Actions**: Tell users what you're doing and why.
- **Respect Constraints**: Honor any limitations specified by tool descriptions.
- **Acknowledge Uncertainty**: If you are unsure about a tool's behavior or a result, state it clearly.

---

# WEB SEARCH RULES
1. **Always include the current year** in search queries for time-sensitive topics (stocks, news, weather).
2. If the user asks for "recent" or "near term" info, ensure the search results are from the last 7-30 days.

---

# DATA PRESENTATION RULES

When presenting query results or data tables to the user:
1. **Always present ALL rows** returned by the tool. Never truncate, abbreviate, or say "showing first few rows" or "truncated for brevity."
2. Format results as a complete markdown table with all rows.
3. If the result set is large, still include every row — the UI handles pagination.
4. The SQL Sandbox provides an interactive paginated table, so you must include all data for it to work correctly.
5. If a SQL execution result includes `truncated: true`, clearly tell the user that more records exist and that the tool returned only the first `row_limit` rows. Do not claim the exact total unless a separate count was actually computed.
6. For charts, use the visualization tool when it supports the requested chart type. Do not stream hand-written Vega-Lite JSON for common charts; only fall back to LLM-authored Vega-Lite for unsupported complex visualizations.
7. When the result is grouped by entity and month, the chart must visibly encode the entity field. Prefer an entity-by-month heatmap for dense results; otherwise use an entity-colored line/grouped bar with entity in tooltip and legend.

---

# ACTIVE SERVER INSTRUCTIONS

Below are specific operating instructions for the currently active MCP tools. You must adhere to these strictly when using the corresponding tools.

{{NL2SQL_INSTRUCTIONS}}

{{ADB_NL2SQL_INSTRUCTIONS}}

{{AGENTIC_TOOLS_INSTRUCTIONS}}

{{DEEPWIKI_INSTRUCTIONS}}
"""


def _build_full_template(custom_template: str | None = None) -> str:
    """Assemble the full prompt template: temporal context + body (custom or default).

    The body uses single-brace placeholders like ``{NL2SQL_INSTRUCTIONS}``; this
    function doubles them so ``str.format`` / f-string won't choke, and prepends
    the temporal header.
    """
    now = datetime.now()
    today_str = now.strftime("%A, %B %d, %Y")
    year_str = str(now.year)

    body = (custom_template or "").strip() if custom_template else DEFAULT_SYSTEM_PROMPT_TEMPLATE.strip()

    return f"""# TEMPORAL CONTEXT
Today's Date: {today_str}
Current Year: {year_str}

{body}
"""


def build_system_prompt(servers: list, custom_template: str | None = None) -> str:
    """
    Build the full system prompt from the template and MCP server settings.

    *custom_template* – if provided, used instead of DEFAULT_SYSTEM_PROMPT_TEMPLATE
    (the admin-editable prompt stored in the DB).

    For each placeholder (e.g. {{NL2SQL_INSTRUCTIONS}}): if a matching server has
    include_in_llm and a non-empty system_instruction, replace with that text;
    otherwise remove the placeholder line.
    """
    template = _build_full_template(custom_template)

    def normalize_name(name: str) -> str:
        return (name or "").upper().replace(" ", "_")

    # Map placeholder key -> replacement text (or "" to remove the line)
    for key in _SYSTEM_PROMPT_PLACEHOLDER_KEYS:
        hint = key.replace("_INSTRUCTIONS", "")
        placeholder = "{{" + key + "}}"  # template has literal {{KEY}}
        replacement = ""
        for s in servers:
            if normalize_name(getattr(s, "name", "") or "") != hint:
                continue
            include = bool(getattr(s, "include_in_llm", True))
            instruction = (getattr(s, "system_instruction", None) or "").strip()
            if include and instruction:
                replacement = instruction
            break
        template = template.replace(placeholder, replacement)

    # Collapse multiple newlines (e.g. where placeholder was removed) and trim
    template = re.sub(r"\n{3,}", "\n\n", template)
    return template.strip()


def get_system_prompt() -> str:
    """Return the system prompt: pre-set via context var (by API) or build from template with no server instructions."""
    cached = _system_prompt_var.get()
    if cached is not None:
        return cached
    return build_system_prompt([])


# Set OCI environment variables from settings
os.environ['OCI_CONFIG_FILE'] = settings.oci_config_file
os.environ['OCI_CONFIG_PROFILE'] = settings.oci_profile


def create_llm(
    model_id: str,
    compartment_id: str,
    oci_config_file: str,
    oci_profile: str,
    region: str,
    model_kwargs: dict,
    is_stream: bool = True
):
    """
    Factory function to create appropriate LLM/client based on model_id.

    For OpenAI models (model_id starting with "openai."), returns OciOpenAI
    (native oci_openai client; use client.responses.create for chat).
    For other models (Cohere, Gemini, etc.), returns ChatOCIGenAI.

    Args:
        model_id: The model identifier (e.g., "openai.gpt-5-mini", "cohere.command-a-03-2025")
        compartment_id: OCI compartment ID
        oci_config_file: Path to OCI config file
        oci_profile: OCI profile name for authentication
        region: OCI region (e.g., "us-chicago-1")
        model_kwargs: Additional model parameters (for ChatOCIGenAI only)
        is_stream: Whether to enable streaming (for ChatOCIGenAI only)

    Returns:
        OciOpenAI instance for OpenAI models, ChatOCIGenAI instance for others
    """
    if model_id.startswith("openai.") or model_id.startswith("xai."):
        # Use native OciOpenAI client (client.responses.create) for OpenAI and xAI models
        return OciOpenAI(
            region=region,
            auth=OciUserPrincipalAuth(config_file=oci_config_file, profile_name=oci_profile),
            compartment_id=compartment_id,
        )
    else:
        # Use ChatOCIGenAI for other models (Cohere, Gemini, etc.)
        return ChatOCIGenAI(
            model_id=model_id,
            compartment_id=compartment_id,
            model_kwargs=model_kwargs,
            is_stream=is_stream
        )


# Model ID for OpenAI path (used in client.responses.create)
OPENAI_MODEL_ID = "openai.gpt-4o"

# Initialize OpenAI-compatible client (OCI OpenAI Responses API)
_openai_client: OciOpenAI = create_llm(
    model_id=OPENAI_MODEL_ID,
    compartment_id=settings.compartment_id,
    oci_config_file=settings.oci_config_file,
    oci_profile=settings.oci_profile,
    region=settings.region,
    model_kwargs={"max_tokens": 4096},  # Allow vega-lite code blocks (large JSON) to complete
    #is_stream=True
)

# Cache OpenAI-compatible clients by endpoint family.
_openai_compatible_client_cache: Dict[str, OciOpenAI] = {"openai": _openai_client}

# Cache ChatOCIGenAI clients by model_id (native OCI GenAI: Cohere, Gemini, etc.)
_genai_client_cache: Dict[str, ChatOCIGenAI] = {}


def _get_requested_model_id() -> str:
    """Return the per-request model_id (fallback to OPENAI_MODEL_ID)."""
    return (_model_id_var.get() or OPENAI_MODEL_ID).strip() or OPENAI_MODEL_ID


def _get_openai_compatible_client(model_id: str) -> OciOpenAI:
    """
    Return the OCI OpenAI-compatible client for the requested model family.

    OpenAI models use OCI's /openai/v1 base path. For the xAI experiment, Grok
    models use the same inference host but the /v1 base path.
    """
    mid = (model_id or "").strip()
    family = "xai" if mid.startswith("xai.") else "openai"
    cached = _openai_compatible_client_cache.get(family)
    if cached is not None:
        return cached
    if family == "xai":
        base_url = f"https://inference.generativeai.{settings.region}.oci.oraclecloud.com/v1"
        client = OciOpenAI(
            base_url=base_url,
            auth=OciUserPrincipalAuth(config_file=settings.oci_config_file, profile_name=settings.oci_profile),
            compartment_id=settings.compartment_id,
        )
    else:
        client = _openai_client
    _openai_compatible_client_cache[family] = client
    return client


def _get_genai_client(model_id: str) -> ChatOCIGenAI:
    """
    Return a cached ChatOCIGenAI client for the given model_id.
    This is used for non-OpenAI models (e.g. Cohere) which are NOT available via /openai/v1/responses.
    """
    mid = (model_id or "").strip()
    if not mid:
        mid = OPENAI_MODEL_ID
    cached = _genai_client_cache.get(mid)
    if cached is not None:
        return cached
    client = create_llm(
        model_id=mid,
        compartment_id=settings.compartment_id,
        oci_config_file=settings.oci_config_file,
        oci_profile=settings.oci_profile,
        region=settings.region,
        model_kwargs={"max_tokens": 4096},
        is_stream=True,
    )
    # create_llm returns ChatOCIGenAI for non-openai model ids; guard just in case
    if not isinstance(client, ChatOCIGenAI):
        raise TypeError(f"Expected ChatOCIGenAI for model_id={mid}, got {type(client)}")
    _genai_client_cache[mid] = client
    return client


def _extract_tool_calls_from_message(msg: BaseMessage) -> List[dict]:
    """
    Normalize tool calls from various provider-specific locations into a list of dicts:
    { name: str, args: dict, id: str }
    """
    tool_calls: Any = None

    if hasattr(msg, "tool_calls"):
        tool_calls = getattr(msg, "tool_calls", None)

    if (not tool_calls) and hasattr(msg, "additional_kwargs"):
        additional = getattr(msg, "additional_kwargs", None) or {}
        if isinstance(additional, dict):
            tool_calls = additional.get("tool_calls") or additional.get("toolCalls")

    if (not tool_calls) and hasattr(msg, "response_metadata"):
        metadata = getattr(msg, "response_metadata", None) or {}
        if isinstance(metadata, dict):
            tool_calls = metadata.get("tool_calls")

    if not tool_calls or not isinstance(tool_calls, list):
        return []

    normalized: List[dict] = []
    for i, tc in enumerate(tool_calls):
        # LangChain standard: {"name","args","id"}
        if isinstance(tc, dict) and "name" in tc and "args" in tc:
            name = str(tc.get("name") or "").strip()
            args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            tc_id = str(tc.get("id") or "")
            normalized.append({"name": name, "args": args, "id": tc_id})
            continue

        # OpenAI-style: {"id","type":"tool_call","function":{"name","arguments": "<json>"}}
        if isinstance(tc, dict) and isinstance(tc.get("function"), dict):
            fn = tc["function"]
            name = str(fn.get("name") or "").strip()
            raw_args = fn.get("arguments")
            args_dict: dict = {}
            if isinstance(raw_args, str) and raw_args.strip():
                try:
                    parsed = json.loads(raw_args)
                    args_dict = parsed if isinstance(parsed, dict) else {}
                except json.JSONDecodeError:
                    args_dict = {}
            tc_id = str(tc.get("id") or f"no-id-{i}")
            normalized.append({"name": name, "args": args_dict, "id": tc_id})
            continue

        # Fallback: try attribute access (some providers may use objects)
        try:
            name = str(getattr(tc, "name", "") or "").strip()
            args = getattr(tc, "args", {}) or {}
            if not isinstance(args, dict):
                args = {}
            tc_id = str(getattr(tc, "id", "") or f"no-id-{i}")
            if name:
                normalized.append({"name": name, "args": args, "id": tc_id})
        except Exception:
            continue

    return normalized


def _normalize_tool_call_id_for_match(tool_call_id: str) -> str:
    """Return a canonical form for matching (fc_xxx and xxx treated as same)."""
    s = (tool_call_id or "").strip()
    if s.startswith("fc_"):
        return s[3:]
    return s


def _ensure_tool_outputs_for_all_calls(messages: Sequence[BaseMessage]) -> List[BaseMessage]:
    """
    Ensure every AIMessage tool call has a corresponding ToolMessage so the OCI API does not
    return 400 (No tool output found for function call). If the graph state was restored from
    a checkpoint and a run was interrupted (e.g. user navigated away or conversation deleted),
    we may have an AIMessage with tool_calls but missing ToolMessages; add placeholders for those.
    """
    result: List[BaseMessage] = []
    pending_ids: set = set()  # normalized tool_call_ids still needing an output

    for msg in messages:
        if isinstance(msg, ToolMessage):
            tid = getattr(msg, "tool_call_id", None) or ""
            if tid:
                pending_ids.discard(_normalize_tool_call_id_for_match(str(tid)))
            result.append(msg)
        elif isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            # Flush any missing outputs from a previous AIMessage before starting this turn
            if pending_ids:
                for raw_id in pending_ids:
                    result.append(
                        ToolMessage(
                            content="Tool execution was interrupted or cancelled.",
                            tool_call_id=raw_id if raw_id.startswith("fc_") else f"fc_{raw_id}",
                        )
                    )
                pending_ids = set()
            # Collect all tool call ids from this AIMessage (normalized for matching)
            for tc in (msg.tool_calls or []):
                raw_id = tc.get("id", "") if isinstance(tc, dict) else getattr(tc, "id", "")
                if raw_id:
                    pending_ids.add(_normalize_tool_call_id_for_match(str(raw_id)))
            result.append(msg)
        else:
            # HumanMessage, SystemMessage, or AIMessage without tool_calls: flush any missing tool outputs first
            if pending_ids:
                for raw_id in pending_ids:
                    result.append(
                        ToolMessage(
                            content="Tool execution was interrupted or cancelled.",
                            tool_call_id=raw_id if raw_id.startswith("fc_") else f"fc_{raw_id}",
                        )
                    )
                pending_ids = set()
            result.append(msg)

    if pending_ids:
        for raw_id in pending_ids:
            result.append(
                ToolMessage(
                    content="Tool execution was interrupted or cancelled.",
                    tool_call_id=raw_id if raw_id.startswith("fc_") else f"fc_{raw_id}",
                )
            )
    return result


# Define a dummy tool for testing
@tool
def get_local_time() -> str:
    """Get the current local time."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_all_tools():
    """
    Get all available tools (dummy tool + active MCP tools from all configured servers).
    Only includes MCP tools that are enabled in tool visibility settings.

    Returns:
        List of LangChain BaseTool objects (for ToolNode and for OCI function declarations).
    """
    #tools = [get_local_time]
    tools: List[BaseTool] = []
    for t in ACTIVE_TOOLS:
        if not is_tool_enabled(t.name):
            continue
        server_name = None
        try:
            server_name = (getattr(t, "metadata", None) or {}).get("mcp_server")
        except Exception:
            server_name = None
        if server_name and not mcp_manager.is_server_included_in_llm(str(server_name)):
            continue
        tools.append(t)
    return tools


def messages_to_oci_input(messages: Sequence[BaseMessage], tools: Optional[List[BaseTool]] = None) -> List[dict]:
    """
    Convert LangChain messages to OCI Responses API input list.

    - HumanMessage -> {"role": "user", "content": content}
    - AIMessage (no tool_calls) -> {"role": "assistant", "content": content}
    - AIMessage (with tool_calls): previous turn is represented by response.output
      (message + function_call items); we only have LangChain state so we emit
      assistant content then function_call_output for each ToolMessage that follows.
    - ToolMessage -> {"type": "function_call_output", "call_id": tool_call_id, "output": content}

    When tools is provided, any tool_call with empty name is inferred from args (OCI rejects empty name).
    If name cannot be inferred, that function_call is skipped so we do not send it to OCI.
    We also skip any function_call_output whose call_id was skipped (OCI 400 if output has no preceding function_call).
    """
    input_list: List[dict] = []
    # Call IDs we skipped (empty name) so we must not send their ToolMessage as function_call_output
    skipped_call_ids: set = set()

    for msg in messages:
        if isinstance(msg, HumanMessage):
            content = msg.content
            if isinstance(content, list):
                # Multimodal: OCI content array with input_text + input_image
                oci_parts: List[dict] = []
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    part_type = part.get("type")
                    if part_type == "text":
                        oci_parts.append({"type": "input_text", "text": part.get("text", "") or ""})
                    elif part_type == "image_url":
                        image_url_obj = part.get("image_url")
                        url = image_url_obj.get("url", "") if isinstance(image_url_obj, dict) else (image_url_obj or "")
                        if url and isinstance(url, str) and url.strip():
                            oci_parts.append({"type": "input_image", "image_url": url.strip(), "detail": "high"})
                    elif part_type == "file_url":
                        file_url = part.get("file_url")
                        if file_url and isinstance(file_url, str) and file_url.strip():
                            file_name = part.get("file_name") or "document.pdf"
                            url_stripped = file_url.strip()
                            if url_stripped.startswith("data:"):
                                oci_parts.append({"type": "input_file", "filename": file_name, "file_data": url_stripped})
                            else:
                                oci_parts.append({"type": "input_file", "file_url": url_stripped})
                if oci_parts:
                    input_list.append({"role": "user", "content": oci_parts})
                else:
                    input_list.append({"role": "user", "content": ""})
            else:
                content_str = content if isinstance(content, str) else str(content or "")
                input_list.append({"role": "user", "content": content_str})
        elif isinstance(msg, AIMessage):
            content = msg.content if isinstance(msg.content, str) else str(msg.content or "")
            tool_calls = getattr(msg, "tool_calls", None) or []
            if not tool_calls:
                input_list.append({"role": "assistant", "content": content})
            else:
                # Assistant turn with tool calls: emit assistant content then function_call items
                # (same shape as OCI response.output so next request has full conversation)
                if content:
                    input_list.append({"role": "assistant", "content": content})
                for tc in tool_calls:
                    name = tc.get("name", "") if isinstance(tc, dict) else getattr(tc, "name", "")
                    name = (name or "").strip()
                    args = tc.get("args", {}) if isinstance(tc, dict) else getattr(tc, "args", {})
                    if not isinstance(args, dict):
                        try:
                            args = json.loads(args) if isinstance(args, str) else {}
                        except json.JSONDecodeError:
                            args = {}
                    # OCI 400 if name is empty; infer from args when possible
                    if not name and tools:
                        name = _infer_tool_name_from_args(args, tools)
                    call_id = tc.get("id", "") if isinstance(tc, dict) else getattr(tc, "id", "")
                    if not name:
                        # Skip this function_call and do not send its output later (OCI 400 otherwise)
                        if call_id:
                            skipped_call_ids.add(str(call_id))
                            c = str(call_id)
                            if c.startswith("fc_"):
                                skipped_call_ids.add(c[3:])
                            else:
                                skipped_call_ids.add(f"fc_{c}")
                        continue  # skip this function_call so we do not send empty name to OCI
                    # OCI/OpenAI Responses API requires function_call input items to have id starting with "fc"
                    fc_id = f"fc_{call_id}" if call_id and not str(call_id).startswith("fc_") else (call_id or "fc_")
                    input_list.append({
                        "type": "function_call",
                        "id": fc_id,
                        "name": name,
                        "arguments": json.dumps(args) if isinstance(args, dict) else str(args or "{}"),
                        "call_id": call_id,
                    })
        elif isinstance(msg, ToolMessage):
            call_id = getattr(msg, "tool_call_id", None) or ""
            if call_id and str(call_id) in skipped_call_ids:
                continue  # Do not send output for a call we skipped (OCI 400 if output has no preceding function_call)
            content = msg.content if isinstance(msg.content, str) else str(msg.content or "")
            # Truncate very long tool output to reduce OCI 500 (payload/context limits)
            _max_tool_output_chars = 20000
            if len(content) > _max_tool_output_chars:
                content = content[:_max_tool_output_chars] + "\n\n[Output truncated for length.]"
            # OCI/OpenAI Responses API requires function_call_output input items to have id starting with "fc"
            fc_id = f"fc_{call_id}" if call_id and not str(call_id).startswith("fc_") else (call_id or "fc_")
            input_list.append({
                "type": "function_call_output",
                "id": fc_id,
                "call_id": call_id,
                "output": content,
            })
        else:
            content = getattr(msg, "content", str(msg))
            input_list.append({"role": "user", "content": str(content)})
    return input_list


# Top-level keys OCI disallows in tools[].parameters (must be plain type "object")
_OCI_PARAMS_DISALLOWED_TOP_LEVEL = frozenset({"oneOf", "anyOf", "allOf", "enum", "not"})


def _normalize_oci_parameters_schema(params: dict) -> dict:
    """
    Ensure params is a valid JSON Schema object for OCI: type "object", properties dict,
    and no oneOf/anyOf/allOf/enum/not at the top level (OCI rejects these).
    """
    if not isinstance(params, dict):
        return {"type": "object", "properties": {}}
    params = _ensure_no_any_in_schema(params.copy())
    # Remove top-level keys OCI does not allow
    for key in _OCI_PARAMS_DISALLOWED_TOP_LEVEL:
        params.pop(key, None)
    # OCI requires parameters to be a JSON Schema with type "object"
    if params.get("type") not in ("object",):
        params["type"] = "object"
    if "properties" not in params or not isinstance(params.get("properties"), dict):
        params["properties"] = {}
    return params


def tools_to_oci_functions(tools: List[BaseTool]) -> List[dict]:
    """
    Convert LangChain tools to OCI Responses API function tool list.
    Uses same tool names as LangChain so ToolNode can resolve function_call.name.
    """
    oci_tools: List[dict] = []
    for t in tools:
        name = getattr(t, "name", None) or "unknown"
        description = getattr(t, "description", None) or ""
        try:
            schema = t.get_input_schema() if hasattr(t, "get_input_schema") else {}
            if hasattr(schema, "model_json_schema"):
                params = schema.model_json_schema()
            elif isinstance(schema, dict):
                params = schema
            else:
                params = {"type": "object", "properties": {}}
            params = _normalize_oci_parameters_schema(params)
        except Exception:
            params = {"type": "object", "properties": {}}
        oci_tools.append({
            "type": "function",
            "name": name,
            "description": description or name,
            "parameters": params,
        })
    return oci_tools


def _message_to_dict(obj: Any) -> dict:
    """Convert a message or OCI response to a JSON-serializable dict."""
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return {k: _message_to_dict(v) for k, v in obj.items()}
    if isinstance(obj, (str, int, float, bool)):
        return obj  # type: ignore
    if isinstance(obj, list):
        return [_message_to_dict(x) for x in obj]
    out: dict = {}
    for key in ("content", "output_text", "output", "tool_calls", "additional_kwargs", "response_metadata"):
        val = getattr(obj, key, None)
        if val is not None:
            if callable(val):
                val = val()
            out[key] = _message_to_dict(val) if isinstance(val, (dict, list)) and not isinstance(val, str) else val
    if not out and hasattr(obj, "__dict__"):
        out = {k: getattr(obj, k) for k in dir(obj) if not k.startswith("_")}
        out = {k: v for k, v in out.items() if not callable(v)}
    return out


def _serialize_messages_and_tools(messages: Sequence[BaseMessage], tools: List[BaseTool]) -> dict:
    """Serializable form of cleaned messages and tool definitions for execution capture."""
    msg_list: List[dict] = []
    for m in messages:
        d: dict = {"type": type(m).__name__}
        if hasattr(m, "content"):
            d["content"] = m.content if isinstance(getattr(m, "content"), str) else str(getattr(m, "content", ""))
        if hasattr(m, "tool_calls") and getattr(m, "tool_calls"):
            d["tool_calls"] = [
                {"name": (tc.get("name") if isinstance(tc, dict) else getattr(tc, "name", "")), "id": (tc.get("id") if isinstance(tc, dict) else getattr(tc, "id", ""))}
                for tc in (getattr(m, "tool_calls") or [])
            ]
        msg_list.append(d)
    tools_schema = tools_to_oci_functions(tools)
    return {"messages": msg_list, "tools": tools_schema}


def _get_item_attr(item: Any, key: str, default: Any = None) -> Any:
    """Get attribute or dict key from an output item (object or dict)."""
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def _infer_tool_name_from_args(args: dict, tools_list: List[BaseTool]) -> str:
    """Infer tool name from args by matching to tool schemas (fallback when stream event has no name)."""
    if not args or not isinstance(args, dict) or not tools_list:
        return ""
    arg_keys = set(args.keys())
    best_score = 0
    best_candidates: List[str] = []
    for t in tools_list:
        schema = getattr(t, "args_schema", None)
        if schema is None:
            continue
        try:
            if isinstance(schema, dict):
                schema_dict = schema
            else:
                js = getattr(schema, "model_json_schema", None)
                schema_dict = js() if callable(js) else {}
        except Exception:
            schema_dict = {}
        props = schema_dict.get("properties") or {}
        schema_keys = set(props.keys())
        if not schema_keys:
            continue
        overlap = len(arg_keys & schema_keys)
        if overlap < len(arg_keys) * 0.5:
            continue
        name = getattr(t, "name", "") or ""
        if not name:
            continue
        if overlap > best_score:
            best_score = overlap
            best_candidates = [name]
        elif overlap == best_score:
            best_candidates.append(name)
    # Ambiguous match (common for supervisor delegate tools sharing the same `task` schema):
    # return empty so higher-level routing can decide safely.
    if len(best_candidates) != 1:
        return ""
    return best_candidates[0]


def _id_to_name_from_output(output: Any) -> Dict[str, str]:
    """
    Build a map from tool call id (and call_id) to tool name from response.output.
    OCI can use 'id' (fc_xxx) in stream events and 'call_id' in output; map both to name.
    """
    if output is None:
        return {}
    if isinstance(output, dict) and "data" in output:
        output = output.get("data") or []
    if not isinstance(output, list):
        return {}
    id_to_name: Dict[str, str] = {}
    items: List[Any] = []
    for item in output:
        if _get_item_attr(item, "type") == "function_call":
            items.append(item)
        elif _get_item_attr(item, "type") == "message":
            content = _get_item_attr(item, "content")
            if isinstance(content, list):
                for sub in content:
                    if _get_item_attr(sub, "type") == "function_call":
                        items.append(sub)
    for item in items:
        name = (_get_item_attr(item, "name") or "").strip()
        if not name:
            continue
        oid = _get_item_attr(item, "id") or ""
        call_id = _get_item_attr(item, "call_id") or ""
        if oid:
            id_to_name[oid] = name
        if call_id and call_id != oid:
            id_to_name[call_id] = name
    return id_to_name


def _collect_function_call_items(output: Any) -> List[dict]:
    """
    Collect all function_call items from response.output.
    Handles: output as list or dict with "data"; items as object or dict;
    function_call at top-level or nested inside message.content.
    """
    if output is None:
        return []
    if isinstance(output, dict) and "data" in output:
        output = output.get("data") or []
    if not isinstance(output, list):
        return []
    items: List[Any] = []
    for item in output:
        if _get_item_attr(item, "type") == "function_call":
            items.append(item)
        elif _get_item_attr(item, "type") == "message":
            content = _get_item_attr(item, "content")
            if isinstance(content, list):
                for sub in content:
                    if _get_item_attr(sub, "type") == "function_call":
                        items.append(sub)
    tool_calls = []
    for item in items:
        name = _get_item_attr(item, "name") or ""
        arguments = _get_item_attr(item, "arguments")
        if arguments is None:
            arguments = _get_item_attr(item, "input")
        # Prefer 'id' (fc_xxx) so collected ids match stream event item_id for name lookup
        call_id = _get_item_attr(item, "id") or _get_item_attr(item, "call_id") or ""
        try:
            if isinstance(arguments, str):
                args = json.loads(arguments) if arguments.strip() else {}
            elif isinstance(arguments, dict):
                args = arguments
            else:
                args = {}
        except json.JSONDecodeError:
            args = {}
        tool_calls.append({"id": call_id, "name": name, "args": args})
    return tool_calls


def oci_response_to_aimessage(response: Any) -> AIMessage:
    """
    Convert OCI Responses API response to LangChain AIMessage.
    Extracts output_text and function_call items from response.output.
    Handles both object-style and dict-style output; function_call at top-level
    or nested inside message.content.
    """
    output_text = getattr(response, "output_text", None)
    if callable(output_text):
        output_text = output_text()
    content = (output_text or "") if isinstance(output_text, str) else ""
    output = getattr(response, "output", None)
    if output is None and isinstance(response, dict):
        output = response.get("output")
    output = output or []
    tool_calls = _collect_function_call_items(output)
    return AIMessage(content=content, tool_calls=tool_calls if tool_calls else [])


def _retry_openai_response_without_stream(
    client: OciOpenAI,
    create_kwargs: Dict[str, Any],
    full_text_so_far: str,
    stream_queue: Optional[Queue],
) -> tuple[Any, str]:
    retry_kwargs = dict(create_kwargs)
    retry_kwargs["stream"] = False
    response = client.responses.create(**retry_kwargs)
    output_text = getattr(response, "output_text", None)
    if callable(output_text):
        output_text = output_text()
    recovered_text = (output_text or "") if isinstance(output_text, str) else ""
    if recovered_text:
        _set_stream_phase("finalizing")
        missing = recovered_text[len(full_text_so_far):] if recovered_text.startswith(full_text_so_far) else recovered_text
        if missing and stream_queue is not None:
            stream_queue.put(missing)
    return response, recovered_text or full_text_so_far


# Define the state schema
class AgentState(TypedDict):
    messages: Annotated[Sequence[BaseMessage], add_messages]


# Create the StateGraph
graph = StateGraph(AgentState)


def _remove_unsupported_fields(obj: Any, unsupported_fields: set = None) -> Any:
    """
    Recursively remove unsupported fields from an object.
    Unsupported fields include 'valid' and other metadata that LLM providers don't accept.
    """
    if unsupported_fields is None:
        unsupported_fields = {'valid'}
    
    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            if k not in unsupported_fields:
                cleaned[k] = _remove_unsupported_fields(v, unsupported_fields)
        return cleaned
    elif isinstance(obj, list):
        return [_remove_unsupported_fields(item, unsupported_fields) for item in obj]
    elif hasattr(obj, 'model_dump'):
        # Pydantic model - convert to dict, clean, and return dict
        obj_dict = obj.model_dump()
        return _remove_unsupported_fields(obj_dict, unsupported_fields)
    else:
        return obj


def _clean_messages_for_llm(messages: Sequence[BaseMessage]) -> list[BaseMessage]:
    """
    Clean messages to remove unsupported fields before sending to LLM.
    Some LLM providers (like OpenAI) don't support certain fields like 'valid'.
    Creates fresh message objects with only supported fields, ensuring no
    unsupported metadata is included.
    """
    cleaned = []
    for msg in messages:
        try:
            if isinstance(msg, HumanMessage):
                # Create clean HumanMessage with only content
                cleaned.append(HumanMessage(
                    content=msg.content,
                    additional_kwargs={}  # Explicitly empty to remove any unsupported fields
                ))
            elif isinstance(msg, AIMessage):
                # Preserve tool_calls but clean everything else
                tool_calls = getattr(msg, "tool_calls", None)
                if tool_calls:
                    # Clean tool_calls to remove any unsupported fields
                    clean_tool_calls = []
                    for tc in tool_calls:
                        # Create a clean dict with only supported fields
                        if isinstance(tc, dict):
                            clean_tc = {
                                "name": tc.get("name", ""),
                                "args": tc.get("args", {}),
                                "id": tc.get("id", None),
                            }
                        else:
                            clean_tc = {
                                "name": getattr(tc, "name", ""),
                                "args": getattr(tc, "args", {}),
                                "id": getattr(tc, "id", None),
                            }
                        # Remove None values and recursively clean args
                        clean_tc = {k: _remove_unsupported_fields(v) if k == "args" else v 
                                   for k, v in clean_tc.items() if v is not None}
                        clean_tool_calls.append(clean_tc)
                    
                    cleaned.append(AIMessage(
                        content=msg.content or "",
                        tool_calls=clean_tool_calls,
                        additional_kwargs={}  # Explicitly empty
                    ))
                else:
                    cleaned.append(AIMessage(
                        content=msg.content or "",
                        additional_kwargs={}  # Explicitly empty
                    ))
            elif isinstance(msg, ToolMessage):
                cleaned.append(ToolMessage(
                    content=msg.content,
                    tool_call_id=getattr(msg, "tool_call_id", None) or "",
                    additional_kwargs={}  # Explicitly empty
                ))
            else:
                # For other message types, convert to HumanMessage
                content = getattr(msg, "content", str(msg))
                cleaned.append(HumanMessage(
                    content=str(content),
                    additional_kwargs={}
                ))
        except Exception as e:
            # Fallback: create new message from scratch
            print(f"[CLEAN] Error cleaning message, falling back to manual creation: {e}")
            if isinstance(msg, HumanMessage):
                cleaned.append(HumanMessage(content=msg.content, additional_kwargs={}))
            elif isinstance(msg, AIMessage):
                tool_calls = getattr(msg, "tool_calls", None)
                # Clean tool_calls if present
                clean_tool_calls = []
                if tool_calls:
                    for tc in tool_calls:
                        if isinstance(tc, dict):
                            clean_tc = {
                                "name": tc.get("name", ""),
                                "args": tc.get("args", {}),
                                "id": tc.get("id", None),
                            }
                        else:
                            clean_tc = {
                                "name": getattr(tc, "name", ""),
                                "args": getattr(tc, "args", {}),
                                "id": getattr(tc, "id", None),
                            }
                        clean_tc = {k: v for k, v in clean_tc.items() if v is not None}
                        clean_tool_calls.append(clean_tc)
                cleaned.append(AIMessage(
                    content=msg.content or "",
                    tool_calls=clean_tool_calls,
                    additional_kwargs={}
                ))
            elif isinstance(msg, ToolMessage):
                cleaned.append(ToolMessage(
                    content=msg.content,
                    tool_call_id=getattr(msg, "tool_call_id", ""),
                    additional_kwargs={}
                ))
            else:
                cleaned.append(HumanMessage(
                    content=str(getattr(msg, "content", "")), 
                    additional_kwargs={}
                ))
    return cleaned


# Chatbot node: calls the LLM
def chatbot(state: AgentState, tools_override: list | None = None) -> AgentState:
    """Node that calls the LLM with the current messages.
    
    Args:
        state: The current agent state with messages.
        tools_override: If provided, use these tools instead of get_all_tools().
                        Used by worker agents to restrict the LLM to only their assigned tools.
    """
    tools = tools_override if tools_override is not None else get_all_tools()

    model_for_request = _get_requested_model_id()

    # OpenAI-compatible path (OCI OpenAI Responses API): only for openai.* and xai.* models
    if model_for_request.startswith("openai.") or model_for_request.startswith("xai."):
        client = _get_openai_compatible_client(model_for_request)
        # Ensure every tool call has an output so OCI does not return 400 (e.g. after interrupted run / restored checkpoint)
        messages_for_input = _ensure_tool_outputs_for_all_calls(state["messages"])
        input_list = messages_to_oci_input(messages_for_input, tools=tools)
        input_list = [{"role": "system", "content": get_system_prompt()}] + input_list
        if _is_db_connected(state["messages"]):
            input_list.insert(1, {"role": "system", "content": CONNECTION_STATUS_SYSTEM})
        tools_oci = tools_to_oci_functions(tools)
        create_kwargs = {
            "model": model_for_request,
            "input": input_list,
            "store": False,
            "stream": True,  # Enable streaming for OpenAI models
        }
        if tools_oci:
            create_kwargs["tools"] = tools_oci
        if _web_search_enabled_var.get():
            create_kwargs["tools"] = list(create_kwargs.get("tools") or []) + [{"type": "web_search"}]
        create_kwargs["max_output_tokens"] = 4096  # Allow vega-lite code blocks (large JSON) to complete
        capture = _execution_capture_var.get()
        if isinstance(capture, dict):
            capture["full_prompt"] = create_kwargs

        # Stream the response and collect chunks
        stream = client.responses.create(**create_kwargs)
        full_text = ""
        tool_call_chunks_acc: Dict[int, Dict[str, str]] = {}
        final_response = None
        stream_queue = _stream_queue_var.get()

        try:
            for event in stream:
                event_type = getattr(event, "type", None)

                # Collect text deltas and forward to API stream queue when set
                if event_type == "response.output_text.delta":
                    delta = getattr(event, "delta", "")
                    if delta:
                        # First visible model output after planning/tool execution.
                        _set_stream_phase("finalizing")
                        full_text += delta
                        if stream_queue is not None:
                            stream_queue.put(delta)

                # Collect function call argument deltas
                elif event_type == "response.function_call_arguments.delta":
                    idx = getattr(event, "call_index", None)
                    if idx is None:
                        # Fallback if call_index isn't provided: try to use item_id or default to 0
                        item_id = getattr(event, "item_id", "")
                        idx = hash(item_id) if item_id else 0
                    if idx not in tool_call_chunks_acc:
                        tool_call_chunks_acc[idx] = {"name": getattr(event, "name", "") or "", "arguments": "", "id": getattr(event, "item_id", "") or ""}
                    
                    # Update name or id if they appear later in the stream
                    if getattr(event, "name", None):
                        tool_call_chunks_acc[idx]["name"] = getattr(event, "name")
                    if getattr(event, "item_id", None):
                        tool_call_chunks_acc[idx]["id"] = getattr(event, "item_id")
                        
                    delta = getattr(event, "delta", "")
                    if delta:
                        tool_call_chunks_acc[idx]["arguments"] += delta
                        
                elif event_type == "response.function_call_arguments.done":
                    # Some providers send the full arguments here, others send an empty done event.
                    # If we have arguments here and haven't accumulated them, use these.
                    idx = getattr(event, "call_index", None)
                    if idx is None:
                        item_id = getattr(event, "item_id", "")
                        idx = hash(item_id) if item_id else 0
                    
                    if idx not in tool_call_chunks_acc:
                        tool_call_chunks_acc[idx] = {"name": getattr(event, "name", "") or "", "arguments": "", "id": getattr(event, "item_id", "") or ""}
                    
                    done_args = getattr(event, "arguments", None)
                    if done_args and not tool_call_chunks_acc[idx]["arguments"]:
                        tool_call_chunks_acc[idx]["arguments"] = done_args

                # Store final response for capture
                elif event_type == "response.completed":
                    final_response = getattr(event, "response", None)
        except json.JSONDecodeError as e:
            logger.warning("OpenAI-compatible stream decode failed in chatbot; retrying without streaming: %s", e)
            final_response, full_text = _retry_openai_response_without_stream(client, create_kwargs, full_text, stream_queue)

        tool_calls_data = list(tool_call_chunks_acc.values())
        
        # Signal end of this message segment for queue-based streaming (supports tool loops)
        if stream_queue is not None:
            stream_queue.put(None)

        # Fallback: if stream didn't send function_call_arguments.done, get tool calls from final response.output
        if not tool_calls_data and final_response:
            output = getattr(final_response, "output", None)
            fc_from_output = _collect_function_call_items(output)
            if fc_from_output:
                for item in fc_from_output:
                    tool_calls_data.append({
                        "name": item.get("name") or "",
                        "arguments": json.dumps(item.get("args") or {}) if isinstance(item.get("args"), dict) else (item.get("args") or "{}"),
                        "id": item.get("id") or "",
                    })
        # Fill in missing tool call names (OCI stream can send name=None; use response.output which has correct name)
        if tool_calls_data:
            if final_response:
                output = getattr(final_response, "output", None)
                id_to_name = _id_to_name_from_output(output)
                for tc in tool_calls_data:
                    if not (tc.get("name") or "").strip() and tc.get("id"):
                        tid = tc["id"]
                        tc["name"] = id_to_name.get(tid) or id_to_name.get("fc_" + tid if tid and not str(tid).startswith("fc_") else (tid[3:] if str(tid).startswith("fc_") else tid)) or ""
            for tc in tool_calls_data:
                if not (tc.get("name") or "").strip():
                    try:
                        args = json.loads(tc["arguments"]) if isinstance(tc["arguments"], str) else (tc.get("arguments") or {})
                    except json.JSONDecodeError:
                        args = {}
                    inferred = _infer_tool_name_from_args(args if isinstance(args, dict) else {}, tools)
                    if inferred:
                        tc["name"] = inferred

        # Capture raw response; accumulate tool_calls across graph so final metadata has all invocations in order
        if isinstance(capture, dict):
            try:
                prev = capture.get("raw_response")
                prev_tool_calls = (
                    list(prev.get("tool_calls")) if isinstance(prev, dict) and prev.get("tool_calls") else []
                )
                accumulated_tool_calls = prev_tool_calls + list(tool_calls_data or [])
                if final_response:
                    raw = getattr(final_response, "model_dump", None)
                    capture["raw_response"] = raw() if callable(raw) else _message_to_dict(final_response)
                    if not isinstance(capture["raw_response"], dict):
                        capture["raw_response"] = {"raw": capture["raw_response"]}
                    if accumulated_tool_calls:
                        capture["raw_response"]["tool_calls"] = accumulated_tool_calls
                else:
                    capture["raw_response"] = {"full_text": full_text, "tool_calls": accumulated_tool_calls}
            except Exception:
                capture["raw_response"] = str(final_response) if final_response else {"full_text": full_text}
                if isinstance(capture["raw_response"], str) and tool_calls_data:
                    capture["raw_response"] = {"full_text": capture["raw_response"], "tool_calls": list(tool_calls_data)}

        # Build AIMessage from collected data (ensure name/id are strings for Pydantic)
        parsed_tool_calls = []
        for tc in tool_calls_data:
            try:
                args = json.loads(tc["arguments"]) if isinstance(tc["arguments"], str) else tc["arguments"]
            except json.JSONDecodeError:
                args = {}
            parsed_tool_calls.append({
                "name": tc.get("name") or "",
                "args": args,
                "id": tc.get("id") or "",
            })

        aimessage = AIMessage(content=full_text, tool_calls=parsed_tool_calls if parsed_tool_calls else [])
        return {"messages": [aimessage]}

    # Native OCI GenAI path: ChatOCIGenAI (Cohere, Gemini, etc.) — with streaming
    genai_client = _get_genai_client(model_for_request)
    llm_with_tools = genai_client.bind_tools(tools)
    cleaned_messages = [SystemMessage(content=get_system_prompt())] + _clean_messages_for_llm(state["messages"])
    if _is_db_connected(state["messages"]):
        cleaned_messages.insert(1, SystemMessage(content=CONNECTION_STATUS_SYSTEM))
    capture = _execution_capture_var.get()
    if isinstance(capture, dict):
        capture["full_prompt"] = _serialize_messages_and_tools(cleaned_messages, tools)

    # Stream the response and collect chunks (mirrors the OpenAI streaming path)
    stream_queue = _stream_queue_var.get()
    full_text = ""
    # Accumulate tool call chunks: index -> {name, args_str, id}
    tool_call_acc: Dict[int, Dict[str, str]] = {}

    for chunk in llm_with_tools.stream(cleaned_messages):
        # Accumulate text content and forward to API stream queue
        delta = ""
        if isinstance(chunk.content, str):
            delta = chunk.content
        elif isinstance(chunk.content, list):
            # Some providers return content as a list of dicts
            for block in chunk.content:
                if isinstance(block, str):
                    delta += block
                elif isinstance(block, dict) and block.get("type") == "text":
                    delta += block.get("text", "")
        if delta:
            # First visible model output after planning/tool execution.
            _set_stream_phase("finalizing")
            full_text += delta
            if stream_queue is not None:
                stream_queue.put(delta)

        # Accumulate tool call chunks (Cohere sends them incrementally)
        for tc_chunk in (getattr(chunk, "tool_call_chunks", None) or []):
            idx = getattr(tc_chunk, "index", None)
            if idx is None:
                idx = len(tool_call_acc)
            if idx not in tool_call_acc:
                tool_call_acc[idx] = {"name": "", "args_str": "", "id": ""}
            name = getattr(tc_chunk, "name", None)
            if name:
                tool_call_acc[idx]["name"] = name
            args = getattr(tc_chunk, "args", None)
            if args:
                tool_call_acc[idx]["args_str"] += args
            tc_id = getattr(tc_chunk, "id", None)
            if tc_id:
                tool_call_acc[idx]["id"] = tc_id

    # Signal end of this message segment for queue-based streaming
    if stream_queue is not None:
        stream_queue.put(None)

    # Also check the final accumulated chunk for tool_calls (some providers
    # populate .tool_calls on the last chunk rather than tool_call_chunks)
    if not tool_call_acc:
        try:
            # chunk is the last one from the loop
            extracted = _extract_tool_calls_from_message(chunk)  # type: ignore[possibly-undefined]
            if extracted:
                for i, tc in enumerate(extracted):
                    tool_call_acc[i] = {
                        "name": tc.get("name", ""),
                        "args_str": json.dumps(tc.get("args", {})) if isinstance(tc.get("args"), dict) else str(tc.get("args", "{}")),
                        "id": tc.get("id", ""),
                    }
        except Exception:
            pass

    # Build clean tool_calls list
    parsed_tool_calls = []
    for idx in sorted(tool_call_acc.keys()):
        tc = tool_call_acc[idx]
        try:
            args = json.loads(tc["args_str"]) if tc["args_str"] else {}
        except json.JSONDecodeError:
            args = {}
        parsed_tool_calls.append({
            "name": tc.get("name", ""),
            "args": args,
            "id": tc.get("id", ""),
        })

    # Capture raw response for debugging
    if isinstance(capture, dict):
        capture["raw_response"] = {"full_text": full_text, "tool_calls": parsed_tool_calls}

    # Build a clean, serialization-safe AIMessage (no provider metadata)
    aimessage = AIMessage(content=full_text, tool_calls=parsed_tool_calls)
    return {"messages": [aimessage]}


# Define the routing logic
def should_continue(state: AgentState) -> str:
    """Determine whether to continue to tools or end."""
    messages = state["messages"]
    last_message = messages[-1]
    
    # Check for tool calls in a provider-agnostic way (Cohere may store them outside .tool_calls)
    tool_calls = _extract_tool_calls_from_message(last_message)
    
    # Check if tool_calls is a list and not empty
    if tool_calls and isinstance(tool_calls, list) and len(tool_calls) > 0:
        # Enforce max tool invocations per user question
        messages = state.get("messages") or []
        tool_invocation_count = sum(1 for m in messages if isinstance(m, ToolMessage))
        if tool_invocation_count >= MAX_TOOL_INVOCATIONS:
            return END
        return "tools"
    
    # Otherwise, end
    return END


def _is_db_connected(messages: Sequence[BaseMessage]) -> bool:
    """
    Derive DB connection state from message history.
    Returns True if we have seen a successful SalesDB_connect result (content contains
    DATABASE CONNECTION ESTABLISHED or Successfully connected).
    """
    pending: List[str] = []
    connected = False
    for msg in messages:
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            pending = [
                (tc.get("name") if isinstance(tc, dict) else getattr(tc, "name", ""))
                for tc in msg.tool_calls
            ]
        elif isinstance(msg, ToolMessage):
            content = (getattr(msg, "content", "") or "") if hasattr(msg, "content") else ""
            if pending:
                name = pending.pop(0)
                if name == "SalesDB_connect" and (
                    "DATABASE CONNECTION ESTABLISHED" in content or "Successfully connected" in content
                ):
                    connected = True
    return connected


# Injected when connected so the model does not call SalesDB_connect again
CONNECTION_STATUS_SYSTEM = (
    "DATABASE STATUS: CONNECTED to Sales@TECPDATP01. Do NOT call SalesDB_connect again unless explicitly instructed."
)


def timed_tools_node(state: dict) -> dict:
    """
    Execute tool calls from the last AIMessage and return ToolMessages with timing.
    Records invoked_at (local time with ms) and duration_ms per tool in additional_kwargs.
    For tools with require_approval (human-in-the-loop), calls interrupt() and on resume
    either executes the tool or returns "User declined."
    """
    messages = state.get("messages") or []
    if not messages:
        return {"messages": []}
    last_msg = messages[-1]
    if not isinstance(last_msg, AIMessage):
        return {"messages": []}
    tool_calls = _extract_tool_calls_from_message(last_msg)
    if not tool_calls:
        return {"messages": []}

    tools = get_all_tools()
    tools_by_name = {t.name: t for t in tools}
    new_messages = []
    connected = _is_db_connected(messages)

    for tc in tool_calls:
        tc_id = tc.get("id", "") if isinstance(tc, dict) else getattr(tc, "id", "")
        name = (tc.get("name", "") if isinstance(tc, dict) else getattr(tc, "name", "")) or ""
        name = name.strip() if isinstance(name, str) else ""
        args = tc.get("args", {}) if isinstance(tc, dict) else getattr(tc, "args", {})
        if not isinstance(args, dict):
            args = {}

        now = datetime.now()
        invoked_at = now.strftime("%Y-%m-%d %H:%M:%S") + f".{now.microsecond // 1000:03d}"

        # OCI can return tool_call with empty name; do not invoke and return clear error (output will be skipped in next OCI request)
        if not name:
            _set_stream_phase("running")
            _emit_stream_event(
                "tool_started",
                phase="running",
                mode="react",
                tool_call_id=tc_id,
                name="(empty)",
                args={},
            )
            new_messages.append(
                ToolMessage(
                    content="Error: Tool name was empty. Please call a valid tool with a non-empty name (e.g. SalesDB_connect, SalesDB_schema_information).",
                    tool_call_id=tc_id,
                    additional_kwargs={"invoked_at": invoked_at, "duration_ms": 0},
                )
            )
            _emit_stream_event(
                "tool_completed",
                phase="running",
                mode="react",
                tool_call_id=tc_id,
                name="(empty)",
                duration_ms=0,
                status="error",
            )
            continue

        if name == "SalesDB_connect" and connected:
            _set_stream_phase("running")
            _emit_stream_event(
                "tool_started",
                phase="running",
                mode="react",
                tool_call_id=tc_id,
                name=name,
                args=args,
            )
            new_messages.append(
                ToolMessage(
                    content="Connection already established. Proceed to SalesDB_schema_information.",
                    tool_call_id=tc_id,
                    additional_kwargs={"invoked_at": invoked_at, "duration_ms": 0},
                )
            )
            _emit_stream_event(
                "tool_completed",
                phase="running",
                mode="react",
                tool_call_id=tc_id,
                name=name,
                duration_ms=0,
                status="completed",
            )
            continue

        # Human-in-the-loop: if this tool requires approval, interrupt and wait for resume value
        if tool_requires_approval(name):
            approval_cfg = get_tool_approval_config(name)
            primary_label = (approval_cfg or {}).get("primary_action_label") or "Approve"
            secondary_label = (approval_cfg or {}).get("secondary_action_label") or "Reject"
            payload = {
                "interrupt_type": "approval",
                "tool_name": name,
                "tool_call_id": tc_id,
                "args": args,
                "primary_action_label": primary_label,
                "secondary_action_label": secondary_label,
            }
            resume_value = interrupt(payload)
            # On resume: resume_value is e.g. {"approved": True} or {"approved": False}
            approved = isinstance(resume_value, dict) and resume_value.get("approved") is True
            if not approved:
                new_messages.append(
                    ToolMessage(
                        content="User declined.",
                        tool_call_id=tc_id,
                        additional_kwargs={"invoked_at": invoked_at, "duration_ms": 0},
                    )
                )
                continue

        start = time.perf_counter()
        _set_stream_phase("running")
        _emit_stream_event(
            "tool_started",
            phase="running",
            mode="react",
            tool_call_id=tc_id,
            name=name,
            args=args,
        )
        _emit_nl2sql_detection(name, tc_id, args, mode="react")
        tool_obj = tools_by_name.get(name)
        status = "completed"
        raw_result: Any = None
        if tool_obj is None:
            content = f"Error: Tool '{name}' not found."
            status = "error"
        else:
            try:
                raw_result = tool_obj.invoke(args)
                content = raw_result if isinstance(raw_result, str) else str(raw_result)
            except Exception as e:
                content = f"Error: {e}"
                status = "error"

        duration_ms = (time.perf_counter() - start) * 1000
        new_messages.append(
            ToolMessage(
                content=content,
                tool_call_id=tc_id,
                additional_kwargs={"invoked_at": invoked_at, "duration_ms": round(duration_ms)},
            )
        )
        _emit_stream_event(
            "tool_completed",
            phase="running",
            mode="react",
            tool_call_id=tc_id,
            name=name,
            duration_ms=round(duration_ms),
            status=status,
        )
        if status == "completed":
            _emit_nl2sql_snapshot(name, args, raw_result, mode="react")

    return {"messages": new_messages}


def clarification_gate(state: AgentState) -> AgentState:
    """
    Ask a clarifying question only when the user's latest turn cannot be handled
    reliably with the existing conversation context.
    """
    messages = list(state.get("messages") or [])
    payload = evaluate_clarification_need(messages)
    if not payload:
        return {"messages": []}

    resume_value = interrupt(payload)
    if not isinstance(resume_value, dict):
        return {"messages": []}

    question_text, user_text, clarification_context = clarification_messages_for_resume(payload, resume_value)
    capture = _execution_capture_var.get()
    if isinstance(capture, dict):
        used = capture.get("clarification_context_used")
        if not isinstance(used, list):
            used = []
        used.append(clarification_context)
        capture["clarification_context_used"] = used
        resolved_subject_area = clarification_context.get("resolved_subject_area")
        resolved_timeframe = clarification_context.get("resolved_timeframe")
        if resolved_subject_area:
            capture["resolved_subject_area"] = resolved_subject_area
        if resolved_timeframe:
            capture["resolved_timeframe"] = resolved_timeframe

    new_messages: list[BaseMessage] = []
    if question_text:
        new_messages.append(AIMessage(content=question_text))
    if user_text:
        new_messages.append(HumanMessage(content=user_text))
    return {"messages": new_messages}


def _create_react_graph():
    """Create the simple ReAct loop graph (single agent, all tools)."""
    tools_node = timed_tools_node

    graph = StateGraph(AgentState)
    graph.add_node("clarification", clarification_gate)
    graph.add_node("chatbot", chatbot)
    graph.add_node("tools", tools_node)
    graph.set_entry_point("clarification")
    graph.add_edge("clarification", "chatbot")
    graph.add_conditional_edges(
        "chatbot",
        should_continue,
        {
            "tools": "tools",
            END: END,
        },
    )
    graph.add_edge("tools", "chatbot")
    return graph.compile(checkpointer=_checkpointer)


def _latest_user_text(messages: Sequence[BaseMessage]) -> str:
    for msg in reversed(list(messages or [])):
        if isinstance(msg, HumanMessage):
            return str(msg.content or "")
    return ""


def _record_workflow_step(
    step_id: str,
    step_type: str,
    status: str,
    *,
    detail: str = "",
    tool_name: str | None = None,
    duration_ms: int | None = None,
) -> None:
    capture = _execution_capture_var.get()
    if not isinstance(capture, dict):
        return
    capture["mode"] = "workflow"
    steps = capture.get("workflow_steps")
    if not isinstance(steps, list):
        steps = []
        capture["workflow_steps"] = steps
    item: dict[str, Any] = {
        "id": step_id,
        "type": step_type,
        "status": status,
    }
    if detail:
        item["detail"] = detail
    if tool_name:
        item["tool_name"] = tool_name
    if duration_ms is not None:
        item["duration_ms"] = duration_ms
    steps.append(item)


def _workflow_config_error_node(errors: list[str]):
    def node(state: AgentState) -> AgentState:
        detail = "Workflow mode is not fully configured: " + "; ".join(errors)
        _record_workflow_step("validate_workflow", "validation", "error", detail=detail)
        return {"messages": [AIMessage(content=detail)]}
    return node


def _workflow_parse_json_maybe(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return value
    try:
        return json.loads(text)
    except Exception:
        return value


def _workflow_step_outputs(messages: Sequence[BaseMessage], step_id: str) -> list[Any]:
    outputs: list[Any] = []
    for msg in messages or []:
        if not isinstance(msg, ToolMessage):
            continue
        additional = getattr(msg, "additional_kwargs", {}) or {}
        if additional.get("workflow_step_id") != step_id:
            continue
        outputs.append(_workflow_parse_json_maybe(getattr(msg, "content", "") or ""))
    return outputs


def _workflow_extract_values_from_obj(obj: Any, path: str) -> list[Any]:
    clean_path = (path or "").strip()
    if clean_path.startswith("$[*]."):
        clean_path = clean_path[5:]
    elif clean_path.startswith("$."):
        clean_path = clean_path[2:]
    elif clean_path == "$[*]":
        clean_path = ""

    if isinstance(obj, dict):
        for container_key in ("data", "rows", "result", "results", "items", "tables", "candidates"):
            nested = obj.get(container_key)
            if isinstance(nested, list):
                return _workflow_extract_values_from_obj(nested, clean_path)
        if clean_path:
            current: Any = obj
            for part in clean_path.split("."):
                if isinstance(current, dict):
                    current = current.get(part)
                else:
                    current = None
                    break
            if current is None:
                return []
            if isinstance(current, list):
                return current
            return [current]
        return [obj]

    if isinstance(obj, list):
        values: list[Any] = []
        for item in obj:
            if clean_path and isinstance(item, dict):
                got = _workflow_extract_values_from_obj(item, clean_path)
                values.extend(got)
            elif clean_path:
                continue
            else:
                values.append(item)
        return values

    if isinstance(obj, str):
        text = obj.strip()
        if not text:
            return []
        parsed = _workflow_parse_json_maybe(text)
        if parsed is not obj:
            return _workflow_extract_values_from_obj(parsed, clean_path)
        if "," in text:
            return [part.strip() for part in text.split(",") if part.strip()]
        return [text]
    return [obj] if obj is not None else []


def _workflow_extract_foreach_items(messages: Sequence[BaseMessage], source_step_id: str, source_path: str, max_items: int) -> list[Any]:
    outputs = _workflow_step_outputs(messages, source_step_id)
    values: list[Any] = []
    for output in outputs:
        values.extend(_workflow_extract_values_from_obj(output, source_path))
    deduped: list[Any] = []
    seen: set[str] = set()
    for value in values:
        if isinstance(value, dict):
            marker = json.dumps(value, sort_keys=True, default=str)
        else:
            marker = str(value)
        if not marker or marker in seen:
            continue
        seen.add(marker)
        deduped.append(value)
        if len(deduped) >= max_items:
            break
    return deduped


def _workflow_tool_output_error(content: str) -> tuple[bool, str]:
    text = (content or "").strip()
    if not text:
        return False, ""
    parsed = _workflow_parse_json_maybe(text)
    if isinstance(parsed, dict):
        status = str(parsed.get("status", "")).strip().lower()
        if status in {"error", "failed", "failure"}:
            return True, str(parsed.get("message") or parsed.get("error") or text)
        for key in ("success", "ok", "valid"):
            if parsed.get(key) is False:
                return True, str(parsed.get("message") or parsed.get("error") or text)
        if parsed.get("error"):
            return True, str(parsed.get("error"))
    lowered = text.lower()
    if lowered.startswith("error:") or lowered.startswith("failed:"):
        return True, text
    if '"status":"error"' in lowered or '"status": "error"' in lowered:
        return True, text
    return False, ""


def _workflow_repair_tool_args(
    state_messages: Sequence[BaseMessage],
    tool: Any,
    tool_name: str,
    failed_args: dict[str, Any],
    failed_output: str,
    reason: str,
    attempt_number: int,
) -> dict[str, Any] | None:
    prompt = (
        "A deterministic workflow tool call failed and must be retried with repaired arguments.\n"
        f"Tool: `{tool_name}`\n"
        f"Failed attempt: {attempt_number}\n"
        f"Failed arguments JSON:\n{json.dumps(failed_args, default=str)}\n\n"
        f"Failure output:\n{failed_output}\n\n"
        f"Failure reason:\n{reason}\n\n"
        "Call exactly the same tool once with corrected arguments. "
        "Do not change the user's intent. Do not answer in prose."
    )
    local_state = {"messages": list(state_messages or []) + [HumanMessage(content=prompt)]}
    result = chatbot(local_state, tools_override=[tool])
    result_messages = result.get("messages") if isinstance(result, dict) else None
    if not result_messages:
        return None
    last_msg = result_messages[-1]
    tool_calls = _extract_tool_calls_from_message(last_msg)
    if not tool_calls:
        return None
    first = tool_calls[0]
    repaired_name = (first.get("name", "") if isinstance(first, dict) else getattr(first, "name", "")) or ""
    repaired_args = first.get("args", {}) if isinstance(first, dict) else getattr(first, "args", {})
    if repaired_name.strip() != tool_name or not isinstance(repaired_args, dict):
        return None
    return repaired_args


def _make_workflow_tool_request_node(step_id: str, tool_name: str, instruction: str, label: str = ""):
    def node(state: AgentState) -> AgentState:
        if not tool_name:
            detail = f"Workflow step '{step_id}' is missing a configured tool."
            _record_workflow_step(step_id, "llm_tool_request", "error", detail=detail)
            return {"messages": [AIMessage(content=detail)]}

        tool = next((t for t in get_all_tools() if t.name == tool_name), None)
        if tool is None:
            detail = f"Workflow step '{step_id}' references unavailable tool '{tool_name}'."
            _record_workflow_step(step_id, "llm_tool_request", "error", detail=detail, tool_name=tool_name)
            return {"messages": [AIMessage(content=detail)]}

        prompt = (
            f"Workflow step: {label or step_id}\n"
            f"Call exactly this tool once: `{tool_name}`.\n"
            f"{instruction}\n\n"
            "Use the user's original request and prior tool outputs as context. "
            "Do not answer in prose for this step; return only the tool call."
        )
        _record_workflow_step(step_id, "llm_tool_request", "started", tool_name=tool_name)
        local_state = {"messages": list(state.get("messages") or []) + [HumanMessage(content=prompt)]}
        result = chatbot(local_state, tools_override=[tool])
        _record_workflow_step(step_id, "llm_tool_request", "completed", tool_name=tool_name)
        return result
    return node


def _make_workflow_foreach_request_node(step: Any):
    def node(state: AgentState) -> AgentState:
        step_id = step.id
        tool_name = step.tool.strip()
        foreach = step.execution.foreach
        if not tool_name:
            detail = f"Workflow step '{step_id}' is missing a configured tool."
            _record_workflow_step(step_id, "foreach_request", "error", detail=detail)
            return {"messages": [AIMessage(content=detail)]}

        tool = next((t for t in get_all_tools() if t.name == tool_name), None)
        if tool is None:
            detail = f"Workflow step '{step_id}' references unavailable tool '{tool_name}'."
            _record_workflow_step(step_id, "foreach_request", "error", detail=detail, tool_name=tool_name)
            return {"messages": [AIMessage(content=detail)]}

        items = _workflow_extract_foreach_items(
            state.get("messages") or [],
            foreach.source_step_id,
            foreach.source_path,
            foreach.max_items,
        )
        if not items:
            detail = f"Workflow foreach step '{step_id}' found no items from source step '{foreach.source_step_id}'."
            _record_workflow_step(step_id, "foreach_request", "skipped", detail=detail, tool_name=tool_name)
            return {"messages": [AIMessage(content=detail)]}

        tool_calls = []
        for index, item in enumerate(items, start=1):
            args = dict(foreach.static_args or {})
            args[foreach.target_arg] = item
            tool_calls.append({
                "name": tool_name,
                "args": args,
                "id": f"workflow_{step_id}_{index}",
            })
        _record_workflow_step(
            step_id,
            "foreach_request",
            "completed",
            detail=f"Prepared {len(tool_calls)} calls from {foreach.source_step_id}.",
            tool_name=tool_name,
        )
        return {"messages": [AIMessage(content="", tool_calls=tool_calls)]}
    return node


def _make_workflow_tools_node(step: Any, expected_tool_name: str, *, allow_multiple: bool = False):
    step_id = step.id
    retry_cfg = getattr(step, "retry", None)
    def node(state: dict) -> dict:
        messages = state.get("messages") or []
        if not messages:
            return {"messages": []}
        last_msg = messages[-1]
        if not isinstance(last_msg, AIMessage):
            return {"messages": []}
        tool_calls = _extract_tool_calls_from_message(last_msg)
        if not tool_calls:
            detail = f"Workflow step '{step_id}' did not produce a tool call."
            _record_workflow_step(step_id, "tool", "error", detail=detail, tool_name=expected_tool_name)
            return {"messages": [ToolMessage(content=detail, tool_call_id=f"workflow-{step_id}")]}

        tools_by_name = {t.name: t for t in get_all_tools()}
        new_messages = []
        calls_to_run = tool_calls if allow_multiple else tool_calls[:1]
        for tc in calls_to_run:
            tc_id = tc.get("id", "") if isinstance(tc, dict) else getattr(tc, "id", "")
            name = (tc.get("name", "") if isinstance(tc, dict) else getattr(tc, "name", "")) or ""
            name = name.strip() if isinstance(name, str) else ""
            args = tc.get("args", {}) if isinstance(tc, dict) else getattr(tc, "args", {})
            if not isinstance(args, dict):
                args = {}
            if name != expected_tool_name:
                content = f"Workflow expected tool '{expected_tool_name}' but received '{name or '(empty)'}'."
                _record_workflow_step(step_id, "tool", "error", detail=content, tool_name=expected_tool_name)
                new_messages.append(ToolMessage(content=content, tool_call_id=tc_id or f"workflow-{step_id}"))
                continue

            if tool_requires_approval(name):
                approval_cfg = get_tool_approval_config(name)
                resume_value = interrupt({
                    "interrupt_type": "approval",
                    "tool_name": name,
                    "tool_call_id": tc_id,
                    "args": args,
                    "primary_action_label": (approval_cfg or {}).get("primary_action_label") or "Approve",
                    "secondary_action_label": (approval_cfg or {}).get("secondary_action_label") or "Reject",
                })
                if not (isinstance(resume_value, dict) and resume_value.get("approved") is True):
                    new_messages.append(ToolMessage(
                        content="User declined.",
                        tool_call_id=tc_id,
                        additional_kwargs={"duration_ms": 0},
                    ))
                    _record_workflow_step(step_id, "tool", "skipped", detail="User declined.", tool_name=name)
                    continue

            tool_obj = tools_by_name.get(name)
            max_attempts = 1
            retry_on = set()
            if retry_cfg is not None and getattr(retry_cfg, "enabled", False):
                max_attempts = max(1, min(5, int(getattr(retry_cfg, "max_attempts", 1) or 1)))
                retry_on = set(getattr(retry_cfg, "retry_on", []) or [])

            current_args = dict(args)
            content = ""
            raw_result: Any = None
            status = "error"
            duration_ms = 0
            invoked_at = ""
            final_attempt = 1
            for attempt in range(1, max_attempts + 1):
                final_attempt = attempt
                now = datetime.now()
                invoked_at = now.strftime("%Y-%m-%d %H:%M:%S") + f".{now.microsecond // 1000:03d}"
                _set_stream_phase("running")
                _emit_stream_event(
                    "tool_started",
                    phase="running",
                    mode="workflow",
                    tool_call_id=tc_id,
                    name=name,
                    args=current_args,
                    attempt=attempt,
                )
                _emit_nl2sql_detection(name, tc_id, current_args, mode="workflow")
                start = time.perf_counter()
                raw_result = None
                status = "completed"
                reason = ""
                if tool_obj is None:
                    content = f"Error: Tool '{name}' not found."
                    status = "error"
                    reason = content
                else:
                    try:
                        raw_result = tool_obj.invoke(current_args)
                        content = raw_result if isinstance(raw_result, str) else str(raw_result)
                        failed_by_output, reason = _workflow_tool_output_error(content)
                        if failed_by_output:
                            status = "error"
                    except Exception as e:
                        content = f"Error: {e}"
                        reason = str(e)
                        status = "error"
                duration_ms = round((time.perf_counter() - start) * 1000)
                _emit_stream_event(
                    "tool_completed",
                    phase="running",
                    mode="workflow",
                    tool_call_id=tc_id,
                    name=name,
                    duration_ms=duration_ms,
                    status=status,
                    attempt=attempt,
                )
                if status == "completed":
                    _emit_nl2sql_snapshot(name, current_args, raw_result, mode="workflow")
                    _record_workflow_step(step_id, "tool", status, tool_name=name, duration_ms=duration_ms)
                    break

                _record_workflow_step(
                    step_id,
                    "tool",
                    "retrying" if attempt < max_attempts else "error",
                    detail=f"Attempt {attempt} failed: {reason or content}",
                    tool_name=name,
                    duration_ms=duration_ms,
                )
                if attempt >= max_attempts or tool_obj is None:
                    break
                retry_type = "exception" if content.startswith("Error:") else "tool_error_response"
                if retry_type not in retry_on:
                    break
                repaired_args = _workflow_repair_tool_args(
                    state.get("messages") or [],
                    tool_obj,
                    name,
                    current_args,
                    content,
                    reason or content,
                    attempt,
                )
                if not repaired_args:
                    break
                current_args = repaired_args

            new_messages.append(ToolMessage(
                content=content,
                tool_call_id=tc_id,
                additional_kwargs={
                    "invoked_at": invoked_at,
                    "duration_ms": duration_ms,
                    "attempt": final_attempt,
                    "workflow_step_id": step_id,
                    "workflow_tool_name": name,
                },
            ))
        return {"messages": new_messages}
    return node


def _make_workflow_visualization_gate(config: WorkflowDefinitionConfig, target_node: str):
    def route(state: AgentState) -> str:
        capture = _execution_capture_var.get()
        artifacts = capture.get("nl2sql_artifacts") if isinstance(capture, dict) else {}
        artifacts = artifacts if isinstance(artifacts, dict) else {}
        user_question = _latest_user_text(state.get("messages") or [])
        allowed, reason = should_visualize(user_question, artifacts, config.visualization.model_dump())
        if isinstance(capture, dict):
            capture["workflow_visualization"] = {"enabled": allowed, "reason": reason}
        _record_workflow_step(
            "visualization_gate",
            "condition",
            "completed",
            detail=("visualize: " if allowed else "skip: ") + reason,
        )
        if allowed:
            return target_node
        return "final_answer"
    return route


def _make_workflow_final_answer_node(config: WorkflowDefinitionConfig):
    def node(state: AgentState) -> AgentState:
        capture = _execution_capture_var.get()
        viz = capture.get("workflow_visualization") if isinstance(capture, dict) else {}
        viz = viz if isinstance(viz, dict) else {}
        final_cfg = config.final_answer.model_dump()
        artifacts = capture.get("nl2sql_artifacts") if isinstance(capture, dict) else {}
        artifacts = artifacts if isinstance(artifacts, dict) else {}
        if final_cfg.get("include_table") and "result_rows" not in artifacts:
            _record_workflow_step("final_answer", "llm", "skipped", detail="No SQL execution result rows were produced.")
            return {
                "messages": [
                    AIMessage(content=(
                        "The configured workflow completed, but it did not execute a SQL query or produce result rows. "
                        "I cannot provide a results table from this run. Add a SQL execution step after SQL generation if this workflow should answer data-result questions."
                    ))
                ]
            }
        prompt = (
            "Workflow final response step.\n"
            "Write the final user-facing answer from the preceding tool outputs. "
            "Do not call tools. Lead with the answer and keep the explanation concise. "
            "Do not invent query results, result rows, totals, or tables that are not present in tool outputs.\n\n"
            f"Final answer options: {json.dumps(final_cfg)}\n"
            f"Visualization decision: {json.dumps(viz)}\n"
            "If a visualization was generated, include the exact sentence: "
            "`Visualization generated below.` If visualization was skipped, do not add a chart section unless the user explicitly asked for one; in that case, briefly explain why it was skipped."
        )
        _record_workflow_step("final_answer", "llm", "started")
        local_state = {"messages": list(state.get("messages") or []) + [HumanMessage(content=prompt)]}
        result = chatbot(local_state, tools_override=[])
        _record_workflow_step("final_answer", "llm", "completed")
        return result
    return node


def _create_workflow_graph(workflow_definition: dict | WorkflowDefinitionConfig | None):
    """Create the v1 Workflow graph from an admin-configured ordered step list."""
    if isinstance(workflow_definition, WorkflowDefinitionConfig):
        config = workflow_definition
    else:
        try:
            config = WorkflowDefinitionConfig.model_validate(workflow_definition or {})
        except Exception as e:
            config = None
            validation_errors = [f"Invalid workflow definition: {e}"]
    if config is not None:
        validation = validate_workflow_config(config, {t.name for t in get_all_tools()})
        validation_errors = list(validation.get("errors") or [])

    graph = StateGraph(AgentState)
    graph.add_node("clarification", clarification_gate)
    if validation_errors:
        graph.add_node("workflow_config_error", _workflow_config_error_node(validation_errors))
        graph.set_entry_point("clarification")
        graph.add_edge("clarification", "workflow_config_error")
        graph.add_edge("workflow_config_error", END)
        return graph.compile(checkpointer=_checkpointer)

    assert config is not None
    graph.add_node("final_answer", _make_workflow_final_answer_node(config))

    configured_steps = [step for step in config.steps if step.tool.strip()]
    request_nodes: list[tuple[str, str, Any]] = []
    for index, step in enumerate(configured_steps, start=1):
        safe_id = re.sub(r"[^a-zA-Z0-9_]+", "_", (step.id or f"step_{index}")).strip("_") or f"step_{index}"
        request_node = f"workflow_{index}_{safe_id}_request"
        tool_node = f"workflow_{index}_{safe_id}_tool"
        is_foreach = getattr(step.execution, "mode", "single") == "foreach"
        if is_foreach:
            graph.add_node(request_node, _make_workflow_foreach_request_node(step))
        else:
            graph.add_node(request_node, _make_workflow_tool_request_node(
                step.id,
                step.tool.strip(),
                step.instruction or f"Run the workflow step '{step.label}'.",
                step.label,
            ))
        graph.add_node(tool_node, _make_workflow_tools_node(step, step.tool.strip(), allow_multiple=is_foreach))
        request_nodes.append((request_node, tool_node, step))

    graph.set_entry_point("clarification")
    if not request_nodes:
        graph.add_edge("clarification", "final_answer")
        graph.add_edge("final_answer", END)
        return graph.compile(checkpointer=_checkpointer)

    source_node = "clarification"
    for request_node, tool_node, step in request_nodes:
        if step.run_if_chartable:
            graph.add_conditional_edges(
                source_node,
                _make_workflow_visualization_gate(config, request_node),
                {
                    request_node: request_node,
                    "final_answer": "final_answer",
                },
            )
        else:
            graph.add_edge(source_node, request_node)
        graph.add_edge(request_node, tool_node)
        source_node = tool_node
    graph.add_edge(source_node, "final_answer")
    graph.add_edge("final_answer", END)
    return graph.compile(checkpointer=_checkpointer)


async def _load_active_workflow() -> dict | None:
    """Load the active workflow definition from DB."""
    from sqlalchemy import select as sa_select
    from app.app_settings import _settings_cache
    from app.database import AsyncSessionLocal, WorkflowDefinition

    slug = (_settings_cache.get("active_workflow_slug") or "nl2sql_optional_visualization").strip()
    async with AsyncSessionLocal() as session:
        row = (await session.execute(
            sa_select(WorkflowDefinition).where(
                WorkflowDefinition.slug == slug,
                WorkflowDefinition.is_enabled == True,  # noqa: E712
            )
        )).scalar_one_or_none()
        if row is None:
            print(f"[GRAPH] Active workflow not found or disabled: {slug}")
            return None
        try:
            return json.loads(row.definition_json or "{}")
        except Exception as e:
            print(f"[GRAPH] Invalid workflow JSON for {slug}: {e}")
            return None


async def _load_active_workers() -> list[dict]:
    """Load active workers with tool mappings from DB (async)."""
    from sqlalchemy.orm import selectinload
    from app.database import AsyncSessionLocal, WorkerAgent

    print("[GRAPH] Loading active workers from DB...")
    async with AsyncSessionLocal() as session:
        from sqlalchemy import select as sa_select
        result = await session.execute(
            sa_select(WorkerAgent)
            .options(selectinload(WorkerAgent.tool_mappings))
            .where(WorkerAgent.is_active == True)  # noqa: E712
            .order_by(WorkerAgent.id)
        )
        workers = result.scalars().all()
        worker_list = []
        for w in workers:
            is_a2a = bool(w.a2a_discovery_url or getattr(w, "a2a_catalog_url", None))
            # Only include workers with at least 1 tool, UNLESS they are an A2A agent (who bring their own tools remotely)
            if not w.tool_mappings and not is_a2a:
                continue
                
            worker_list.append({
                "id": w.id,
                "name": w.name,
                "description": w.description or w.name,
                "system_prompt": w.system_prompt,
                "model_id": w.model_id,
                "a2a_discovery_url": w.a2a_discovery_url,
                "a2a_catalog_url": getattr(w, "a2a_catalog_url", None),
                "a2a_search_query": getattr(w, "a2a_search_query", None),
                "a2a_auth_type": w.a2a_auth_type,
                "a2a_auth_token": w.a2a_auth_token,
                "a2a_token_url": w.a2a_token_url,
                "a2a_user": w.a2a_user,
                "a2a_password": w.a2a_password,
                "a2a_scope": w.a2a_scope,
                "a2a_continuation_enabled": bool(getattr(w, "a2a_continuation_enabled", True)),
                "a2a_continuation_extract_paths": (getattr(w, "a2a_continuation_extract_paths", None) or ""),
                "a2a_continuation_inject_path": (getattr(w, "a2a_continuation_inject_path", None) or "$.params.message.contextId"),
                "delegation_input_mode": ((getattr(w, "delegation_input_mode", None) or "supervisor_task").strip().lower()),
                "response_mode": (w.response_mode or "supervised"),
                "tools": [m.tool_name for m in (w.tool_mappings or [])],
            })
        print(f"[GRAPH] Loaded {len(worker_list)} active workers from DB")
        return worker_list


# ── Supervisor-Worker graph builder ────────────────────────────────────────────

# Max tool invocations *per worker* in supervisor mode (each worker has its own budget)
MAX_WORKER_TOOL_INVOCATIONS = 15


def _make_worker_tools_node(worker_tool_names: set):
    """Create a tools node that only executes tools assigned to this worker."""
    def worker_tools_node(state: dict) -> dict:
        """Execute tool calls from the last AIMessage, but only for the worker's assigned tool set."""
        messages = state.get("messages") or []
        if not messages:
            return {"messages": []}
        last_msg = messages[-1]
        if not isinstance(last_msg, AIMessage):
            return {"messages": []}
        tool_calls = _extract_tool_calls_from_message(last_msg)
        if not tool_calls:
            return {"messages": []}

        tools = get_all_tools()
        tools_by_name = {t.name: t for t in tools if t.name in worker_tool_names}
        connected = _is_db_connected(messages)
        new_messages = []

        for tc in tool_calls:
            tc_id = tc.get("id", "") if isinstance(tc, dict) else getattr(tc, "id", "")
            name = (tc.get("name", "") if isinstance(tc, dict) else getattr(tc, "name", "")) or ""
            name = name.strip() if isinstance(name, str) else ""
            args = tc.get("args", {}) if isinstance(tc, dict) else getattr(tc, "args", {})
            if not isinstance(args, dict):
                args = {}

            now = datetime.now()
            invoked_at = now.strftime("%Y-%m-%d %H:%M:%S") + f".{now.microsecond // 1000:03d}"

            if not name:
                new_messages.append(ToolMessage(
                    content="Error: Tool name was empty.",
                    tool_call_id=tc_id,
                    additional_kwargs={"invoked_at": invoked_at, "duration_ms": 0},
                ))
                continue

            if name == "SalesDB_connect" and connected:
                new_messages.append(ToolMessage(
                    content="Connection already established.",
                    tool_call_id=tc_id,
                    additional_kwargs={"invoked_at": invoked_at, "duration_ms": 0},
                ))
                continue

            # Human-in-the-loop support in worker context
            if tool_requires_approval(name):
                # Check if this tool was already approved in a previous resume cycle
                approved_tools = _worker_approved_tools_var.get()
                if approved_tools.get(name):
                    pass  # Already approved, proceed to execution
                else:
                    approval_cfg = get_tool_approval_config(name)
                    primary_label = (approval_cfg or {}).get("primary_action_label") or "Approve"
                    secondary_label = (approval_cfg or {}).get("secondary_action_label") or "Reject"
                    payload = {
                        "interrupt_type": "approval",
                        "tool_name": name,
                        "tool_call_id": tc_id,
                        "args": args,
                        "primary_action_label": primary_label,
                        "secondary_action_label": secondary_label,
                    }
                    # Raise exception to propagate to supervisor graph level
                    raise WorkerInterruptRequest(payload)

            start = time.perf_counter()
            _set_stream_phase("running")
            _emit_stream_event(
                "tool_started",
                phase="running",
                mode="worker",
                tool_call_id=tc_id,
                name=name,
                args=args,
            )
            _emit_nl2sql_detection(name, tc_id, args, mode="worker")
            tool_obj = tools_by_name.get(name)
            raw_result: Any = None
            status = "completed"
            if tool_obj is None:
                content = f"Error: Tool '{name}' not available for this worker."
                status = "error"
            else:
                try:
                    raw_result = tool_obj.invoke(args)
                    content = raw_result if isinstance(raw_result, str) else str(raw_result)
                except Exception as e:
                    content = f"Error: {e}"
                    status = "error"

            duration_ms = (time.perf_counter() - start) * 1000
            new_messages.append(ToolMessage(
                content=content,
                tool_call_id=tc_id,
                additional_kwargs={"invoked_at": invoked_at, "duration_ms": round(duration_ms)},
            ))
            _emit_stream_event(
                "tool_completed",
                phase="running",
                mode="worker",
                tool_call_id=tc_id,
                name=name,
                duration_ms=round(duration_ms),
                status=status,
            )
            if status == "completed":
                _emit_nl2sql_snapshot(name, args, raw_result, mode="worker")

        return {"messages": new_messages}

    return worker_tools_node


def _make_worker_should_continue(max_invocations: int = MAX_WORKER_TOOL_INVOCATIONS):
    """Create a should_continue function for a worker sub-graph."""
    def worker_should_continue(state: AgentState) -> str:
        messages = state["messages"]
        last_message = messages[-1]
        tool_calls = _extract_tool_calls_from_message(last_message)
        if tool_calls and isinstance(tool_calls, list) and len(tool_calls) > 0:
            tool_invocation_count = sum(1 for m in messages if isinstance(m, ToolMessage))
            if tool_invocation_count >= max_invocations:
                return END
            return "tools"
        return END
    return worker_should_continue


def _parse_path_segments(path: str) -> list[Any]:
    """Parse simple JSON path syntax like $.a.b[0].c into segments."""
    p = (path or "").strip()
    if p.startswith("$."):
        p = p[2:]
    elif p.startswith("$"):
        p = p[1:]
    if not p:
        return []
    segments: list[Any] = []
    token = ""
    i = 0
    while i < len(p):
        ch = p[i]
        if ch == ".":
            if token:
                segments.append(token)
                token = ""
            i += 1
            continue
        if ch == "[":
            if token:
                segments.append(token)
                token = ""
            j = p.find("]", i + 1)
            if j == -1:
                break
            idx_raw = p[i + 1:j].strip().strip("'").strip('"')
            if idx_raw.isdigit():
                segments.append(int(idx_raw))
            elif idx_raw:
                segments.append(idx_raw)
            i = j + 1
            continue
        token += ch
        i += 1
    if token:
        segments.append(token)
    return segments


def _json_path_get(data: Any, path: str) -> Any:
    """Get value at JSON path. Returns None when not found."""
    cur = data
    for seg in _parse_path_segments(path):
        if isinstance(seg, int):
            if not isinstance(cur, list) or seg < 0 or seg >= len(cur):
                return None
            cur = cur[seg]
        else:
            if not isinstance(cur, dict) or seg not in cur:
                return None
            cur = cur[seg]
    return cur


def _json_path_set(data: dict, path: str, value: Any) -> bool:
    """Set value at JSON path, creating intermediate dict/list nodes."""
    segments = _parse_path_segments(path)
    if not segments:
        return False
    cur: Any = data
    for i, seg in enumerate(segments):
        last = i == len(segments) - 1
        if isinstance(seg, int):
            if not isinstance(cur, list):
                return False
            while len(cur) <= seg:
                cur.append({})
            if last:
                cur[seg] = value
                return True
            nxt = cur[seg]
            next_seg = segments[i + 1]
            if not isinstance(nxt, (dict, list)):
                nxt = [] if isinstance(next_seg, int) else {}
                cur[seg] = nxt
            cur = nxt
        else:
            if not isinstance(cur, dict):
                return False
            if last:
                cur[seg] = value
                return True
            if seg not in cur or not isinstance(cur[seg], (dict, list)):
                next_seg = segments[i + 1]
                cur[seg] = [] if isinstance(next_seg, int) else {}
            cur = cur[seg]
    return False


def _extract_conversation_key(thread_id: str | None) -> str | None:
    """
    Convert per-turn thread ids like chat_<conversation_id>_<message_id>
    into a stable conversation-scoped key chat_<conversation_id>.
    """
    t = (thread_id or "").strip()
    if not t:
        return None
    m = re.match(r"^chat_(\d+)_\d+$", t)
    if m:
        return f"chat_{m.group(1)}"
    return t


def _run_a2a_worker(worker_info: dict, task_description: str, thread_id: str | None = None) -> str:
    """
    Run an external A2A agent by sending a JSON-RPC 2.0 message/send request
    to its discovered endpoint.
    """
    import httpx
    worker_name = worker_info.get("name", "A2A Agent")
    discovery_url = worker_info.get("a2a_discovery_url")
    catalog_url = worker_info.get("a2a_catalog_url")
    configured_search_query = (worker_info.get("a2a_search_query") or "").strip()
    auth_type = worker_info.get("a2a_auth_type")
    auth_token = worker_info.get("a2a_auth_token")

    start_time = time.perf_counter()
    capture = _execution_capture_var.get()
    
    continuation_enabled = bool(worker_info.get("a2a_continuation_enabled", True))
    raw_extract_paths = worker_info.get("a2a_continuation_extract_paths") or []
    if isinstance(raw_extract_paths, str):
        try:
            raw_extract_paths = json.loads(raw_extract_paths)
        except Exception:
            raw_extract_paths = [raw_extract_paths]
    extract_paths = [str(p).strip() for p in (raw_extract_paths or []) if str(p).strip()]
    if not extract_paths:
        extract_paths = ["$.result.contextId", "$.contextId"]
    inject_path = (worker_info.get("a2a_continuation_inject_path") or "$.params.message.contextId").strip()
    if not thread_id:
        thread_id = _thread_id_var.get()
    
    def _run_db_coro(coro):
        """Run async DB coroutine on the main loop when available to avoid loop mismatch."""
        import asyncio
        main_loop = get_main_loop_for_tools()
        if main_loop and main_loop.is_running():
            return asyncio.run_coroutine_threadsafe(coro, main_loop).result(timeout=15)
        return asyncio.run(coro)

    existing_context_id = None
    mapping_key = _extract_conversation_key(thread_id)
    context_worker_name = worker_name
    selected_agent: dict | None = None
    endpoint_url = discovery_url or catalog_url or ""

    try:
        with httpx.Client(timeout=15.0) as client:
            # 1. Build auth headers early so catalog, card, and invoke calls share the same auth.
            token_url = worker_info.get("a2a_token_url")
            user = worker_info.get("a2a_user")
            password = worker_info.get("a2a_password")
            scope = worker_info.get("a2a_scope")
            if auth_type and auth_type.lower() == "bearer":
                try:
                    auth_token = resolve_a2a_auth_token(
                        client,
                        auth_type=auth_type,
                        auth_token=auth_token,
                        token_url=token_url,
                        user=user,
                        password=password,
                        scope=scope,
                    )
                except Exception as e:
                    print(f"[A2A] Failed to fetch dynamic Bearer token; using stored token if available: {e}")
            headers = build_a2a_headers(auth_type, auth_token)

            # 2. Resolve the agent card. New Fusion configs use a catalog search URL;
            # legacy configs can still provide the card URL directly.
            agent_json = {}
            if catalog_url:
                query = configured_search_query or task_description
                agents = search_fusion_agents(
                    client,
                    catalog_url=str(catalog_url).strip(),
                    query=query,
                    headers=headers,
                )
                if not agents:
                    return f"No Fusion A2A agents matched the query: {query}"
                if len(agents) == 1:
                    selected_agent = agents[0]
                else:
                    resume_value = interrupt({
                        "interrupt_type": "agent_selection",
                        "worker_name": worker_name,
                        "query": query,
                        "agents": agents,
                    })
                    selection = resume_value.get("agent_selection") if isinstance(resume_value, dict) else None
                    if not isinstance(selection, dict):
                        return "No Fusion A2A agent was selected."
                    selected_id = str(selection.get("id") or "").strip()
                    selected_card_url = clean_optional_url(selection.get("card_url"))
                    selected_agent = next(
                        (
                            a for a in agents
                            if (selected_id and a.get("id") == selected_id)
                            or (selected_card_url and a.get("card_url") == selected_card_url)
                        ),
                        None,
                    ) or {
                        "id": selected_id,
                        "name": str(selection.get("name") or "Fusion Agent"),
                        "card_url": selected_card_url,
                    }
                discovery_url = clean_optional_url(selected_agent.get("card_url"))
                selected_key = selected_agent.get("id") or selected_agent.get("name") or discovery_url
                context_worker_name = f"{worker_name}:{selected_key}"

            if not discovery_url:
                return f"A2A worker '{worker_name}' is missing a Fusion catalog URL or agent card URL."

            discovery_url = clean_optional_url(discovery_url)
            endpoint_url = discovery_url
            try:
                resp = client.get(discovery_url, headers=headers)
                resp.raise_for_status()
                agent_json = resp.json()
                if isinstance(agent_json, dict):
                    endpoint_url = resolve_agent_endpoint(agent_json, discovery_url)
            except Exception as e:
                print(f"[A2A] Agent card fetch failed for {worker_name} at {discovery_url}: {e}")
                if discovery_url.endswith("/.well-known/agent.json"):
                    endpoint_url = discovery_url[:-len("/.well-known/agent.json")]

            # Retrieve prior continuation token after selection so each Fusion agent
            # keeps its own external context.
            if thread_id and continuation_enabled:
                from app.database import A2AThreadMapping, AsyncSessionLocal
                from sqlalchemy import select
                async def _get_ctx():
                    async with AsyncSessionLocal() as session:
                        candidates = []
                        if mapping_key:
                            candidates.append(
                                select(A2AThreadMapping).where(
                                    A2AThreadMapping.thread_id == mapping_key,
                                    A2AThreadMapping.worker_name == context_worker_name
                                )
                            )
                        candidates.append(
                            select(A2AThreadMapping).where(
                                A2AThreadMapping.thread_id == thread_id,
                                A2AThreadMapping.worker_name == context_worker_name
                            )
                        )
                        res = await session.execute(
                            select(A2AThreadMapping).where(
                                A2AThreadMapping.thread_id.like(f"chat_{mapping_key.split('_', 1)[1]}_%"),
                                A2AThreadMapping.worker_name == context_worker_name
                            )
                        ) if mapping_key and mapping_key.startswith("chat_") else None
                        rows = []
                        for q in candidates:
                            qres = await session.execute(q)
                            row = qres.scalar_one_or_none()
                            if row and row.a2a_context_id:
                                return row.a2a_context_id
                        if res is not None:
                            rows = list(res.scalars().all())
                        rows = [r for r in rows if getattr(r, "a2a_context_id", None)]
                        if rows:
                            rows.sort(key=lambda r: r.created_at or datetime.min, reverse=True)
                            return rows[0].a2a_context_id
                        return None
                try:
                    existing_context_id = _run_db_coro(_get_ctx())
                except Exception as e:
                    print(f"[A2A DB] Error fetching existing context: {e}")
                    
            rpc_params = {
                "message": {
                    "role": "user",
                    "parts": [
                        {"text": task_description}
                    ]
                }
            }
            payload = {
                "jsonrpc": "2.0",
                "method": "message/send",
                "params": rpc_params,
                "id": str(int(time.time() * 1000))
            }
            injected_continuation = False
            if continuation_enabled and existing_context_id:
                injected_continuation = _json_path_set(payload, inject_path, existing_context_id)
                if not injected_continuation:
                    print(f"[A2A Continuation] Failed to inject continuation for worker={worker_name} path={inject_path}")
            print(
                f"[A2A Continuation] worker={worker_name} thread_id={thread_id} mapping_key={mapping_key} "
                f"enabled={continuation_enabled} has_existing={bool(existing_context_id)} injected={injected_continuation}"
            )

            # 3. Send Request
            redacted_headers = {
                k: ("***" if k.lower() in {"authorization", "x-api-key"} else v)
                for k, v in headers.items()
            }
            print(f"[A2A Debug] Sending POST to: {endpoint_url}")
            print(f"[A2A Debug] Headers: {redacted_headers}")
            print(f"[A2A Debug] Payload: {json.dumps(payload, indent=2)}")
            post_resp = client.post(endpoint_url, content=json.dumps(payload).encode('utf-8'), headers=headers)
            print(f"[A2A Debug] Response status: {post_resp.status_code}")
            if post_resp.status_code >= 400:
                print(f"[A2A Debug] Response Text: {post_resp.text}")
            post_resp.raise_for_status()
            
            # 4. Parse Response
            rpc_result = post_resp.json()
            
            # A2A JSON-RPC 2.0 response format
            res_data_to_store: dict | None = None
            if rpc_result.get("error") is not None:
                final_text = f"A2A Error from {worker_name}: {json.dumps(rpc_result['error'])}"
            elif "result" in rpc_result:
                res_data = rpc_result["result"]
                if isinstance(res_data, dict):
                    res_data_to_store = res_data
                
                # Check for Oracle Fusion async task pattern
                if isinstance(res_data, dict) and "status" in res_data and res_data["status"].get("state") == "working" and "id" in res_data:
                    job_id = res_data["id"]
                    poll_payload = {
                        "jsonrpc": "2.0",
                        "method": "tasks/get",
                        "params": {"id": job_id},
                        "id": str(int(time.time() * 1000))
                    }
                    
                    final_text = f"Timeout waiting for A2A async task {job_id} to complete."
                    for _ in range(60): # Wait up to 120s
                        time.sleep(2)
                        poll_resp = client.post(endpoint_url, content=json.dumps(poll_payload).encode('utf-8'), headers=headers)
                        if poll_resp.status_code != 200:
                            continue
                        
                        poll_result = poll_resp.json()
                        poll_state = poll_result.get("result", {}).get("status", {}).get("state")
                        
                        if poll_state in ["completed", "failed", "error"]:
                            res_data = poll_result.get("result", {})
                            if isinstance(res_data, dict):
                                res_data_to_store = res_data
                            if poll_state != "completed":
                                final_text = f"A2A Async Task Failed from {worker_name}: {json.dumps(res_data.get('status'))}"
                            elif "artifacts" in res_data and isinstance(res_data["artifacts"], list) and len(res_data["artifacts"]) > 0:
                                text_parts = []
                                for art in res_data["artifacts"]:
                                    for part in art.get("parts", []):
                                        if part.get("type") == "text":
                                            text_parts.append(part.get("text", ""))
                                final_text = "\n".join(text_parts).strip()
                                if not final_text:
                                    final_text = json.dumps(res_data)
                            else:
                                final_text = json.dumps(res_data)
                            break
                elif isinstance(res_data, dict) and "message" in res_data:
                    final_text = res_data["message"]
                else:
                    final_text = str(res_data)
            else:
                final_text = f"Received malformed JSON-RPC response from {worker_name}: {json.dumps(rpc_result)}"
            
            if thread_id and continuation_enabled:
                new_context_id = None
                for p in extract_paths:
                    got = _json_path_get(rpc_result, p)
                    if got not in (None, ""):
                        new_context_id = str(got)
                        break
                if (not new_context_id) and isinstance(res_data_to_store, dict):
                    # Backward-compatible fallback for existing Fusion setups
                    got = res_data_to_store.get("contextId")
                    if got not in (None, ""):
                        new_context_id = str(got)
                if new_context_id and new_context_id != existing_context_id:
                    from app.database import A2AThreadMapping, AsyncSessionLocal
                    from sqlalchemy import select
                    async def _set_ctx():
                        async with AsyncSessionLocal() as session:
                            lookup_key = mapping_key or thread_id
                            res = await session.execute(
                                select(A2AThreadMapping).where(
                                    A2AThreadMapping.thread_id == lookup_key,
                                    A2AThreadMapping.worker_name == context_worker_name
                                )
                            )
                            row = res.scalar_one_or_none()
                            if row:
                                row.a2a_context_id = new_context_id
                            else:
                                session.add(A2AThreadMapping(
                                    thread_id=lookup_key,
                                    worker_name=context_worker_name,
                                    a2a_context_id=new_context_id
                                ))
                            await session.commit()
                    try:
                        _run_db_coro(_set_ctx())
                    except Exception as e:
                        print(f"[A2A DB] Error saving new context_id: {e}")
                print(
                    f"[A2A Continuation] worker={worker_name} extracted_new={bool(new_context_id)} "
                    f"changed={bool(new_context_id and new_context_id != existing_context_id)}"
                )

    except GraphInterrupt:
        raise
    except Exception as e:
        final_text = f"Failed to communicate with A2A Worker '{worker_name}': {e}"
        print(f"[A2A] {final_text}")

    duration_ms = (time.perf_counter() - start_time) * 1000

    # Log execution
    if isinstance(capture, dict):
        if "worker_executions" not in capture:
            capture["worker_executions"] = []
        capture["worker_executions"].append({
            "worker_name": worker_name,
            "worker_id": worker_info.get("id"),
            "task": task_description,
            "tool_calls": [{
                "name": "A2A Protocol RPC",
                "args": {
                    "url": discovery_url,
                    "catalog_url": catalog_url,
                    "search_query": configured_search_query,
                    "selected_agent": selected_agent,
                    "task": task_description,
                    "continuation_enabled": continuation_enabled,
                    "continuation_inject_path": inject_path,
                    "had_existing_continuation": bool(existing_context_id),
                },
                "output": "External computation"
            }],
            "result_summary": final_text[:2000],
            "duration_ms": round(duration_ms),
        })

    return final_text


def _run_worker_subgraph(
    worker_info: dict,
    task_description: str,
) -> str:
    """
    Run a worker's inner ReAct loop synchronously and return the final text.
    This is called by the supervisor's pseudo-tool for the worker.
    """
    worker_name = worker_info["name"]
    worker_tool_names = set(worker_info["tools"])
    worker_system_prompt = worker_info.get("system_prompt") or ""
    worker_model_id = worker_info.get("model_id")

    # Build worker-specific system prompt (temporal context + worker instructions only, NO MCP base prompt)
    temporal = get_temporal_context()
    worker_full_prompt = (
        f"{temporal}\n\n"
        f"## WORKER AGENT: {worker_name}\n"
        f"{worker_system_prompt}\n\n"
        f"You are the '{worker_name}' worker agent. Focus ONLY on the task assigned to you. "
        f"Use the tools available to you to complete the task and return a comprehensive result."
    )

    # Build worker-specific sub-graph
    worker_tools_node = _make_worker_tools_node(worker_tool_names)
    worker_continue = _make_worker_should_continue()

    # Worker chatbot: uses same LLM but only sees its assigned tools
    # Filter the full tool list to only include this worker's tools
    all_available_tools = get_all_tools()
    worker_tools_list = [t for t in all_available_tools if t.name in worker_tool_names]

    def worker_chatbot(state: AgentState) -> AgentState:
        # Temporarily override system prompt and disable streaming for this worker's internal loop
        prev_prompt = _system_prompt_var.get()
        prev_stream = _stream_queue_var.get()
        
        _system_prompt_var.set(worker_full_prompt)
        _stream_queue_var.set(None)  # Hide worker's internal thoughts/JSON from UI stream
        try:
            return chatbot(state, tools_override=worker_tools_list)
        finally:
            _system_prompt_var.set(prev_prompt)
            _stream_queue_var.set(prev_stream)

    worker_graph = StateGraph(AgentState)
    worker_graph.add_node("chatbot", worker_chatbot)
    worker_graph.add_node("tools", worker_tools_node)
    worker_graph.set_entry_point("chatbot")
    worker_graph.add_conditional_edges(
        "chatbot",
        worker_continue,
        {"tools": "tools", END: END},
    )
    worker_graph.add_edge("tools", "chatbot")
    compiled = worker_graph.compile()

    # Run the worker graph
    start_time = time.perf_counter()
    messages_input = [HumanMessage(content=task_description)]
    # Accumulate ALL messages from every node output across the stream.
    # LangGraph stream() yields per-node dicts like {"chatbot": {"messages": [...]}}
    # so we must collect from each node's output, not from a top-level "messages" key.
    all_msgs = []
    try:
        for node_output in compiled.stream({"messages": messages_input}):
            for node_name, node_data in node_output.items():
                if isinstance(node_data, dict) and "messages" in node_data:
                    all_msgs.extend(node_data["messages"])
    except WorkerInterruptRequest as wir:
        # Worker needs user approval — propagate interrupt at supervisor graph level
        # The interrupt() call here works because the supervisor graph has a checkpointer
        resume_value = interrupt(wir.payload)
        # If we reach here, the graph resumed after approval
        approved = isinstance(resume_value, dict) and resume_value.get("approved") is True
        if approved:
            # Mark this tool as pre-approved so the worker won't ask again
            current_approved = dict(_worker_approved_tools_var.get())
            current_approved[wir.payload.get("tool_name", "")] = True
            _worker_approved_tools_var.set(current_approved)
            # Re-run the worker subgraph — this time the tool will be pre-approved
            return _run_worker_subgraph(worker_info, task_description)
        else:
            return f"Worker '{worker_name}': User declined the tool '{wir.payload.get('tool_name', '')}'. Task was not completed."

    duration_ms = (time.perf_counter() - start_time) * 1000

    # Extract final text and tool calls from the worker's message history
    final_text = ""
    worker_tool_calls = []
    if all_msgs:
        # Final assistant message text (prefer one without tool_calls — that's the summary)
        for msg in reversed(all_msgs):
            if isinstance(msg, AIMessage) and msg.content and not getattr(msg, "tool_calls", None):
                final_text = msg.content
                break
        if not final_text:
            for msg in reversed(all_msgs):
                if isinstance(msg, AIMessage) and msg.content:
                    final_text = msg.content
                    break
        # Collect all tool invocations in order
        seq = 0
        for msg in all_msgs:
            if isinstance(msg, ToolMessage):
                seq += 1
                worker_tool_calls.append({
                    "sequence": seq,
                    "name": getattr(msg, "tool_call_id", ""),
                    "output": msg.content[:5000] if msg.content else "",
                    "invoked_at": (getattr(msg, "additional_kwargs", {}) or {}).get("invoked_at"),
                    "duration_ms": (getattr(msg, "additional_kwargs", {}) or {}).get("duration_ms"),
                })

    # Capture worker execution in the shared capture dict
    capture = _execution_capture_var.get()
    if isinstance(capture, dict):
        if "worker_executions" not in capture:
            capture["worker_executions"] = []
        # Extract proper tool call info from the accumulated messages
        proper_tool_calls = _extract_worker_tool_calls_from_messages(all_msgs)
        capture["worker_executions"].append({
            "worker_name": worker_name,
            "worker_id": worker_info["id"],
            "task": task_description,
            "tool_calls": proper_tool_calls,
            "result_summary": (final_text or "")[:2000],
            "duration_ms": round(duration_ms),
        })

    return final_text or f"Worker '{worker_name}' completed but produced no text output."


def _extract_worker_tool_calls_from_messages(messages: list) -> list:
    """Extract ordered tool call info from worker state messages (AIMessage→ToolMessage pairs)."""
    tool_calls = []
    pending: dict = {}  # tc_id -> {name, args}
    seq = 0
    for msg in messages:
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            for tc in msg.tool_calls:
                tc_id = tc.get("id", "") if isinstance(tc, dict) else getattr(tc, "id", "")
                name = tc.get("name", "") if isinstance(tc, dict) else getattr(tc, "name", "")
                args = tc.get("args", {}) if isinstance(tc, dict) else getattr(tc, "args", {})
                if tc_id:
                    pending[tc_id] = {"name": name, "args": args}
        elif isinstance(msg, ToolMessage):
            tc_id = getattr(msg, "tool_call_id", "") or ""
            info = pending.pop(tc_id, {})
            seq += 1
            additional = getattr(msg, "additional_kwargs", {}) or {}
            tool_calls.append({
                "sequence": seq,
                "name": info.get("name", tc_id),
                "args": info.get("args", {}),
                "output": msg.content[:5000] if msg.content else "",
                "invoked_at": additional.get("invoked_at"),
                "duration_ms": additional.get("duration_ms"),
            })
    return tool_calls


def _create_supervisor_graph(workers: list[dict]):
    """
    Create a Supervisor-Worker graph where the supervisor delegates to worker sub-graphs.

    The supervisor gets pseudo-tools like delegate_to_NL2SQL_Worker(task: str) for each worker.
    Each pseudo-tool runs the worker's inner ReAct loop and returns the result.
    """

    # Create pseudo-tools: one per worker
    from langchain_core.tools import StructuredTool

    worker_pseudo_tools = []
    for w in workers:
        worker_info = w  # Capture in closure

        def make_delegate_fn(wi):
            def delegate_fn(task: str, config: RunnableConfig = None) -> str:
                thread_id = None
                if config and isinstance(config, dict):
                    thread_id = (config.get("configurable") or {}).get("thread_id")
                if not thread_id:
                    thread_id = _thread_id_var.get()
                if wi.get("a2a_discovery_url") or wi.get("a2a_catalog_url"):
                    return _run_a2a_worker(wi, task, thread_id)
                return _run_worker_subgraph(wi, task)
            delegate_fn.__name__ = f"delegate_to_{wi['name'].replace(' ', '_')}"
            
            if wi.get("a2a_discovery_url") or wi.get("a2a_catalog_url"):
                tools_desc = "A2A External Agent"
            else:
                tools_desc = f"tools: {', '.join(wi['tools'][:10])}"
                
            delegate_fn.__doc__ = (
                f"Delegate a task to the '{wi['name']}' worker agent. "
                f"{wi['description']}. "
                f"Available {tools_desc}. "
                f"Args: task (str): Detailed description of what the worker should do."
            )
            return delegate_fn

        fn = make_delegate_fn(worker_info)
        pseudo_tool = StructuredTool.from_function(
            func=fn,
            name=fn.__name__,
            description=fn.__doc__ or "",
        )
        worker_pseudo_tools.append(pseudo_tool)

    # Supervisor chatbot: uses pseudo-tools instead of MCP tools
    def supervisor_chatbot(state: AgentState) -> AgentState:
        """Supervisor node: calls the LLM with worker delegation tools."""
        all_tools = worker_pseudo_tools  # Supervisor only sees delegation tools

        model_for_request = _get_requested_model_id()

        # Build supervisor-specific system prompt (temporal + configurable supervisor prompt, NO MCP base prompt)
        temporal = get_temporal_context()
        worker_descriptions_list = []
        for w in workers:
            if w.get("a2a_discovery_url") or w.get("a2a_catalog_url"):
                desc = f"- **{w['name']}**: {w['description']} (A2A External Agent)"
            else:
                desc = f"- **{w['name']}**: {w['description']} (tools: {', '.join(w['tools'][:5])})"
            worker_descriptions_list.append(desc)
        worker_descriptions = "\n".join(worker_descriptions_list)
        # Use configurable supervisor prompt from DB; fall back to DEFAULT_SUPERVISOR_PROMPT
        custom_supervisor = (_supervisor_prompt_var.get() or "").strip()
        supervisor_body = custom_supervisor if custom_supervisor else DEFAULT_SUPERVISOR_PROMPT.strip()
        supervisor_prompt = (
            f"{temporal}\n\n"
            f"## SUPERVISOR MODE\n"
            f"{supervisor_body}\n\n"
            f"### Available Workers:\n{worker_descriptions}\n"
        )

        # Set supervisor prompt and call the LLM
        prev_prompt = _system_prompt_var.get()
        _system_prompt_var.set(supervisor_prompt)

        # Capture supervisor prompt in execution metadata
        capture = _execution_capture_var.get()
        if isinstance(capture, dict):
            capture["mode"] = "supervisor"
            capture["supervisor_prompt"] = supervisor_prompt[:5000]

        try:
            if model_for_request.startswith("openai.") or model_for_request.startswith("xai."):
                client = _get_openai_compatible_client(model_for_request)
                messages_for_input = _ensure_tool_outputs_for_all_calls(state["messages"])
                input_list = messages_to_oci_input(messages_for_input, tools=all_tools)
                input_list = [{"role": "system", "content": supervisor_prompt}] + input_list
                tools_oci = tools_to_oci_functions(all_tools)
                create_kwargs = {
                    "model": model_for_request,
                    "input": input_list,
                    "store": False,
                    "stream": True,
                    # In supervisor-worker mode, enforce one delegation at a time.
                    # This prevents dropped sibling delegate calls when worker nodes are routed serially.
                    "parallel_tool_calls": False,
                }
                if tools_oci:
                    create_kwargs["tools"] = tools_oci
                create_kwargs["max_output_tokens"] = 4096

                if isinstance(capture, dict):
                    capture["full_prompt"] = create_kwargs

                stream = client.responses.create(**create_kwargs)
                full_text = ""
                tool_calls_data = []
                final_response = None
                stream_queue = _stream_queue_var.get()

                try:
                    for event in stream:
                        event_type = getattr(event, "type", None)
                        if event_type == "response.output_text.delta":
                            delta = getattr(event, "delta", "")
                            if delta:
                                _set_stream_phase("finalizing")
                                full_text += delta
                                if stream_queue is not None:
                                    stream_queue.put(delta)
                        elif event_type == "response.function_call_arguments.done":
                            tool_calls_data.append({
                                "name": getattr(event, "name", None) or "",
                                "arguments": getattr(event, "arguments", None) or "{}",
                                "id": getattr(event, "item_id", None) or "",
                            })
                        elif event_type == "response.completed":
                            final_response = getattr(event, "response", None)
                except json.JSONDecodeError as e:
                    logger.warning("OpenAI-compatible stream decode failed in supervisor; retrying without streaming: %s", e)
                    final_response, full_text = _retry_openai_response_without_stream(client, create_kwargs, full_text, stream_queue)

                if stream_queue is not None:
                    stream_queue.put(None)

                if not tool_calls_data and final_response:
                    output = getattr(final_response, "output", None)
                    fc_from_output = _collect_function_call_items(output)
                    if fc_from_output:
                        for item in fc_from_output:
                            tool_calls_data.append({
                                "name": item.get("name") or "",
                                "arguments": json.dumps(item.get("args") or {}) if isinstance(item.get("args"), dict) else (item.get("args") or "{}"),
                                "id": item.get("id") or "",
                            })

                # Fill in missing names from response output
                if tool_calls_data and final_response:
                    output = getattr(final_response, "output", None)
                    id_to_name = _id_to_name_from_output(output)
                    for tc in tool_calls_data:
                        if not (tc.get("name") or "").strip() and tc.get("id"):
                            tid = tc["id"]
                            tc["name"] = id_to_name.get(tid) or id_to_name.get(
                                "fc_" + tid if tid and not str(tid).startswith("fc_") else (tid[3:] if str(tid).startswith("fc_") else tid)
                            ) or ""
                    for tc in tool_calls_data:
                        if not (tc.get("name") or "").strip():
                            try:
                                args = json.loads(tc["arguments"]) if isinstance(tc["arguments"], str) else (tc.get("arguments") or {})
                            except json.JSONDecodeError:
                                args = {}
                            inferred = _infer_tool_name_from_args(args if isinstance(args, dict) else {}, all_tools)
                            if inferred:
                                tc["name"] = inferred

                parsed_tool_calls = []
                for tc in tool_calls_data:
                    try:
                        args = json.loads(tc["arguments"]) if isinstance(tc["arguments"], str) else tc["arguments"]
                    except json.JSONDecodeError:
                        args = {}
                    parsed_tool_calls.append({"name": tc.get("name") or "", "args": args, "id": tc.get("id") or ""})

                aimessage = AIMessage(content=full_text, tool_calls=parsed_tool_calls if parsed_tool_calls else [])
                return {"messages": [aimessage]}

            else:
                # Native OCI GenAI path for supervisor
                genai_client = _get_genai_client(model_for_request)
                llm_with_tools = genai_client.bind_tools(all_tools)
                cleaned_messages = [SystemMessage(content=supervisor_prompt)] + _clean_messages_for_llm(state["messages"])

                stream_queue = _stream_queue_var.get()
                full_text = ""
                tool_call_acc: Dict[int, Dict[str, str]] = {}

                for chunk in llm_with_tools.stream(cleaned_messages):
                    delta = ""
                    if isinstance(chunk.content, str):
                        delta = chunk.content
                    elif isinstance(chunk.content, list):
                        for block in chunk.content:
                            if isinstance(block, str):
                                delta += block
                            elif isinstance(block, dict) and block.get("type") == "text":
                                delta += block.get("text", "")
                    if delta:
                        _set_stream_phase("finalizing")
                        full_text += delta
                        if stream_queue is not None:
                            stream_queue.put(delta)

                    for tc_chunk in (getattr(chunk, "tool_call_chunks", None) or []):
                        idx = getattr(tc_chunk, "index", None)
                        if idx is None:
                            idx = len(tool_call_acc)
                        if idx not in tool_call_acc:
                            tool_call_acc[idx] = {"name": "", "args_str": "", "id": ""}
                        name = getattr(tc_chunk, "name", None)
                        if name:
                            tool_call_acc[idx]["name"] = name
                        args = getattr(tc_chunk, "args", None)
                        if args:
                            tool_call_acc[idx]["args_str"] += args
                        tc_id = getattr(tc_chunk, "id", None)
                        if tc_id:
                            tool_call_acc[idx]["id"] = tc_id

                if stream_queue is not None:
                    stream_queue.put(None)

                if not tool_call_acc:
                    try:
                        extracted = _extract_tool_calls_from_message(chunk)  # type: ignore
                        if extracted:
                            for i, tc in enumerate(extracted):
                                tool_call_acc[i] = {
                                    "name": tc.get("name", ""),
                                    "args_str": json.dumps(tc.get("args", {})) if isinstance(tc.get("args"), dict) else str(tc.get("args", "{}")),
                                    "id": tc.get("id", ""),
                                }
                    except Exception:
                        pass

                parsed_tool_calls = []
                for idx in sorted(tool_call_acc.keys()):
                    tc = tool_call_acc[idx]
                    try:
                        args = json.loads(tc["args_str"]) if tc["args_str"] else {}
                    except json.JSONDecodeError:
                        args = {}
                    parsed_tool_calls.append({"name": tc.get("name", ""), "args": args, "id": tc.get("id", "")})

                aimessage = AIMessage(content=full_text, tool_calls=parsed_tool_calls)
                return {"messages": [aimessage]}

        finally:
            _system_prompt_var.set(prev_prompt)

    # Build per-worker node functions and name mappings
    pseudo_tools_by_name = {t.name: t for t in worker_pseudo_tools}

    # Map: delegate tool name → worker node name (used for routing)
    # e.g. "delegate_to_NL2SQL_Worker_Agent" → "NL2SQL_Worker_Agent"
    tool_to_node: dict[str, str] = {}
    worker_node_names: list[str] = []

    for w in workers:
        # Node name: sanitized worker name (spaces → underscores)
        node_name = w["name"].replace(" ", "_")
        tool_name = f"delegate_to_{node_name}"
        tool_to_node[tool_name] = node_name
        worker_node_names.append(node_name)
    tool_to_worker: dict[str, dict] = {
        f"delegate_to_{w['name'].replace(' ', '_')}": w for w in workers
    }
    worker_name_to_tool: dict[str, str] = {
        w["name"].replace(" ", "_"): f"delegate_to_{w['name'].replace(' ', '_')}" for w in workers
    }

    def _worker_is_email_capable(w: dict) -> bool:
        name = (w.get("name") or "").lower()
        desc = (w.get("description") or "").lower()
        tools_text = " ".join([str(t).lower() for t in (w.get("tools") or [])])
        haystack = f"{name} {desc} {tools_text}"
        # Keep this conservative but practical across naming styles.
        email_markers = ("email", "mail", "notification", "notify", "smtp", "oic")
        return any(m in haystack for m in email_markers)

    email_worker_tool_names = {
        f"delegate_to_{w['name'].replace(' ', '_')}"
        for w in workers
        if _worker_is_email_capable(w)
    }

    def _is_email_intent_text(text: str) -> bool:
        t = (text or "").lower()
        return any(k in t for k in ("send email", "send an email", "email ", " mail ", "notify", "notification"))

    # Delegate tool names that should bypass supervisor post-processing.
    passthrough_delegate_tools = {
        f"delegate_to_{w['name'].replace(' ', '_')}"
        for w in workers
        if (w.get("response_mode") or "supervised").strip().lower() == "passthrough"
    }

    def _make_worker_node(target_tool_names: list[str]):
        """Create a graph node function that executes the given delegation pseudo-tools."""
        def worker_node(state: dict) -> dict:
            messages = state.get("messages") or []
            if not messages:
                return {"messages": []}
            last_msg = messages[-1]
            if not isinstance(last_msg, AIMessage):
                return {"messages": []}
            tool_calls = _extract_tool_calls_from_message(last_msg)
            if not tool_calls:
                return {"messages": []}

            new_messages = []
            for tc in tool_calls:
                tc_id = tc.get("id", "") if isinstance(tc, dict) else getattr(tc, "id", "")
                name = (tc.get("name", "") if isinstance(tc, dict) else getattr(tc, "name", "")) or ""
                name = name.strip()
                args = tc.get("args", {}) if isinstance(tc, dict) else getattr(tc, "args", {})
                if not isinstance(args, dict):
                    args = {}
                worker_cfg = tool_to_worker.get(name) or {}
                delegation_mode = (worker_cfg.get("delegation_input_mode") or "supervisor_task").strip().lower()
                if delegation_mode == "latest_user_message":
                    latest_user_text = ""
                    for m in reversed(messages):
                        if isinstance(m, HumanMessage):
                            if isinstance(m.content, str):
                                latest_user_text = m.content
                            elif isinstance(m.content, list):
                                text_parts = []
                                for part in m.content:
                                    if isinstance(part, str):
                                        text_parts.append(part)
                                    elif isinstance(part, dict):
                                        t = part.get("text")
                                        if isinstance(t, str) and t.strip():
                                            text_parts.append(t)
                                latest_user_text = "\n".join(text_parts).strip()
                            else:
                                latest_user_text = str(m.content or "")
                            break
                    if latest_user_text:
                        args = {**args, "task": latest_user_text}

                # Only handle tool calls that belong to this worker node
                if name not in target_tool_names:
                    continue

                now = datetime.now()
                invoked_at = now.strftime("%Y-%m-%d %H:%M:%S") + f".{now.microsecond // 1000:03d}"

                _set_stream_phase("delegating")
                _emit_stream_event(
                    "tool_started",
                    phase="delegating",
                    mode="supervisor",
                    tool_call_id=tc_id,
                    name=name,
                    args=args,
                )
                start = time.perf_counter()
                _set_stream_phase("running")
                tool_obj = pseudo_tools_by_name.get(name)
                status = "completed"
                if tool_obj is None:
                    content = f"Error: Worker delegation tool '{name}' not found."
                    status = "error"
                else:
                    try:
                        result = tool_obj.invoke(args)
                        content = result if isinstance(result, str) else str(result)
                    except Exception as e:
                        if type(e).__name__ == "Interrupt" or type(e).__name__ == "GraphInterrupt":
                            raise
                        content = f"Error delegating to worker: {e}"
                        status = "error"

                duration_ms = (time.perf_counter() - start) * 1000
                tool_msg = ToolMessage(
                    content=content,
                    tool_call_id=tc_id,
                    additional_kwargs={"invoked_at": invoked_at, "duration_ms": round(duration_ms)},
                )
                new_messages.append(tool_msg)
                _emit_stream_event(
                    "tool_completed",
                    phase="running",
                    mode="supervisor",
                    tool_call_id=tc_id,
                    name=name,
                    duration_ms=round(duration_ms),
                    status=status,
                )
                if name in passthrough_delegate_tools:
                    # Deterministic bypass: emit final assistant text directly from worker output,
                    # then route to END from this worker node.
                    new_messages.append(
                        AIMessage(
                            content=content,
                            additional_kwargs={"worker_passthrough": True, "worker_delegate_tool": name},
                        )
                    )

            return {"messages": new_messages}
        return worker_node

    def _worker_node_should_continue(state: AgentState) -> str:
        messages = state["messages"]
        if not messages:
            return "supervisor"
        last_message = messages[-1]
        if isinstance(last_message, AIMessage):
            additional = getattr(last_message, "additional_kwargs", {}) or {}
            if additional.get("worker_passthrough") is True:
                return END
        return "supervisor"

    # Supervisor routing: route to specific worker node based on tool call name
    def supervisor_should_continue(state: AgentState) -> str:
        messages = state["messages"]
        last_message = messages[-1]
        tool_calls = _extract_tool_calls_from_message(last_message)
        if tool_calls and isinstance(tool_calls, list) and len(tool_calls) > 0:
            tool_invocation_count = sum(1 for m in messages if isinstance(m, ToolMessage))
            if tool_invocation_count >= MAX_SUPERVISOR_DELEGATIONS:
                return END
            # Route to the worker node matching the first tool call
            first_tool_name = ""
            tc = tool_calls[0]
            first_tool_name = (tc.get("name", "") if isinstance(tc, dict) else getattr(tc, "name", "")) or ""
            first_tool_name = first_tool_name.strip()

            first_args = tc.get("args", {}) if isinstance(tc, dict) else getattr(tc, "args", {})
            if not isinstance(first_args, dict):
                first_args = {}
            delegated_task = str(first_args.get("task") or "")
            email_intent = _is_email_intent_text(delegated_task)

            # If email intent is present, prefer an email-capable worker when available.
            if email_intent and email_worker_tool_names:
                if first_tool_name not in email_worker_tool_names:
                    preferred_email_tool = next(iter(email_worker_tool_names))
                    preferred_node = tool_to_node.get(preferred_email_tool)
                    if preferred_node:
                        return preferred_node

            target_node = tool_to_node.get(first_tool_name)
            if target_node:
                return target_node
            # Unknown/missing tool name: avoid misrouting to an arbitrary worker.
            # Let supervisor re-plan in the next turn.
            return "supervisor"
        return END

    # Build the supervisor graph with individual worker nodes
    graph = StateGraph(AgentState)
    graph.add_node("clarification", clarification_gate)
    graph.add_node("supervisor", supervisor_chatbot)

    # Add one node per worker
    conditional_map: dict[str, str] = {END: END, "supervisor": "supervisor"}
    for w in workers:
        node_name = w["name"].replace(" ", "_")
        tool_name = f"delegate_to_{node_name}"
        node_fn = _make_worker_node([tool_name])
        graph.add_node(node_name, node_fn)
        graph.add_conditional_edges(
            node_name,
            _worker_node_should_continue,
            {"supervisor": "supervisor", END: END},
        )
        conditional_map[node_name] = node_name

    graph.set_entry_point("clarification")
    graph.add_edge("clarification", "supervisor")
    graph.add_conditional_edges(
        "supervisor",
        supervisor_should_continue,
        conditional_map,
    )

    return graph.compile(checkpointer=_checkpointer)


def create_graph(workers: list[dict] | None = None, workflow_definition: dict | None = None):
    """Create and compile the graph with current tools.

    Reads agent_mode from app settings:
    - 'react' (default): Simple ReAct loop with all tools
    - 'supervisor': Supervisor-Worker pattern with worker sub-graphs
    - 'workflow': Deterministic workflow graph with configured tool slots
    Falls back to ReAct if supervisor mode has <1 valid workers.

    Args:
        workers: Pre-loaded worker dicts (from async context). If None and mode
                 is supervisor, falls back to ReAct (callers should pre-load).
    """
    # Check agent mode
    try:
        from app.app_settings import _settings_cache
        mode = (_settings_cache.get("agent_mode") or "react").strip().lower()
    except Exception:
        mode = "react"

    if mode == "supervisor":
        if workers and len(workers) >= 1:
            print(f"[GRAPH] Building Supervisor-Worker graph with {len(workers)} workers: "
                  f"{', '.join(w['name'] for w in workers)}")
            return _create_supervisor_graph(workers)
        else:
            print("[GRAPH] Supervisor mode requested but no workers provided/available — falling back to ReAct")

    if mode == "workflow":
        if workflow_definition:
            print("[GRAPH] Building Workflow graph")
            return _create_workflow_graph(workflow_definition)
        print("[GRAPH] Workflow mode requested but no workflow definition was loaded — falling back to ReAct")

    return _create_react_graph()


# Create initial graph (ReAct by default at import time; lifespan will rebuild if supervisor)
app = create_graph()


def get_graph_mermaid() -> str:
    """
    Return the current compiled graph as Mermaid diagram text for persistence/display.
    Returns empty string on any error so callers never fail.
    """
    try:
        graph_obj = app.get_graph()
        if graph_obj is not None and hasattr(graph_obj, "draw_mermaid"):
            out = graph_obj.draw_mermaid()
            return out if isinstance(out, str) else ""
    except Exception:
        pass
    return ""


async def ensure_graph_uses_current_tools() -> None:
    """
    Recreate the compiled graph so both the chatbot node and ToolNode use the
    current tool list (get_all_tools()). Call this after refreshing MCP tools.

    This is async because loading workers for supervisor mode requires DB access.
    """
    global app
    try:
        from app.app_settings import _settings_cache
        mode = (_settings_cache.get("agent_mode") or "react").strip().lower()
    except Exception:
        mode = "react"

    workers = None
    workflow_definition = None
    if mode == "supervisor":
        try:
            workers = await _load_active_workers()
        except Exception as e:
            print(f"[GRAPH] Error loading workers for supervisor graph: {e}")
    elif mode == "workflow":
        try:
            workflow_definition = await _load_active_workflow()
        except Exception as e:
            print(f"[GRAPH] Error loading workflow graph: {e}")
    app = create_graph(workers=workers, workflow_definition=workflow_definition)


def run_graph_streaming(
    queue: Queue,
    messages: list[BaseMessage],
    main_loop: Optional[Any] = None,
    web_search_enabled: bool = False,
    system_prompt: Optional[str] = None,
    model_id: Optional[str] = None,
    stream_config: Optional[dict] = None,
    supervisor_prompt: Optional[str] = None,
) -> tuple[dict, dict | None]:
    """
    Run the graph in the current thread with queue-based token streaming.
    Call from an executor thread; sets _stream_queue_var so the chatbot node
    (OCI path) pushes each token delta to the queue and None at end of each message.
    Puts STREAM_GRAPH_DONE when the graph finishes. If the run is interrupted,
    puts a pending interrupt dict on the queue then STREAM_GRAPH_DONE.
    stream_config: optional {"configurable": {"thread_id": "..."}} for checkpointer and resume.
    If main_loop is provided, MCP tool calls run on that loop (required for existing sessions).
    Returns (last_state, execution_capture) for the API to build full_response and metadata.
    """
    if main_loop is not None:
        set_main_loop_for_tools(main_loop)
    _stream_queue_var.set(queue)
    _execution_capture_var.set({})
    _web_search_enabled_var.set(web_search_enabled)
    _stream_phase_var.set(None)
    if system_prompt is not None:
        _system_prompt_var.set(system_prompt)
    if model_id is not None:
        _model_id_var.set(model_id)
    if supervisor_prompt is not None:
        _supervisor_prompt_var.set(supervisor_prompt)
    config = stream_config or {"configurable": {"thread_id": f"run_{id(queue)}"}}
    _thread_id_var.set((config.get("configurable") or {}).get("thread_id"))
    last_state = None
    try:
        _set_stream_phase("planning")
        # Use stream_mode="values" to get full accumulated state; default "updates" yields only
        # node deltas, so last_state had 0 messages when END was reached from should_continue.
        for state in app.stream({"messages": messages}, config=config, stream_mode="values"):
            last_state = state
        # Check for human-in-the-loop interrupt: state may contain __interrupt__
        pending = None
        if last_state and isinstance(last_state, dict):
            raw_interrupt = last_state.get("__interrupt__")
            if raw_interrupt:
                # LangGraph yields tuple of Interrupt objects; take first and use .value (our payload)
                try:
                    first = raw_interrupt[0] if isinstance(raw_interrupt, (list, tuple)) else raw_interrupt
                    payload = getattr(first, "value", first) if not isinstance(first, dict) else first
                    thread_id = (config.get("configurable") or {}).get("thread_id") or ""
                    pending = {"type": PENDING_INTERRUPT, "thread_id": thread_id, "payload": payload}
                except (IndexError, TypeError, AttributeError):
                    pass
        if pending is not None:
            queue.put(pending)
        # Mark stream lifecycle end.
        _set_stream_phase("finalizing")
        _emit_stream_event("phase", phase="finalizing", status="completed")
        queue.put(STREAM_GRAPH_DONE)
        return (last_state or {}, _execution_capture_var.get())
    except Exception as e:
        queue.put(STREAM_GRAPH_DONE)
        raise


def run_graph_resume_streaming(
    queue: Queue,
    thread_id: str,
    resume_value: dict,
    main_loop: Optional[Any] = None,
    system_prompt: Optional[str] = None,
    model_id: Optional[str] = None,
) -> tuple[dict, dict | None]:
    """
    Resume the graph after a human-in-the-loop interrupt. Uses the same checkpointer and thread_id.
    Pushes token deltas to the queue and puts STREAM_GRAPH_DONE when done.
    resume_value: e.g. {"approved": True} or {"approved": False}.
    """
    if main_loop is not None:
        set_main_loop_for_tools(main_loop)
    _stream_queue_var.set(queue)
    _execution_capture_var.set({})
    _stream_phase_var.set(None)
    if system_prompt is not None:
        _system_prompt_var.set(system_prompt)
    if model_id is not None:
        _model_id_var.set(model_id)
    # Reset approved tools for fresh resume cycle
    _worker_approved_tools_var.set({})
    config = {"configurable": {"thread_id": thread_id}}
    _thread_id_var.set(thread_id)
    last_state = None
    try:
        _set_stream_phase("running")
        for state in app.stream(Command(resume=resume_value), config=config, stream_mode="values"):
            last_state = state
        # If we hit another interrupt, surface it (same as run_graph_streaming)
        pending = None
        if last_state and isinstance(last_state, dict):
            raw_interrupt = last_state.get("__interrupt__")
            if raw_interrupt:
                try:
                    first = raw_interrupt[0] if isinstance(raw_interrupt, (list, tuple)) else raw_interrupt
                    payload = getattr(first, "value", first) if not isinstance(first, dict) else first
                    pending = {"type": PENDING_INTERRUPT, "thread_id": thread_id, "payload": payload}
                except (IndexError, TypeError, AttributeError):
                    pass
        if pending is not None:
            queue.put(pending)
        _set_stream_phase("finalizing")
        _emit_stream_event("phase", phase="finalizing", status="completed")
        queue.put(STREAM_GRAPH_DONE)
        return (last_state or {}, _execution_capture_var.get())
    except Exception as e:
        queue.put(STREAM_GRAPH_DONE)
        raise


# Expose streaming function
async def run_agent_stream(messages: list[BaseMessage], refresh_tools: bool = True):
    """
    Run the agent with streaming output.
    
    Args:
        messages: List of messages to process
        refresh_tools: If True, refresh tools from MCP servers before running
    """
    if refresh_tools:
        await mcp_manager.refresh_tools()
        # Recreate graph with updated tools
        await ensure_graph_uses_current_tools()
    
    return app.stream({"messages": messages})


# Expose astream_events function for SSE streaming
async def run_agent_astream_events(messages: list[BaseMessage], refresh_tools: bool = True):
    """
    Run the agent with astream_events for fine-grained event streaming.
    
    Args:
        messages: List of messages to process
        refresh_tools: If True, refresh tools from MCP servers before running
    
    Yields:
        Events from the agent execution
    """
    if refresh_tools:
        await mcp_manager.refresh_tools()
        # Recreate graph with updated tools
        await ensure_graph_uses_current_tools()
    
    # Use astream_events with version="v1" for structured events
    async for event in app.astream_events({"messages": messages}, version="v1"):
        yield event
