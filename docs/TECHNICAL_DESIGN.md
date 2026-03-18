# Talk2Everything – Technical Design Document

## 1. Overview

**Talk2Everything** is an AI-powered assistant that lets users ask questions in natural language and get answers backed by external tools. The system uses:

- **OCI (Oracle Cloud Infrastructure) Generative AI** for the main chat model (OpenAI-style and/or Cohere/Gemini via `ChatOCIGenAI`).
- **MCP (Model Context Protocol)** to expose tools from one or more MCP servers (SSE or Stdio).
- **LangGraph** for an agent loop: LLM → optional tool calls → tools → back to LLM until a final answer.
- **Optional Oracle NL2SQL**: a separate FastMCP-based NL2SQL server (e.g. `nl2sql_mcp_server.py`) that can be run as an MCP server and registered in the app to provide schema search, SQL execution, insights, and Vega-Lite chart generation.

The backend is a **FastAPI** service that manages conversations, runs the agent with streaming, and persists chat history and attachments. The web app is a **Next.js** app (in the `web` directory) with a sidebar of conversations and a chat UI that supports markdown, Vega-Lite charts, images, PDFs, and execution-details inspection.

---

## 2. Assumptions

- **OCI** is the LLM provider; auth uses OCI config file and profile (`OCI_CONFIG_FILE`, `OCI_CONFIG_PROFILE`). No other cloud LLM provider is assumed.
- **MCP servers** are configured by the operator (via Settings UI or API). They can be SSE (URL + optional API key) or Stdio (command, args, env, cwd). The backend connects to them at startup and on refresh; tool lists are refreshed before each chat so new/updated tools are used.
- **Single process**: One FastAPI process; the agent runs in a thread pool executor for streaming while the async event loop handles MCP tool calls via `run_coroutine_threadsafe` so existing MCP sessions are reused.
- **SQLite** (or async SQLite via `aiosqlite`) is the default persistence for conversations, messages, attachments, MCP server config, tool visibility/description overrides, and app settings. Production may use another DB by changing `DATABASE_URL`.
- **First message only** triggers automatic title generation (background task). Title generation uses `OCI_GENAI_MODEL_ID` if set, else falls back to the main OpenAI model.
- **Web app** talks to the backend at a configurable base URL (from `/api/settings` or `NEXT_PUBLIC_API_URL`). CORS is configured for that origin (e.g. `http://localhost:3000`).

---

## 3. Dependencies (Open Source Libraries)

### Backend (Python – Poetry)

| Package | Purpose |
|--------|---------|
| `fastapi` | HTTP API, routing, streaming, dependency injection |
| `uvicorn` | ASGI server |
| `python-dotenv` | Load `.env` |
| `langchain` | Message types, tools abstraction |
| `langgraph` | StateGraph, agent loop (chatbot ↔ tools) |
| `langchain-oci-generative-ai` | ChatOCIGenAI for non-OpenAI OCI models |
| `oci-openai` | OciOpenAI for OpenAI-style models (e.g. `openai.gpt-4o`) |
| `mcp` | MCP client (ClientSession, SSE/Stdio) |
| `fastmcp` | Used by NL2SQL MCP server (FastMCP), not by main app |
| `sqlalchemy` | ORM, async engine, models |
| `aiosqlite` | Async SQLite driver |
| `pydantic-settings` | Settings from env (config) |
| `pypdf` | PDF text extraction for large attachments |
| `python-oracledb` | Used by NL2SQL MCP server for Oracle |
| `pandas` | Data handling in NL2SQL server |
| `numpy` | Used by NL2SQL / data processing |

### Web (npm)

| Package | Purpose |
|--------|---------|
| `next` | React framework, SSR, routing |
| `react`, `react-dom` | UI |
| `@ai-sdk/react` | (If used for composables; chat is custom fetch + stream) |
| `ai` | (If used for AI SDK helpers) |
| `react-markdown` | Render assistant markdown |
| `remark-gfm` | GitHub Flavored Markdown |
| `mermaid` | Render Mermaid (e.g. graph diagram in execution details) |
| `vega-embed` | Render Vega-Lite specs from assistant |
| `@tailwindcss/typography` | Prose styling for markdown |
| `tailwindcss` | Styling |

### NL2SQL MCP Server (separate process)

