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
| NL2SQL SQL execution result | `execute_read_only_sql` fetch cap | Returns up to `100` rows; sets `truncated: true` when more records exist |
| Agentic Vega rows | max rows in generated spec | `2000` rows |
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
   - `CORS_ORIGINS`, `BACKEND_URL`, non-secret toggles.
2. **Secrets**:
   - OCI credentials/profile material (or workload identity strategy), DB credentials, wallet passwords, OAuth/client/token secrets for MCP server entries.
3. **Volume Mounts**:
   - OCI config path (if file-based auth), Oracle wallet path.
4. **Service Endpoints**:
   - Internal DNS names for backend and MCP services, stored in Settings -> MCP Servers.

### 6.2 Runtime Expectations

1. Backend must reach MCP services on internal service DNS.
2. Backend and NL2SQL service must reach Oracle DB endpoints.
3. CORS origins must match frontend ingress domains.
4. Health endpoint (`/`) must be routable for liveness checks.

### 6.3 Recommended Environment Inventory

- **Backend required:** `OCI_CONFIG_FILE`, `OCI_PROFILE`, `COMPARTMENT_ID`.
- **Backend optional:** `REGION`, `DATABASE_URL`, `ORACLE_DB_*`, `ORACLE_WALLET_*`, `CORS_ORIGINS`, `BACKEND_URL`.
- **NL2SQL service:** `ORACLE_NL2SQL_*`.
- **MCP server registry:** MCP URLs, include flags, system instructions, and MCP auth settings are stored as application configuration in the MCP Servers page.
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
2. `determine_subject_area`
3. `search_schema_objects`
4. `get_table_metadata`
5. `get_sample_data` (limit clamped to 1..100)
6. `execute_read_only_sql` (SELECT/WITH only, forbidden keyword checks, 100-row return cap with `truncated` metadata)

ADB migration note: the DB-facing NL2SQL tools above can also be hosted directly by
Autonomous Database MCP using `DBMS_CLOUD_AI_AGENT.CREATE_TOOL`; deployment assets live in
`scripts/adb_nl2sql_mcp_tools.sql` and `scripts/deploy_adb_nl2sql_mcp_tools.py`.

Safety controls:

- Read-only SQL validator rejects mutation keywords and statement chaining.
- Table name pattern checks in sample data path.
- Controlled fetch sizes to cap payload growth.

### 8.2 Agentic MCP (`agentic_tools_mcp_server.py`)

Current active tool set:

1. `get_current_time(timezone='UTC')`
2. `calculate_math_expression(expression)` with restricted token safety checks.
3. `fetch_url_content(url)` with HTTP validation, timeout, HTML cleanup, 8000-char truncation.
4. `analyze_data_insights(data_rows, user_question)` for NL2SQL result interpretation.
5. `generate_vega_spec(data, chart_type, x_field, y_field, ...)` for Vega-Lite chart specs.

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

## 12. AGUI Canvas + Schema Panel Implementation Plan

This section translates the proposed AGUI/NL2SQL canvas idea into a **repo-accurate**
implementation plan for the current Talk2Everything codebase.

### 12.1 Feasibility Summary

The feature is implementable without replacing the existing architecture.

Why it fits the current app:

1. The backend already emits structured stream events for phases and tool execution.
2. The frontend already parses those control frames and renders live progress plus approval UI.
3. NL2SQL tool execution, SQL sandboxing, execution metadata, and message persistence already exist.
4. The chat UI is a single large component today, but it is still practical to extend into a conditional multi-panel layout.

### 12.2 Important Adaptations From the Original AGUI Draft

The original AGUI instructions should be treated as a **product/UI spec**, not a literal patch plan.

Required adaptations for this repo:

1. `app/agent.py` does **not** directly yield HTTP/SSE chunks. It pushes text and structured events into a queue that `app/api.py` streams to the browser.
2. `/api/chat` and `/api/chat/resume` currently stream `text/plain`, not standard SSE. The frontend parses plain text plus `__T2E_EVENT__` event frames.
3. Router registration belongs in `app/main.py` (FastAPI app object), not in `app/api.py`, which exposes an `APIRouter`.
4. NL2SQL SQL results should be normalized through the backend's existing helper logic because tool payloads are not guaranteed to use the sample shape from the AGUI draft.

### 12.3 Recommended Delivery Strategy

Recommended approach: **extend the current internal stream protocol first**, then decide whether full AG-UI protocol adoption is worth the additional transport migration.

This keeps the implementation incremental:

