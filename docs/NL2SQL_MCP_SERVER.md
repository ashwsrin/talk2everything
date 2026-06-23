# NL2SQL MCP Server (Talk2Everything)

NL2SQL MCP server for Talk2Everything, implemented with **FastMCP** and designed for Oracle-backed analytics workflows.

This server runs as an MCP endpoint (SSE) and exposes tools for:

1. schema discovery,
2. metadata inspection,
3. sample-data retrieval,
4. read-only SQL execution.

Statistical insight generation and Vega-Lite spec generation now live in the Agentic Tools MCP
so the NL2SQL surface can be replaced by the ADB-hosted MCP server without losing app-side
post-processing helpers.

## Current Tool Catalog

| Tool | Purpose | Inputs | Output |
|---|---|---|---|
| `list_subject_areas` | Domain discovery starter step | none | `list[str]` |
| `search_schema_objects` | Find candidate tables for a user query | `query: str` | `list[dict]` (`table_name`, `similarity_score`, `reasoning`) |
| `get_table_metadata` | Rich table metadata (columns, comments, PK/FK, annotations when available) | `table_names: str` (comma-separated table names) | markdown text |
| `get_sample_data` | Sample rows for value validation and SQL drafting | `table_name: str`, `limit: int = 3` | `dict` with `data`, `guidance`, optional `error` |
| `execute_read_only_sql` | Execute safe read-only SQL | `sql_query: str` | `dict` (`status`, `columns`, `data`, `row_count`, `row_limit`, `truncated`, optional `message`) or structured error |

## Important Runtime Limits and Guardrails

1. **Sample data row limit:** clamped to `1..100`.
2. **SQL result row cap:** `execute_read_only_sql` probes for one extra row, returns up to `100` rows, and sets `truncated: true` with a user-facing `message` when more records exist.
3. **Full-result export:** capped NL2SQL and SQL Sandbox queries can be exported to `.csv.gz` through the application API. The app schedules an ADB job in the `NL2SQL` schema and streams completed files through the backend.
3. **Read-only SQL checks:**
   - must start with `SELECT` or `WITH`,
   - semicolons are blocked,
   - mutation/DDL keywords are blocked (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `TRUNCATE`, `GRANT`, `REVOKE`, `EXECUTE`).
4. **Sample-data safety:** table names are restricted to `[A-Za-z0-9_]` and LOB columns are excluded.
5. `list_subject_areas` and `search_schema_objects` currently return placeholder/stub outputs and are intended to be replaced with domain-aware implementations.
6. `get_table_metadata` is defined as comma-separated string input, and also tolerates list-like input defensively.

## Environment Configuration

The server loads configuration from `.env.nl2sql` using this precedence:

1. `NL2SQL_CONFIG_PATH` (if set),
2. `.env.nl2sql` in current working directory,
3. `.env.nl2sql` next to `nl2sql_mcp_server.py`.

Key variables:

```env
# Oracle connection (required)
ORACLE_NL2SQL_DSN=<dsn_or_tns_alias>
ORACLE_NL2SQL_USER=<user>
ORACLE_NL2SQL_PASSWORD=<password>

# Wallet/mTLS (optional but typical for ADB)
ORACLE_NL2SQL_WALLET_PATH=/wallet
ORACLE_NL2SQL_WALLET_PASSWORD=<wallet_password>
```

Notes:

1. The server uses an Oracle connection pool (`min=1`, `max=5`).
2. If Oracle config is missing/invalid, tools return structured error text instead of crashing the process.

## Run Locally

From repo root:

```bash
python nl2sql_mcp_server.py
```

Default runtime:

- transport: `sse`
- host: `0.0.0.0`
- port: `8082`
- MCP endpoint URL: `http://localhost:8082/sse`

## Register in Talk2Everything

In Settings -> MCP Servers:

1. Add server
2. Name: `NL2SQL` (recommended)
3. Transport: `sse`
4. URL: `http://localhost:8082/sse` (or service URL in your environment)
5. Enable server and refresh tools
6. Optionally set server `system_instruction` and per-tool visibility/approval rules

For the ADB-hosted MCP endpoint, add a separate MCP server entry rather than
overriding the `NL2SQL` entry in `.env`:

1. Name: for example `ADB_NL2SQL`
2. Transport: `streamable_http`
3. URL: ADB MCP database endpoint
4. Authentication: `Token URL with username/password`
5. Token URL: ADB MCP `/token` endpoint
6. Username: `NL2SQL`
7. Password: NL2SQL database password
8. Grant Type: `password`
9. Request Format: `JSON body`

The Settings -> MCP Servers table is the source of truth for MCP URLs and auth.
The legacy self-hosted NL2SQL SSE server and the ADB-hosted MCP server can coexist
as separate entries; include whichever one should be visible to the LLM.

## Expected NL2SQL Workflow

Recommended agent flow:

1. `list_subject_areas`
2. `determine_subject_area`
3. `search_schema_objects`
4. `get_table_metadata`
5. `get_sample_data`
6. `execute_read_only_sql`

## Full-result CSV exports

Run `scripts/adb_nl2sql_export_jobs.sql` as the `NL2SQL` schema owner to install:

- `NL2SQL_EXPORT_JOBS`
- `NL2SQL_EXPORT_PKG`
- one-time `DBMS_SCHEDULER` export jobs

The package uses `DBMS_CLOUD.EXPORT_DATA` with the schema-local credential
`OCI$RESOURCE_PRINCIPAL`. Create that credential in the `NL2SQL` schema before
using exports. The backend submits validated read-only SQL plus a full Object
Storage URI; the database job executes the SQL in `NL2SQL` and writes gzip CSV
to the configured bucket.

Default backend export settings:

| Setting | Default |
| --- | --- |
| `NL2SQL_EXPORT_ENABLED` | `true` |
| `NL2SQL_EXPORT_REGION` | `ap-hyderabad-1` |
| `NL2SQL_EXPORT_BUCKET` | `talk2everything` |
| `NL2SQL_EXPORT_OBJECT_PREFIX` | `nl2sql-exports` |
| `NL2SQL_EXPORT_RETENTION_DAYS` | `7` |
| `NL2SQL_EXPORT_PACKAGE_OWNER` | `NL2SQL` |
| `NL2SQL_EXPORT_CREDENTIAL_NAME` | `OCI$RESOURCE_PRINCIPAL` |
| `NL2SQL_EXPORT_NAMESPACE` | empty, resolved by backend OCI SDK |

Downloads are backend-authenticated streams from Object Storage; no
pre-authenticated URL is exposed to the browser. The backend identity also needs
Object Storage read/delete permission for the configured bucket.
7. `analyze_data_insights` from Agentic Tools MCP, when interpretation is needed
8. `generate_vega_spec` from Agentic Tools MCP, when a chart is requested

## Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| Tools return Oracle-not-configured error | Missing NL2SQL env vars | Set `ORACLE_NL2SQL_*` correctly |
| Connection failures | Wallet path/password or DSN issue | Validate wallet mount/path and credentials |
| No tools in UI | MCP server not reachable from backend | Verify URL/port and backend network reachability |
| SQL rejected by tool | Query violates read-only checks | Use single `SELECT`/`WITH` query without semicolon/DDL/DML |
| Empty/partial chart output | Large dataset truncated | Check chart `meta` in returned spec; pre-aggregate if needed |