- `fastmcp`, `oracledb` (python-oracledb), `pandas`, `numpy`, `python-dotenv`. Documented in `docs/NL2SQL_MCP_SERVER.md`.

---

## 4. Tech Stacks

| Layer | Technologies |
|-------|---------------|
| **Web** | Next.js 16, React 19, TypeScript, Tailwind CSS 4 |
| **Backend API** | FastAPI, Pydantic, async/await |
| **Agent / LLM** | LangChain message types, LangGraph (StateGraph), OCI (OciOpenAI + ChatOCIGenAI) |
| **Tools** | MCP (mcp package): SSE and Stdio clients; tools exposed to LLM as LangChain `BaseTool` |
| **Persistence** | SQLAlchemy 2 (async), aiosqlite; optional Oracle via NL2SQL server |
| **Auth (OCI)** | OCI config file + profile (no user auth in app) |

---

## 5. Process Flow Diagram

High-level flows in Mermaid form you can drop into any Mermaid-capable viewer:

```mermaid
flowchart TB
  subgraph Web["Web (Next.js)"]
    Page[page.tsx]
    Sidebar[Sidebar]
    ChatUI[ChatInterface]
    Page --> Sidebar
    Page --> ChatUI
    ChatUI -->|POST /api/chat stream| API
    ChatUI -->|GET /api/conversations, messages| API
    Sidebar -->|GET/POST/DELETE conversations| API
  end

  subgraph Backend["Backend (FastAPI)"]
    API[api.py router]
    API -->|create/load conversation| DB[(SQLite)]
    API -->|save user msg, attachments| DB
    API -->|refresh_tools| MCPM[mcp_manager]
    MCPM -->|SSE/Stdio| MCPServers[MCP Servers]
    API -->|run_graph_streaming| Agent[agent.run_graph_streaming]
    Agent -->|stream tokens| Queue[stream Queue]
    Queue -->|yield chunks| API
    Agent --> Graph[LangGraph]
    Graph --> ChatNode[chatbot node]
    Graph --> ToolsNode[timed_tools_node]
    ChatNode -->|OCI LLM + tools| OCI[OCI GenAI / OpenAI]
    ChatNode -->|tool_calls| ToolsNode
    ToolsNode -->|MCP invoke| MCPM
    ToolsNode -->|ToolMessage| ChatNode
    API -->|save assistant msg, execution_metadata| DB
    API -->|BackgroundTasks| TitleGen[title_generator]
    TitleGen -->|update conversation.title| DB
  end

  subgraph External["External"]
    OCI
    MCPServers
  end
```

**Chat flow (simplified):**

1. Client sends `POST /api/chat` with `conversation_id` (or null) and `messages`.
2. If no `conversation_id`, backend creates a conversation and marks first user message.
3. Backend saves the last user message (and attachments) to DB.
4. If first message, backend enqueues a background task to generate and save conversation title.
5. Backend loads full history from DB (including attachment content for LLM), refreshes MCP tools, and ensures graph uses current tools.
6. Backend runs `run_graph_streaming(messages)` in an executor; the graph streams token deltas into a queue; the API reads the queue and streams `text/plain` to the client.
7. After the graph finishes, backend builds execution metadata (prompt_messages, tool_calls, full_prompt, raw_response, graph_mermaid), saves the assistant message and metadata to DB.
8. Client appends streamed chunks to the current message and can later load messages (including execution details) from the API.

---

## 6. Web App Details

