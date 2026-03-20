"""
Layer 2 – SELECT-only SQL validation for the SQL Sandbox.

Used by the direct-execution endpoint (POST /api/sql/execute)
to reject dangerous queries *before* they reach the MCP server.

The NL2SQL MCP server has its own `_validate_read_only_sql()` (Layer 3),
which acts as a second, independent gate.
"""

import re

_FORBIDDEN_KEYWORDS = re.compile(
    r"(?i)\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|GRANT|REVOKE|EXECUTE|MERGE|CREATE)\b"
)

_SELECT_OR_WITH = re.compile(r"^\s*(SELECT|WITH)\s", re.IGNORECASE)


def normalize_read_only_sql(sql: str) -> str:
    """Trim harmless trailing semicolons while preserving statement content."""
    s = (sql or "").strip()
    while s.endswith(";"):
        s = s[:-1].rstrip()
    return s


def validate_read_only_sql(sql: str) -> str | None:
    """Return ``None`` if *sql* is a safe SELECT query; otherwise a short rejection reason."""
    s = normalize_read_only_sql(sql)
    if not s:
        return "query is empty"
    if ";" in s:
        return "semicolons not allowed (statement chaining)"
    if not _SELECT_OR_WITH.search(s):
        return "must start with SELECT or WITH"
    if _FORBIDDEN_KEYWORDS.search(s):
        return "forbidden keyword detected"
    return None
