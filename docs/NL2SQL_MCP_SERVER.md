# NL2SQL MCP Server (Talk2Everything)

NL2SQL MCP server for Talk2Everything, implemented with **FastMCP** and designed for Oracle-backed analytics workflows.

This server runs as an MCP endpoint (SSE) and exposes tools for:

1. schema discovery,
2. metadata inspection,
3. sample-data retrieval,
4. read-only SQL execution,
5. statistical insight generation,
6. Vega-Lite spec generation.

## Current Tool Catalog

| Tool | Purpose | Inputs | Output |
|---|---|---|---|
| `list_subject_areas` | Domain discovery starter step | none | `list[str]` |
| `search_schema_objects` | Find candidate tables for a user query | `query: str` | `list[dict]` (`table_name`, `similarity_score`, `reasoning`) |
| `get_table_metadata` | Rich table metadata (columns, comments, PK/FK, annotations when available) | `table_names: str` (comma-separated table names) | markdown text |
| `get_sample_data` | Sample rows for value validation and SQL drafting | `table_name: str`, `limit: int = 3` | `dict` with `data`, `guidance`, optional `error` |
| `execute_read_only_sql` | Execute safe read-only SQL | `sql_query: str` | `dict` (`status`, `columns`, `data`) or structured error |
| `analyze_data_insights` | Statistical summary, anomalies, trend, correlations | `data_rows: list[dict] or str`, `user_question: str` | markdown report string |
| `generate_vega_spec` | Build Vega-Lite v5 spec for common chart patterns | `data`, `chart_type`, `x_field`, `y_field`, optional `title`, `category_field`, `secondary_y_field` | Vega-Lite JSON string |

## Important Runtime Limits and Guardrails

1. **Sample data row limit:** clamped to `1..100`.
2. **SQL result row cap:** `execute_read_only_sql` returns up to `100` rows.
3. **Chart data cap:** `generate_vega_spec` includes up to `2000` rows and marks truncation in `meta`.
4. **Read-only SQL checks:**
   - must start with `SELECT` or `WITH`,
   - semicolons are blocked,
   - mutation/DDL keywords are blocked (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `TRUNCATE`, `GRANT`, `REVOKE`, `EXECUTE`).
5. **Sample-data safety:** table names are restricted to `[A-Za-z0-9_]` and LOB columns are excluded.
6. `list_subject_areas` and `search_schema_objects` currently return placeholder/stub outputs and are intended to be replaced with domain-aware implementations.
7. `get_table_metadata` is defined as comma-separated string input, and also tolerates list-like input defensively.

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

## Expected NL2SQL Workflow

Recommended agent flow:

1. `list_subject_areas`
2. `search_schema_objects`
3. `get_table_metadata`
4. `get_sample_data`
5. `execute_read_only_sql`
6. `analyze_data_insights`
7. `generate_vega_spec` (if chart requested)

## Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| Tools return Oracle-not-configured error | Missing NL2SQL env vars | Set `ORACLE_NL2SQL_*` correctly |
| Connection failures | Wallet path/password or DSN issue | Validate wallet mount/path and credentials |
| No tools in UI | MCP server not reachable from backend | Verify URL/port and backend network reachability |
| SQL rejected by tool | Query violates read-only checks | Use single `SELECT`/`WITH` query without semicolon/DDL/DML |
| Empty/partial chart output | Large dataset truncated | Check chart `meta` in returned spec; pre-aggregate if needed |