- **Entry**: `app/page.tsx` – layout with `Header`, collapsible `Sidebar`, and `ChatInterface`. `currentConversationId` and optional `refreshConversations` ref are passed down.
- **Routing**: Next.js App Router – `app/page.tsx` (home), `app/settings/page.tsx` (MCP servers, tool visibility/descriptions, app settings).
- **State**: `ChatInterface` holds messages, loading, input, attachments, execution-details modal state, theme; conversation list and selection live in the parent with ref for refresh.
- **API usage**: Base URL from `ApiConfigContext` (bootstrapped from `NEXT_PUBLIC_API_URL` or `GET /api/settings`). Chat: `fetch(apiBaseUrl + '/api/chat', { method: 'POST', body: JSON.stringify({ conversation_id, messages, web_search_enabled }) })` and read response body as stream. Conversations/messages: GET/POST/DELETE to `/api/conversations`, `/api/conversations/:id/messages`, etc.
- **Key components**:
  - **ChatInterface**: Input, send, attachments (images + PDFs, max 6), paste/drop; streamed response; render markdown (ReactMarkdown + remark-gfm), Vega-Lite (`VegaLiteEmbed`), HTML artifacts (`ArtifactRenderer`); execution details modal (prompt, tool_calls, full_prompt, raw_response, graph mermaid); image/PDF viewer modals; optional "Web Search" toggle (persisted in localStorage).
  - **Sidebar**: List conversations, create new, select conversation, delete; registers refresh callback so after first message the list can be refreshed to show new title.
  - **Header**: App branding / nav.
  - **VegaLiteEmbed**: Parses spec (string or object), applies default width/height, uses `vega-embed` to render.
  - **ArtifactRenderer**: Renders HTML in a sandboxed iframe.
- **Contexts**: `ThemeProvider` (theme), `ApiConfigProvider` (apiBaseUrl, appSettings, refreshSettings).

---

## 7. Backend Details

- **Main app**: `app/main.py` – FastAPI app, CORS for web app origin, lifespan: `init_db()`, load app settings, load tool visibility and description overrides, `mcp_manager.refresh_tools()`, `ensure_graph_uses_current_tools()`.
- **Config**: `app/config.py` – Pydantic Settings from env: `oci_config_file`, `oci_profile`, `compartment_id`, `region`, `backend_url`, `database_url`, `oracle_nl2sql_password` (and optional env for NL2SQL server).
- **Database**: `app/database.py` – Async SQLite engine/session; models: `MCPServer`, `Conversation`, `ChatMessage`, `ChatMessageAttachment`, `MCPToolVisibility`, `MCPToolDescriptionOverride`, `AppSetting`; `init_db()` plus migrations for schema changes.
- **API** (`app/api.py`):
  - **Settings**: GET/PUT `/api/settings` (app settings; backend_url/oci/database read-only from env).
  - **MCP**: GET/POST/PUT/DELETE `/api/servers`, GET `/api/servers/tools`, POST `/api/servers/refresh`, GET connection status; tool visibility and tool description override endpoints.
  - **Conversations**: POST/GET/DELETE `/api/conversations`, GET `/api/conversations/:id/messages`, GET attachments and thumbnails, GET execution-details for a message.
  - **Chat**: POST `/api/chat` – request body: `conversation_id?`, `messages`, optional `web_search_enabled`; creates conversation if needed; saves user message and attachments; enqueues title generation for first message; builds LangChain messages from DB (with attachment content); refreshes tools and graph; runs `run_graph_streaming` in executor; streams token chunks; saves assistant message and execution_metadata (prompt_messages, tool_calls, full_prompt, raw_response, graph_mermaid).
- **Agent** (`app/agent.py`):
  - **Graph**: `StateGraph(AgentState)` with state `messages` (add_messages). Nodes: `chatbot`, `tools` (timed_tools_node). Entry: `chatbot`; conditional edge `chatbot` → `tools` or END from `should_continue`; edge `tools` → `chatbot`.
  - **LLM**: `create_llm()` – for `openai.*` model id uses `OciOpenAI` (responses.create with streaming); else `ChatOCIGenAI`.
  - **Chatbot node**: Builds OCI input from state messages + system prompt; optional connection-status system message when DB is connected; converts tools to OCI function list; streams OCI response, pushes deltas to `_stream_queue_var`; collects tool_calls from stream or final response; returns AIMessage (content + tool_calls).
  - **Tools node**: Resolves tools by name from `get_all_tools()`, invokes each tool call, returns ToolMessages with `invoked_at`/`duration_ms` in additional_kwargs; skips `SalesDB_connect` if already connected.
  - **run_graph_streaming**: Sets context vars (stream queue, execution capture, web_search_enabled, main loop for MCP); runs `app.stream(..., stream_mode="values")`; puts `STREAM_GRAPH_DONE` when done; returns last state and execution capture.
