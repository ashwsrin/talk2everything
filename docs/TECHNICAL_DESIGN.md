# Talk2Everything - Technical Design (Revisited)

**Last updated:** 2026-03-22

## 1. Scope and Purpose of Application

Talk2Everything is an AI-assisted conversational platform that combines:

- A **Next.js web client** for chat, attachments, visualizations, SQL sandbox, and administration.
- A **FastAPI orchestration backend** for conversation lifecycle, streaming responses, execution metadata, and settings.
- **MCP servers** (Model Context Protocol) to expose tool capabilities (NL2SQL, agentic utilities, and optionally external/stdio/streamable HTTP tools).
- **OCI-hosted LLM models** (OpenAI-compatible OCI endpoint and OCI native GenAI models).

Primary goals:

1. Let users ask complex questions in natural language.
2. Safely invoke tools (including Oracle data tools) when needed.
3. Stream responses with execution traceability.
4. Support both:
   - **ReAct mode** (single agent using tool loop), and
   - **Supervisor-Worker mode** (delegation to worker agents, including optional A2A workers).
5. Support **A2A worker-agent execution** in Supervisor-Worker mode, where external worker systems can be delegated tasks through discovery/auth/continuation-aware flows.

This document intentionally excludes OCI OKE/VM deployment procedures. It focuses on architecture, behavior, and operations design.

---

## 2. Assumptions and Dependencies

### 2.1 Assumptions

1. **LLM provider**: OCI services are available and authenticated via OCI config/profile.
2. **Persistence**: Oracle ADB is preferred when Oracle env vars are present; SQLite remains fallback.
3. **MCP connectivity**: MCP servers can be reachable via `sse`, `streamable_http`, or `stdio` as configured.
4. **Single backend process model**: In-memory graph checkpoints and approval resume state are process-local.
5. **No end-user auth boundary in current app layer**: user identity is currently represented as default values (for example `User`, `John Doe`) unless extended.

### 2.2 Hard Limits (Code-Enforced)

| Area | Limit | Value |
|---|---|---|
| ReAct tool loop | Max tool invocations per question | `MAX_TOOL_INVOCATIONS = 10` |
| Supervisor loop | Max delegations per question | `MAX_SUPERVISOR_DELEGATIONS = 3` |
| Worker loop | Max tool invocations per worker run | `MAX_WORKER_TOOL_INVOCATIONS = 8` |
| Assistant message persistence | Stored assistant content length | `10000` chars (trimmed) |
| Tool output to model | Truncation threshold | `20000` chars |
| Attachments per user message | Total images + PDFs | `6` |
| Image size | Max bytes | `5 MB` |
| PDF size | Max bytes | `10 MB` |
| PDF data-url pass-through threshold | Max bytes before text fallback | `2 MB` |
| Agentic URL fetch tool | Returned content cap | `8000` chars |
| NL2SQL sample rows | `get_sample_data` cap | `1..100` rows |
| NL2SQL SQL execution result | `execute_read_only_sql` fetch cap | `100` rows |
| NL2SQL Vega rows | max rows in generated spec | `2000` rows |
| OAuth token acquisition | HTTP timeout | `30s` |
| Agentic fetch URL timeout | HTTP timeout | `15s` |

### 2.3 Soft Limits / Operational Guardrails

1. Keep MCP tool descriptions precise; vague descriptions increase incorrect tool selection.
2. Keep per-server system instructions concise to avoid prompt bloat.
3. Prefer stateless and idempotent tools where possible.
4. Limit number of active MCP servers in production to control tool list size and latency.
5. Use read-only SQL tooling for analytics and isolate mutation tooling behind approval.

### 2.4 Core Runtime Dependencies

**Backend (Python):** `fastapi`, `uvicorn`, `langchain`, `langgraph`, `langchain-oci`, `oci-openai`, `mcp`, `fastmcp`, `sqlalchemy`, `oracledb`, `aiosqlite`, `httpx`, `pypdf`, `pydantic-settings`, `pandas`, `numpy`, `requests`, `beautifulsoup4`.

**Frontend (web/package.json):** Next.js `16.1.4`, React `19.2.3`, TypeScript `^5`, Tailwind `^4`, `react-markdown`, `remark-gfm`, `mermaid`, `vega-embed`, `@ai-sdk/react`, `ai`.

