# Talk2Everything - Microservices Architecture Guide

> **Last updated:** 2026-03-22

---

## Table of Contents

1. Architecture Overview
2. Service Inventory
3. Inter-Service Dependencies
4. Environment and Configuration
5. Docker Setup and Commands
6. Volume Mounts and OCI Key Path Notes
7. File-by-File Reference
8. Troubleshooting
9. Kubernetes Mapping (OKE)

---

## 1. Architecture Overview

```text
Browser
  |
  v
web (Next.js, :3000)
  |
  | HTTP (API proxy via API_URL -> app:8000)
  v
app (FastAPI, :8000)
  |\
  | \__ SSE/HTTP MCP tool calls
  |      |- mcp-nl2sql (:8082)
  |      \- mcp-agentic (container :8081, host :8083)
  |
  \__ OCI GenAI / OCI OpenAI-compatible APIs

Persistence:
- Oracle ADB (preferred when ORACLE_DB_* env vars are set)
- SQLite fallback (DATABASE_URL default)
```

All four services run independently and are orchestrated by `docker-compose.yml`.

---

## 2. Service Inventory

### 2.1 Frontend (`web`)

| Property | Value |
|---|---|
| Dockerfile | `web/Dockerfile` |
| Base image | `node:20-alpine` |
| Framework | Next.js 16.1.4 + React 19 + TypeScript 5 |
| Container port | `3000` |
| Host port | `3000` |
| Runtime API binding | `API_URL` (defaults to `http://app:8000`) |

### 2.2 Backend (`app`)

| Property | Value |
|---|---|
| Dockerfile | `Dockerfile.backend` |
| Base image | `python:3.11-slim` |
| Framework | FastAPI + Uvicorn |
| Container port | `8000` |
| Host port | `8000` |
| Key runtime integrations | MCP manager, LangGraph agent, OCI model clients, DB layer |

Key capabilities currently in backend:

1. ReAct mode and Supervisor-Worker mode.
2. Human-in-the-loop tool approvals and resume.
3. MCP server admin (SSE, `streamable_http`, `stdio`).
4. Dashboard and SQL sandbox APIs.
5. Worker and A2A worker management.

### 2.3 NL2SQL MCP (`mcp-nl2sql`)

| Property | Value |
|---|---|
| Dockerfile | `Dockerfile.mcp_nl2sql` |
| Base image | `python:3.11-slim` |
| Framework | FastMCP (SSE) |
| Container port | `8082` |
| Host port | `8082` |
| Entry point | `python nl2sql_mcp_server.py` |

### 2.4 Agentic MCP (`mcp-agentic`)

| Property | Value |
|---|---|
| Dockerfile | `Dockerfile.mcp_agentic` |
| Base image | `python:3.11-slim` |
| Framework | FastMCP (SSE) |
| Container port | `8081` |
| Host port | `8083` |
| Entry point | `python agentic_tools_mcp_server.py` |

---

## 3. Inter-Service Dependencies

```mermaid
graph TD
  WEB[web] -->|depends_on| APP[app]
  APP -->|depends_on| NL2SQL[mcp-nl2sql]
  APP -->|depends_on| AGENTIC[mcp-agentic]

  WEB -.->|HTTP via API_URL| APP
  APP -.->|SSE MCP| NL2SQL
  APP -.->|SSE MCP| AGENTIC
```

Notes:

1. `depends_on` controls startup order, not health-readiness.
2. MCP services are called only by backend, never directly by frontend.

---

## 4. Environment and Configuration

### 4.1 Shared `.env`

Loaded by backend and MCP services through `env_file`.

Core variables:

- `OCI_CONFIG_FILE`, `OCI_PROFILE`, `COMPARTMENT_ID`
- `BACKEND_URL`, `CORS_ORIGINS`
- `ORACLE_DB_*` (app DB)
- `ORACLE_NL2SQL_*` (NL2SQL DB)

### 4.2 Compose Overrides

`docker-compose.yml` currently injects important runtime configuration:

- `app`:
  - `ORACLE_WALLET_PATH=/wallet`
  - `ORACLE_NL2SQL_WALLET_PATH=/wallet`
- `web`:
  - `API_URL=http://app:8000` (internal backend URL)

MCP service endpoints are configured in Settings -> MCP Servers. For Docker
Compose, the legacy self-hosted services are usually reachable as
`http://mcp-nl2sql:8082/sse` and `http://mcp-agentic:8081/sse` from the backend
container.

### 4.3 Database Mode

Backend DB mode selection:

1. Oracle mode if `ORACLE_DB_DSN` and `ORACLE_DB_USER` are set.
2. Otherwise SQLite mode (`DATABASE_URL`, default `sqlite+aiosqlite:///./local_app.db`).

---

## 5. Docker Setup and Commands

### 5.1 Prerequisites

1. Docker Desktop or Rancher Desktop running.
2. OCI config available under `~/.oci`.
3. Oracle wallet directory available on host (default compose mount path currently points to `~/Desktop/T2D/Wallet_TECPDATP01`).
4. Root `.env` populated.

### 5.2 Quick Start

```bash
# Build and run
./run_local.sh build

# Run (cached)
./run_local.sh
```

### 5.3 Compose Commands

```bash
# Build all services
docker compose build

# Build one service
docker compose build app

# Start all services
docker compose up

# Start detached
docker compose up -d

# Tail logs
docker compose logs -f app
docker compose logs -f web
docker compose logs -f mcp-nl2sql
docker compose logs -f mcp-agentic

# Restart one service
docker compose restart app

# Stop
docker compose down

# Stop and remove volumes
docker compose down -v

# Reclaim disk from unused artifacts
# Use after many rebuilds or low-disk situations
docker image prune -f
docker system prune -f
```

### 5.4 Service Ports

| Service | Host Port | Container Port |
|---|---|---|
| web | `3000` | `3000` |
| app | `8000` | `8000` |
| mcp-nl2sql | `8082` | `8082` |
| mcp-agentic | `8083` | `8081` |

### 5.5 Health Checks

```bash
curl http://localhost:8000/
# then open http://localhost:3000
```

---

## 6. Volume Mounts and OCI Key Path Notes

### 6.1 Compose Volume Mounts

| Service | Host Path | Container Path | Mode |
|---|---|---|---|
| app | `~/.oci` | `/root/.oci` | `ro` |
| app | `~/Desktop/T2D/Wallet_TECPDATP01` | `/wallet` | `ro` |
| mcp-nl2sql | `~/.oci` | `/root/.oci` | `ro` |
| mcp-nl2sql | `~/Desktop/T2D/Wallet_TECPDATP01` | `/wallet` | `ro` |
| mcp-agentic | `~/.oci` | `/root/.oci` | `ro` |

### 6.2 Backend Symlink Behavior

`Dockerfile.backend` includes:

```dockerfile
RUN mkdir -p /Users/ashwins && ln -s /root/.oci /Users/ashwins/.oci
```

Reason: if `~/.oci/config` uses an absolute macOS `key_file` path under `/Users/ashwins/.oci/...`, OCI SDK can still resolve it in-container.

---

## 7. File-by-File Reference

### 7.1 Root

| File | Purpose |
|---|---|
| `docker-compose.yml` | Local multi-service orchestration |
| `Dockerfile.backend` | Backend image build |
| `Dockerfile.mcp_nl2sql` | NL2SQL MCP image build |
| `Dockerfile.mcp_agentic` | Agentic MCP image build |
| `pyproject.toml` | Python deps for backend + MCP services |
| `run_local.sh` | Runtime helper for Docker/nerdctl |
| `.env` | Shared env for local runtime |
| `nl2sql_mcp_server.py` | NL2SQL MCP server entry point |
| `agentic_tools_mcp_server.py` | Agentic MCP server entry point |

### 7.2 Backend `app/`