1. Add NL2SQL-specific structured events and state snapshots to the existing queue/event flow.
2. Build the canvas + schema panel UI on top of those events.
3. Keep chat streaming behavior stable for current users.
4. Optionally introduce true AG-UI/SSE later if interoperability with AG-UI clients becomes a requirement.

### 12.4 Phase 1: Backend Event Contract

Primary files:

- `app/agent.py`
- `app/api.py`
- optional new helper: `app/agui_adapter.py`

Work items:

1. Add a small adapter/helper that maps internal execution moments into a stable NL2SQL canvas event schema.
2. Keep using `_emit_stream_event(...)` in `app/agent.py` rather than adding direct `yield` statements there.
3. Emit a dedicated NL2SQL detection event as soon as any NL2SQL tool is started.
4. Emit structured snapshot events after key NL2SQL steps such as:
   - schema discovery,
   - metadata retrieval,
   - SQL execution,
   - insight generation,
   - chart generation.
5. Continue passing these events through `app/api.py` using the existing prefixed event-frame mechanism.

Recommended event additions:

- `nl2sql_detected`
- `nl2sql_state_snapshot`
- `nl2sql_schema_context`
- `nl2sql_lineage`
- `nl2sql_suggestions`

Suggested payload responsibilities:

1. `nl2sql_detected`: identifies that the right-side panels should become eligible to render.
2. `nl2sql_state_snapshot`: provides chart data, summary metrics, anomalies, SQL text, and run status.
3. `nl2sql_schema_context`: provides table name, columns, dimensions, metrics, and periods.
4. `nl2sql_lineage`: provides the sequence of NL2SQL steps and the relevant tool outputs/artifacts.
5. `nl2sql_suggestions`: provides follow-up prompts/drill-down suggestions.

### 12.5 Phase 2: NL2SQL Normalization and Intent Endpoints

Primary files:

- new file: `app/routers/intent.py`
- `app/main.py`
- `app/api.py`

Work items:

1. Add `app/routers/intent.py` with:
   - `POST /api/intent/parse`
   - `GET /api/intent/schema-options/{table_name}`
2. Register the new router from `app/main.py`.
3. Keep the initial implementation lightweight and domain-aware for the FCCS workflow rather than pretending it is fully generic.
4. Reuse backend normalization logic when converting NL2SQL tool results into chart/table state.

Backend guidance:

1. Use the existing SQL-result normalization helper as the base for canvas data extraction.
2. Preserve failure-tolerant behavior: if snapshot derivation fails, the chat should still complete normally.
3. Keep all snapshot enrichment optional and non-blocking.

### 12.6 Phase 3: Frontend State Store and Panel Components

Primary files:

- `web/app/components/ChatInterface.tsx`
- new file: `web/lib/agui-store.ts`
- new file: `web/app/components/nl2sql/AGUICanvas.tsx`
- new file: `web/app/components/nl2sql/SchemaPanel.tsx`
- optional support components under `web/app/components/nl2sql/`
- `web/package.json`

Recommended dependency additions:

- `zustand`
- `recharts`
- `clsx`

AG-UI package note:

1. `@ag-ui/react` and `@ag-ui/client` should be treated as **optional** for the first implementation pass.
2. They become more compelling if the app later migrates `/api/chat` to real SSE and wants protocol-native clients.

Work items:

1. Create a small client store for canvas visibility, run status, steps, metrics, chart data, anomalies, schema, lineage, and suggestions.
2. Split the new UI into focused components instead of growing `ChatInterface.tsx` further.
3. Update `ChatInterface.tsx` stream parsing so it can:
   - keep current text streaming behavior,
   - keep current approval handling,
   - also hydrate the NL2SQL store from new prefixed control frames.
4. Reset canvas state cleanly on each new user query.
5. Render the right-side panels only after NL2SQL is detected for the active run.

### 12.7 Phase 4: Layout Refactor

Primary files:

- `web/app/components/ChatInterface.tsx`
- optionally `web/app/HomeContent.tsx`

Recommended approach:

1. Keep the existing sidebar and page shell in `HomeContent.tsx`.
2. Make `ChatInterface.tsx` responsible for the conditional 1-column vs 3-column chat-area layout.
3. Preserve the existing message list and composer behavior in the left/main pane.
4. Add responsive behavior so the extra panels collapse on smaller widths instead of forcing an unreadable desktop-only grid.

Recommended responsive behavior:

1. Desktop: chat + canvas + schema panel.
2. Tablet: chat + one auxiliary panel at a time, or collapsible tabs/drawer.
3. Mobile: keep chat primary and move canvas/schema into a slide-over or tabbed secondary view.

### 12.8 Phase 5: NL2SQL Snapshot Content

Primary files:

- `app/agent.py`
- `app/api.py`
- `docs/NL2SQL_MCP_SERVER.md` (documentation update after implementation)

Recommended snapshot contents after `execute_read_only_sql`:

1. normalized rows,
2. chosen entity/value fields,
3. top-N chart data,
4. summary metrics,
5. anomaly flags,
6. SQL text used,
7. row-cap metadata such as `row_limit` and `result_truncated`,
8. table or subject-area context when known.

Recommended lineage contents:

1. `list_subject_areas` result,
2. `search_schema_objects` candidates,
3. chosen table(s),
4. metadata call outcome,
5. sample-data call outcome,
6. final SQL execution step,
7. optional insight/chart generation steps.

Important note:

`list_subject_areas` and `search_schema_objects` are currently documented as placeholder/stub style tools, so lineage UX should tolerate sparse or low-value outputs until those tools are hardened.

### 12.9 Phase 6: Validation and Testing

Validation should include both manual checks and focused regression coverage.

Manual scenarios:

1. Non-NL2SQL chat request:
   - no canvas,
   - no layout break,
   - no interference with current chat streaming.
2. NL2SQL request:
   - canvas appears only after NL2SQL detection,
   - step timeline updates live,
   - chart/anomaly cards populate after SQL results arrive.
3. Approval flow:
   - existing pending-approval card still works,
   - canvas state survives resume where appropriate.
4. Supervisor mode:
   - non-NL2SQL workers do not trigger the canvas,
   - NL2SQL-capable delegated runs still surface the right-side panels if those tools are invoked.
5. New conversation / follow-up question:
   - canvas resets correctly,
   - prior run artifacts do not bleed into the next run.

Recommended regression coverage:

1. backend helper tests for SQL-result normalization into snapshot payloads,
2. frontend parsing tests for new event frame types,
3. component tests for conditional panel rendering,
4. smoke test for approval + stream parsing coexistence.

### 12.10 Exact File Change Order

Suggested implementation order:

1. `app/agent.py`
   - add NL2SQL event/snapshot emission through the existing queue event path.
2. `app/api.py`
   - pass through new event types and, if useful, persist derived artifacts in execution metadata.
3. `app/routers/intent.py`
   - add intent/schema endpoints.
4. `app/main.py`
   - register the new router.
5. `web/package.json`
   - add any accepted frontend libraries.
6. `web/lib/agui-store.ts`
   - add client-side canvas store.
7. `web/app/components/nl2sql/AGUICanvas.tsx`
   - add canvas/timeline/summary/chart/anomaly UI.
8. `web/app/components/nl2sql/SchemaPanel.tsx`
   - add schema/lineage/suggestions UI.
9. `web/app/components/ChatInterface.tsx`
   - wire stream parsing, store updates, and conditional multi-panel rendering.
10. `docs/NL2SQL_MCP_SERVER.md`
   - document any new snapshot assumptions or event artifacts.

### 12.11 Risks and Tradeoffs

Main implementation risks:

1. `ChatInterface.tsx` is already large, so changing layout and stream handling in-place will increase maintenance cost unless some logic is extracted at the same time.
2. Introducing AG-UI protocol packages before transport migration to true SSE may add conceptual complexity without immediate payoff.
3. Snapshot derivation that is too FCCS-specific may work well for the current demo path but will need abstraction before broader NL2SQL reuse.
4. Supervisor/worker and approval flows must be retested carefully because they share the same stream parser.

Recommended mitigation:

1. Keep the first version intentionally scoped to NL2SQL runs only.
2. Make all canvas/state enrichment best-effort rather than required for chat completion.
3. Avoid transport migration and protocol changes in the same pull request as the UI feature.
4. Extract reusable frontend pieces while implementing the panel work, especially event parsing and right-panel rendering.

### 12.12 Future Enhancement Path

Once the first version is stable, the next logical upgrades are:

1. migrate `/api/chat` and `/api/chat/resume` to standard SSE,
2. adopt AG-UI protocol/client packages more fully,
3. persist NL2SQL lineage/snapshot artifacts in execution metadata for reloadable post-run inspection,
4. generalize intent/schema suggestion logic beyond the FCCS-specific table assumptions.

## 13. Conclusion

The current Talk2Everything architecture is no longer a basic single-agent chat app; it is a configurable orchestration platform with:

1. Dynamic MCP tool governance,
2. Multi-mode agent execution (ReAct and Supervisor-Worker),
3. Human-in-the-loop tool approvals with resume,
4. SQL and dashboard workflows,
5. Full execution metadata for traceability.

This revised design is aligned to the current codebase and intended to be the authoritative technical reference for build, operations, and future hardening work.