**Platform Dependencies:** OCI config, OCI compartment access, Oracle wallet (when using mTLS wallet path), MCP server network reachability.

---

## 3. Technical Components

### 3.1 Frontend (`web`)

- Next.js App Router application.
- Key screens/components:
  - Chat (`ChatInterface`) with streaming text + structured stream events.
  - Settings (`/settings`) for app toggles, model config, MCP servers/tools, agent mode, workers.
  - Dashboards and runtime visualization pages.
- Supports attachments (image/PDF), model selection, web-search toggle (model-capability gated), export, execution details.

### 3.2 Backend (`app`)

- FastAPI API + startup lifespan:
  - DB init/migrations,
  - app settings cache warmup,
  - MCP refresh,
  - graph rebuild.
- Core modules:
  - `api.py`: REST endpoints, stream orchestration, attachment ingestion, metadata persistence.
  - `agent.py`: ReAct graph + Supervisor-Worker graph + resume/approval handling.
  - `mcp_manager.py`: MCP connection/session management, tool hydration and schema sanitization.
  - `database.py`: SQLAlchemy models (servers, chat, settings, workers, dashboards, sandbox versions, approvals).

### 3.3 MCP Services

- `nl2sql_mcp_server.py` (FastMCP/SSE default port 8082): Oracle-aware NL2SQL tools.
- `agentic_tools_mcp_server.py` (FastMCP/SSE default port 8081): utility tools (`get_current_time`, `calculate_math_expression`, `fetch_url_content`).
- Additional MCP servers can be dynamically registered from Settings.

### 3.4 Data Layer

- Preferred: Oracle ADB async driver (`oracle+oracledb_async`).
- Fallback: SQLite (`sqlite+aiosqlite:///./local_app.db`).
- Persisted entities include:
  - conversations/messages/attachments,
  - MCP servers and per-tool visibility/description/approval config,
  - model configurations,
  - agent mode and prompts,
  - worker agents and mappings,
  - dashboards and visualizations,
  - SQL sandbox versions,
  - A2A thread-context mappings.

---

## 4. Process Flow (End-to-End)

### 4.1 Chat Request Lifecycle

1. User submits message from UI with optional attachments, selected model, and web-search flag.
2. Backend creates conversation if missing, stores user message, stores attachments (validated limits).
3. Backend refreshes MCP tools and rebuilds graph against current tool set + agent mode.
4. Backend creates pending assistant placeholder and starts graph execution in thread executor.
5. Agent emits streamed text and structured event frames (`planning`, `delegating`, `running`, `finalizing`, tool started/completed/error).
6. Backend forwards stream to UI while building execution capture.
7. On completion, backend persists final assistant message + execution metadata (prompt, tool calls, graph mermaid, raw response, worker trace where relevant).

### 4.2 Approval Interrupt / Resume Path

1. If a tool requires approval, graph yields `PENDING_APPROVAL` payload with tool name/args/action labels.
2. UI renders approval card; response remains pending.
3. User approves/rejects and triggers resume endpoint.
4. Backend resumes graph using thread checkpoint id; approved tools are marked in context and execution continues.

### 4.3 Agent-Mode Branching

- **ReAct mode**: LLM sees active tools directly and loops `chatbot -> tools -> chatbot` until no more tool calls or limit reached.
- **Supervisor mode**: LLM sees delegation pseudo-tools only (`delegate_to_<worker>`). Each worker runs isolated subgraph with assigned tool set (or A2A remote call).

---

## 5. Architecture Diagram (Mermaid)

```mermaid
flowchart LR
  subgraph Browser
    U[User]
    FE[Next.js Web App]
    U --> FE
  end

  subgraph Backend[FastAPI Backend]
    API[API Router]
    AG[Agent Runtime\nReAct or Supervisor-Worker]
    MCPM[MCP Manager]
    DB[(Oracle ADB / SQLite)]

    API --> DB
    API --> MCPM
    API --> AG
    AG --> MCPM
    AG --> DB
  end

  subgraph MCP[MCP Services]
    NL2[NL2SQL MCP\nSSE :8082]
    AT[Agentic MCP\nSSE :8081]
    EXT[Optional External MCP\nSSE/StreamableHTTP/Stdio]
  end

  subgraph OCI[OCI Services]
    LLM[OCI GenAI / OCI OpenAI-compatible]
  end

  FE -->|REST + streaming /api/chat| API
  MCPM <-->|tool discovery + invocation| NL2
  MCPM <-->|tool discovery + invocation| AT
  MCPM <-->|tool discovery + invocation| EXT
  AG <-->|prompt + response| LLM
```