| File | Purpose |
|---|---|
| `main.py` | FastAPI app, lifespan, CORS, health endpoint |
| `api.py` | Chat, settings, MCP admin, workers, dashboards, files |
| `agent.py` | ReAct + Supervisor-Worker graphs, streaming, approvals |
| `mcp_manager.py` | MCP sessions, tool refresh, schema/tool adaptation |
| `database.py` | SQLAlchemy models, migrations/seed behavior |
| `config.py` | Env-backed settings |
| `app_settings.py` | DB-backed app settings cache/upsert |
| `tool_visibility.py` / `tool_description.py` / `tool_approval.py` | Tool governance layers |

### 7.3 Frontend `web/`

| File/Dir | Purpose |
|---|---|
| `Dockerfile` | Multi-stage Next.js image |
| `package.json` | Frontend dependencies/scripts |
| `next.config.ts` | Standalone build/output config |
| `app/` | pages/components/contexts including settings and dashboards |

---

## 8. Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| Backend starts with no tools | MCP services unavailable at startup | Check `docker compose logs mcp-*`; backend refresh/retry path |
| `ConfigFileNotFound` or key path error | OCI config/key path mismatch in container | Ensure `.oci` is mounted and `key_file` resolves in container |
| Wallet not found | Wallet path missing or wrong mount | Verify host wallet path and `/wallet` mount |
| CORS errors in browser | `CORS_ORIGINS` missing actual frontend origin | Update `.env` and restart `app` |
| Frontend up but API calls fail | `API_URL` incorrect in `web` runtime | Set `API_URL=http://app:8000` (compose default) |
| Agentic MCP inaccessible externally on 8081 | Host mapping is `8083:8081` | Use host port `8083` when testing from host |
| Stale DB connection errors | Idle DB connections dropped upstream | Restart backend; keep pool pre-ping enabled |

Useful commands:

```bash
docker compose ps
docker compose logs -f app
docker compose logs -f mcp-nl2sql
docker compose logs -f mcp-agentic
docker compose restart app
```

---

## 9. Kubernetes Mapping (OKE)

This section maps local compose services to typical OKE Kubernetes objects.

| Component | K8s Workload | K8s Service | Container Port | Typical Service Port | Image (example) |
|---|---|---|---|---|---|
| `web` | `Deployment/web` | `Service/web` | `3000` | `3000` | `<ocir>/web:<tag>` |
| `app` | `Deployment/app` | `Service/app` | `8000` | `8000` | `<ocir>/app:<tag>` |
| `mcp-nl2sql` | `Deployment/mcp-nl2sql` | `Service/mcp-nl2sql` | `8082` | `8082` | `<ocir>/mcp-nl2sql:<tag>` |
| `mcp-agentic` | `Deployment/mcp-agentic` | `Service/mcp-agentic` | `8081` | `8081` | `<ocir>/mcp-agentic:<tag>` |

### 9.1 In-Cluster Endpoints

Recommended backend env values in OKE:

1. `ORACLE_WALLET_PATH=/wallet`
2. `ORACLE_NL2SQL_WALLET_PATH=/wallet`

Register MCP services in Settings -> MCP Servers with in-cluster URLs such as
`http://mcp-nl2sql:8082/sse` and `http://mcp-agentic:8081/sse`. For ADB-hosted
NL2SQL MCP, register a separate `streamable_http` server with token URL
username/password auth.

### 9.2 Config and Secrets Ownership

| Config Type | Suggested K8s Object | Typical Keys |
|---|---|---|
| Non-secret runtime config | `ConfigMap` | `BACKEND_URL`, `CORS_ORIGINS`, MCP URLs |
| Sensitive credentials | `Secret` | OCI config refs, DB users/passwords, wallet passwords, auth tokens |
| OCI and wallet files | Secret/CSI volume mount | mounted to `/root/.oci` and `/wallet` |
| Image pull auth | `imagePullSecret` | OCIR auth token |

### 9.3 Ingress Routing Pattern

1. Route browser traffic to `web` service.
2. Keep backend internal, or expose separate API host/path depending on ingress strategy.
3. Ensure frontend runtime points to backend service URL/path expected by your ingress design.