- **MCP manager** (`app/mcp_manager.py`): Holds ClientSession per server (SSE or Stdio); `refresh_tools()` lists tools from each server, builds LangChain StructuredTools with sanitized names (`ServerName_tool_name`), schema sanitized for OCI; sync wrappers run async MCP calls on main loop; updates global `ACTIVE_TOOLS`. Tool visibility and description overrides (DB) are applied when building the list sent to the LLM.
- **Title generator** (`app/services/title_generator.py`): `generate_and_save_conversation_title(conversation_id, user_message)` runs in a background task; calls `_generate_title_sync` in a thread (ChatOCIGenAI with `OCI_GENAI_MODEL_ID` or fallback OciOpenAI); updates `Conversation.title` in DB.

---

## 8. Configuration

- **Environment (backend)**
  - Required: `OCI_CONFIG_FILE`, `OCI_CONFIG_PROFILE`, `COMPARTMENT_ID`.
  - Optional: `REGION` (default `us-chicago-1`), `BACKEND_URL` (for file URLs), `DATABASE_URL` (default `sqlite+aiosqlite:///./local_app.db`), `ORACLE_NL2SQL_PASSWORD` (for NL2SQL server; never returned by API).
  - Title generation: `OCI_GENAI_MODEL_ID` (optional; else main OpenAI model used).
- **Environment (web app)**
  - `NEXT_PUBLIC_API_URL` – bootstrap backend URL (e.g. `http://localhost:8000`).
- **Database**
  - App settings (e.g. api_base_url, cors_origins, debug_log_path, debug_ingest_url, oracle_nl2sql_*) stored in `app_settings`; seeded on init. CORS is configured from backend (e.g. allow_origins from settings or default localhost:3000).
- **MCP servers**
  - Stored in `mcp_servers` (name, transport_type, url/api_key or command/args/env/cwd, is_active, exclude_optional_params, include_in_llm). Tool visibility and description overrides in `mcp_tool_visibility` and `mcp_tool_description_override`.

---

## 9. Pending Items for Production Scaling

- **Database**: Move from SQLite to a production-grade DB (e.g. PostgreSQL) and set `DATABASE_URL`; run migrations in a controlled way.
- **CORS**: Make allowed origins configurable (e.g. from app_settings or env) and restrict to actual web app origins.
- **Rate limiting**: Add per-IP or per-user rate limits on `/api/chat` and other expensive endpoints.
- **Auth**: Introduce user/auth if multi-tenant; scope conversations and settings by user/tenant.
- **Secrets**: Ensure OCI and Oracle credentials are not logged or returned; use a secrets manager in production.
- **MCP server resilience**: Retry/backoff for MCP connection failures; circuit breaker or health checks so failing servers don't block tool refresh.
- **Streaming and timeouts**: Define max duration for a single chat run and handle client disconnects without leaving background work orphaned.
- **Observability**: Structured logging, metrics (e.g. latency, tool call counts), and optional tracing for agent and MCP calls.
- **Title generation**: If traffic grows, consider a dedicated queue/worker for title generation to avoid blocking or overloading the main process.
- **Attachment storage**: For large or many files, consider object storage (e.g. OCI Object Storage) instead of storing bytes in the DB.

---

## 10. Pseudologic for Important Functionality

### 10.1 Chat request (POST /api/chat)

```
1. Parse request body: conversation_id?, messages[], web_search_enabled?
2. Open DB session.
3. If conversation_id is null:
   a. Insert Conversation(title='New Conversation', user_name='User'); commit; conversation_id = id.
   b. is_first_message = true.
4. Else load Conversation; update updated_at; is_first_message = (count of messages for conversation_id == 0).
5. Last message = messages[-1]. If role != 'user', error or skip.
6. Insert ChatMessage(user, content, conversation_id); commit.
7. If is_first_message and content non-empty: BackgroundTasks.add_task(generate_and_save_conversation_title, conversation_id, content).
8. For each image in last_message.images: parse data_url, validate size/MIME; insert ChatMessageAttachment(message_id, mime_type, data_bytes, thumbnail_bytes). Same for files (PDFs).
9. Load all ChatMessage for conversation_id order by created_at; for each user message attach attachments (images as image_url, PDFs as file_url or extracted text if too large).
10. Build langchain_messages = [HumanMessage(...), ...] (with multimodal content for user messages).
11. mcp_manager.refresh_tools(); ensure_graph_uses_current_tools().
12. prompt_messages = serialize_for_execution_metadata(langchain_messages).
13. stream_queue = Queue(); main_loop = get_running_loop().
14. future = run_in_executor(lambda: run_graph_streaming(stream_queue, langchain_messages, main_loop, web_search_enabled)).
15. full_response = ''. While True: item = await run_in_executor(None, stream_queue.get). If item is STREAM_GRAPH_DONE break. If item: full_response += item; yield item.
16. last_state, capture = await future.
17. If no full_response and last_state has messages: full_response = last_message.content; yield it. If still empty, yield fallback message.
18. If tool_invocation_count >= MAX_TOOL_INVOCATIONS and empty response: set full_response to limit message; yield_limit_message = true.
19. tool_calls = from state messages or capture.raw_response.tool_calls or capture.raw_response.
20. execution_metadata = { prompt_messages, tool_calls, full_prompt, raw_response, graph_mermaid } from capture.
21. Insert ChatMessage(assistant, full_response, conversation_id, execution_metadata=JSON(execution_metadata)); commit.
22. If yield_limit_message: yield full_response.
```