---

## 6. Application Configuration in OKE (Configuration Model Only)

This section defines **what to configure** in OKE, not how to deploy.

### 6.1 Configuration Domains

1. **Environment Config** (ConfigMap or equivalent):
   - `CORS_ORIGINS`, `BACKEND_URL`, `NL2SQL_MCP_URL`, `AGENTIC_MCP_URL`, non-secret toggles.
2. **Secrets**:
   - OCI credentials/profile material (or workload identity strategy), DB credentials, wallet passwords, OAuth client secrets for MCP servers.
3. **Volume Mounts**:
   - OCI config path (if file-based auth), Oracle wallet path.
4. **Service Endpoints**:
   - Internal DNS names for backend and MCP services.

### 6.2 Runtime Expectations

1. Backend must reach MCP services on internal service DNS.
2. Backend and NL2SQL service must reach Oracle DB endpoints.
3. CORS origins must match frontend ingress domains.
4. Health endpoint (`/`) must be routable for liveness checks.

### 6.3 Recommended Environment Inventory

- **Backend required:** `OCI_CONFIG_FILE`, `OCI_PROFILE`, `COMPARTMENT_ID`.
- **Backend optional:** `REGION`, `DATABASE_URL`, `ORACLE_DB_*`, `ORACLE_WALLET_*`, `CORS_ORIGINS`, `BACKEND_URL`, `NL2SQL_MCP_URL`, `AGENTIC_MCP_URL`.
- **NL2SQL service:** `ORACLE_NL2SQL_*`.
- **Frontend:** `API_URL` (internal in Dockerized topology) or public API URL pattern for browser pathing.

---

## 7. Frontend Details

### 7.1 Functional Areas

1. **Chat composer and stream renderer**:
   - reads chunked assistant text,
   - parses structured stream control frames,
   - renders live phase/tool progress.
2. **Attachment handling**:
   - supports image/jpeg/png/gif/webp + PDF,
   - enforces max 6 attachments client-side,
   - honors selected model capabilities (`image_input`, `pdf_input`).
3. **Execution trace UX**:
   - prompt messages,
   - tool call list with duration,
   - raw prompt/response,
   - graph mermaid.
4. **Operational controls**:
   - model selector from `/api/admin/models`,
   - web search toggle (disabled if model disallows),
   - conversation export,
   - pending-approval interaction.

### 7.2 Settings UI Coverage

- Application settings and toggles.
- MCP server CRUD + transport selection + OAuth client credentials.
- Tool visibility/description/approval controls.
- Agent mode (`react`/`supervisor`) and supervisor prompt.
- Worker management (local + A2A metadata + tool mappings).
- Model config table (enabled/input capabilities/web search support).

---

## 8. MCP Server Details

### 8.1 NL2SQL MCP (`nl2sql_mcp_server.py`)

Current tool set:

1. `list_subject_areas`
2. `search_schema_objects`
3. `get_table_metadata`
4. `get_sample_data` (limit clamped to 1..100)
5. `execute_read_only_sql` (SELECT/WITH only, forbidden keyword checks, 100-row fetch cap)
6. `analyze_data_insights`
7. `generate_vega_spec` (common chart types, max 2000 values)

Safety controls:

- Read-only SQL validator rejects mutation keywords and statement chaining.
- Table name pattern checks in sample data path.
- Controlled fetch sizes to cap payload growth.

### 8.2 Agentic MCP (`agentic_tools_mcp_server.py`)

Current active tool set:

1. `get_current_time(timezone='UTC')`
2. `calculate_math_expression(expression)` with restricted token safety checks.
3. `fetch_url_content(url)` with HTTP validation, timeout, HTML cleanup, 8000-char truncation.

### 8.3 MCP Manager Behavior

- Reads active servers from DB and hydrates LangChain `StructuredTool`s.
- Sanitizes tool names for OCI function constraints.
- Supports server transport types: `sse`, `stdio`, `streamable_http`.
- Supports API-key or OAuth2 client-credentials (token cache).
- Applies server include flags, per-tool visibility, description overrides, and approval config.

---

## 9. Pending Items (Day 2 Operations Checklist)

1. Add per-user authentication and authorization boundaries.
2. Move in-memory graph checkpointing to persistent checkpoint store for multi-instance resiliency.
3. Add rate limits and request quotas for `/api/chat`, `/api/resume`, SQL-heavy endpoints.
4. Add structured metrics dashboards (latency, tool failure rate, approval rates, model usage).
5. Add circuit-breakers/backoff policies for unstable MCP servers.
6. Add centralized secret rotation policy for OCI/DB/OAuth credentials.
7. Improve data-retention controls (message/attachment pruning policies).
8. Add integration tests for supervisor-worker + approval resume + attachment flows.
9. Validate long-running stream cancellation cleanup and orphan protection.
10. Harden dashboard SQL execution tool selection and auditable query logs.
11. Implement end-to-end **identity propagation** from Talk2Everything to downstream systems exposing A2A worker agents (so delegated actions execute with user/tenant-aware identity context).

---

## 10. Docker Commands to Run Locally (Development, VS Code)

Run these from project root (`talk2everything-app`) in VS Code terminal.

```bash
# Build all services
./run_local.sh build

# Start all services
./run_local.sh

# Or use compose directly
docker compose up --build

# Detached mode
docker compose up -d

# View logs
docker compose logs -f app
docker compose logs -f web
docker compose logs -f mcp-nl2sql
docker compose logs -f mcp-agentic

# Rebuild one service
docker compose build app

# Stop stack
docker compose down

# Stop and remove volumes
docker compose down -v

# Prune dangling images only (safe routine cleanup after repeated rebuilds)
docker image prune -f

# Prune unused images, stopped containers, and unused networks
# Use when disk usage is growing and old artifacts are no longer needed
docker system prune -f

# Aggressive cleanup including volumes (may remove local DB/state caches)
# Use only for environment reset, CI cleanup, or when space pressure is critical
docker system prune -a --volumes -f
```

Default local endpoints:

- Web: `http://localhost:3000`
- Backend API: `http://localhost:8000`
- NL2SQL MCP host port: `http://localhost:8082/sse`
- Agentic MCP host port: `http://localhost:8083` (container listens on 8081)

---

## 11. Admin Instructions to Define Application and MCP Settings

### 11.1 Application and Model Settings

1. Open `Settings` in the web app.
2. In **Application** tab:
   - Set/verify system prompt behavior.
   - Toggle `execution_details_enabled`, `sql_sandbox_enabled`, and `dashboards_enabled`.
3. In **Admin** tab:
   - Configure model rows (`model_id`, enabled, text/image/pdf input, web search support).
   - Save and verify model appears in chat selector.

### 11.2 MCP Server Registration and Tool Governance

1. Go to **MCP Servers** tab.
2. Add server:
   - choose transport (`sse`, `streamable_http`, or `stdio`),
   - provide URL (or command for stdio),
   - optional API key or OAuth2 client-credentials fields,
   - set `include_in_llm` and `system_instruction` as needed.
3. Use **Refresh Tools**.
4. In server tool list / MCP tools controls:
   - enable/disable tools,
   - override descriptions,
   - set tool-approval requirements and button labels for HITL.

### 11.3 Agent Mode and Workers

1. Open **Agent** tab.
2. Select mode:
   - `ReAct` for direct tool loops,
   - `Supervisor-Worker` for delegated execution.
3. Configure supervisor prompt (optional custom).
4. Create workers:
   - local worker (prompt + tool assignment + optional model override), or
   - A2A worker (discovery URL + auth + continuation mappings).
5. Assign tool mappings per worker and verify mode behavior from chat execution details.

---

## 12. Conclusion

The current Talk2Everything architecture is no longer a basic single-agent chat app; it is a configurable orchestration platform with:

1. Dynamic MCP tool governance,
2. Multi-mode agent execution (ReAct and Supervisor-Worker),
3. Human-in-the-loop tool approvals with resume,
4. SQL and dashboard workflows,
5. Full execution metadata for traceability.

This revised design is aligned to the current codebase and intended to be the authoritative technical reference for build, operations, and future hardening work.