### 10.2 Agent loop (run_graph_streaming)

```
1. Set context vars: main_loop (for MCP), stream_queue, execution_capture={}, web_search_enabled.
2. For each state in app.stream({"messages": messages}, stream_mode="values"):
   - last_state = state.
   - Graph runs: chatbot node → (if tool_calls) tools node → chatbot → ... until should_continue returns END.
3. In chatbot node (OCI path):
   - input_list = [system, (connection_status if DB connected), ...messages_to_oci_input(state.messages, tools)].
   - tools_oci = tools_to_oci_functions(tools); if web_search_enabled append {"type": "web_search"}.
   - stream = llm.responses.create(model=..., input=input_list, tools=tools_oci, stream=True, ...).
   - For each event: if output_text.delta then queue.put(delta); if function_call_arguments.done then collect name, arguments, id; if response.completed then final_response = response.
   - Build AIMessage(content=full_text, tool_calls=collected_tool_calls); return { messages: [AIMessage] }.
4. should_continue: if last message has tool_calls and tool_invocation_count < MAX_TOOL_INVOCATIONS return "tools" else END.
5. tools node: for each tool_call: lookup tool by name; invoke; append ToolMessage(content, tool_call_id, additional_kwargs={ invoked_at, duration_ms }); return { messages: ToolMessages }.
6. queue.put(STREAM_GRAPH_DONE). Return (last_state, execution_capture).
```

### 10.3 Title generation (background)

```
1. generate_and_save_conversation_title(conversation_id, user_message):
2. title = await to_thread(_generate_title_sync, user_message).
3. _generate_title_sync: build LLM (ChatOCIGenAI with OCI_GENAI_MODEL_ID or OciOpenAI); prompt = system + user message; response = invoke; return clean_title(response.content).
4. clean_title: strip, remove surrounding quotes, collapse spaces, cap length.
5. AsyncSession: select Conversation by id; conversation.title = title; commit.
```

### 10.4 MCP tool refresh and graph

```
1. mcp_manager.refresh_tools(): for each active MCPServer (transport_type, url/command, ...): connect (SSE or Stdio), list_tools(), build StructuredTool per tool (name = sanitize(server_name, tool_name), description from override or default, args schema sanitized for OCI); store in ACTIVE_TOOLS; keep session for reuse.
2. ensure_graph_uses_current_tools(): global app = create_graph(). create_graph() builds StateGraph with same chatbot and timed_tools_node; get_all_tools() reads ACTIVE_TOOLS and filters by visibility and include_in_llm.
```

### 10.5 Frontend: send message and stream

```
1. User submits; if no currentConversationId: POST /api/conversations then onConversationCreated(id); set currentConversationId.
2. Build messages array (including last user message with content and optional images/files as data URLs).
3. fetch(apiBaseUrl + '/api/chat', { method: 'POST', body: JSON.stringify({ conversation_id, messages, web_search_enabled }) }).
4. response.body.getReader(); decode stream; append chunks to current assistant message; setMessages(prev => ...) to append streamed text.
5. On stream end: refreshConversations?.() so sidebar shows new title if this was first message; load messages from GET /api/conversations/:id/messages to get final assistant message with execution_metadata if needed.
```
