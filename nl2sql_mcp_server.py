"""
NL2SQL MCP Server for Talk2Everything application.

Provides placeholder tools for natural-language-to-SQL operations on an Oracle database.
Tools can be expanded with real implementations (schema search, DDL, sample data,
and read-only SQL execution).
"""

from __future__ import annotations

import logging
import os
import re
import threading
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# Load .env.nl2sql for independent service configuration.
# Priority:
# 1. NL2SQL_CONFIG_PATH env var (if set)
# 2. .env.nl2sql in current working directory
# 3. .env.nl2sql in script directory (fallback for local dev)

_env_filename = ".env.nl2sql"
_custom_path = os.environ.get("NL2SQL_CONFIG_PATH")

if _custom_path:
    _env_path = Path(_custom_path)
else:
    # Try current directory first (deployment standard)
    _cwd_env = Path.cwd() / _env_filename
    if _cwd_env.exists():
        _env_path = _cwd_env
    else:
        # Fallback to script directory (local dev convenience)
        _env_path = Path(__file__).resolve().parent / _env_filename

if _env_path.exists():
    # logger not configured yet, use print for startup diag
    print(f"Loading configuration from {_env_path}")
    load_dotenv(_env_path)
else:
    print(f"Configuration file {_env_filename} not found. Relying on existing environment variables.")

import oracledb
from fastmcp import FastMCP

logger = logging.getLogger(__name__)

# --- Global Oracle connection pool (env-based) ---
_oracle_pool: oracledb.ConnectionPool | None = None
_oracle_pool_error: str | None = None  # Set when config present but pool creation failed
_oracle_pool_lock = threading.Lock()


def _get_oracle_pool() -> oracledb.ConnectionPool | None:
    """Return the global Oracle connection pool, creating it from env if needed. Returns None if not configured or on failure."""
    global _oracle_pool, _oracle_pool_error
    with _oracle_pool_lock:
        if _oracle_pool is not None:
            return _oracle_pool
        _oracle_pool_error = None
        dsn = (os.environ.get("ORACLE_NL2SQL_DSN") or "").strip()
        user = (os.environ.get("ORACLE_NL2SQL_USER") or "").strip()
        password = (os.environ.get("ORACLE_NL2SQL_PASSWORD") or "").strip()
        wallet_path = (os.environ.get("ORACLE_NL2SQL_WALLET_PATH") or "").strip()
        wallet_password = (os.environ.get("ORACLE_NL2SQL_WALLET_PASSWORD") or "").strip() or None
        if not dsn or not user or not password:
            return None
        # config_dir: where tnsnames.ora is found (required when DSN is a TNS alias).
        # With Oracle Wallet, tnsnames.ora is in the wallet directory.
        params = oracledb.PoolParams(
            min=1,
            max=5,
            wait_timeout=30000,      # Max 30s wait to acquire a connection (ms); raises if pool exhausted
            ping_interval=60,        # Ping idle connections every 60s to detect stale ones (Oracle ADB drops idle ~5min)
            wallet_location=wallet_path or None,
            config_dir=wallet_path or None,
            wallet_password=wallet_password,
        )
        try:
            _oracle_pool = oracledb.create_pool(
                user=user,
                password=password,
                dsn=dsn,
                params=params,
            )
            return _oracle_pool
        except Exception as e:
            logger.exception("Failed to create Oracle connection pool: %s", e)
            _oracle_pool_error = str(e)
            return None

# Create MCP server for NL2SQL / Talk2Everything
# Note: this FastMCP version does not support a description keyword argument.
mcp = FastMCP("NL2SQL")

_SUBJECT_AREA_TABLE_MAP = "NL2_SUBJECT_AREA_TABLE_MAP"
_SUBJECT_AREA_SIGNAL_LIB = "NL2_SUBJECT_AREA_SIGNAL_LIB"


# --- Tool 1: list_subject_areas (run first to check if question fits a known domain) ---

def _fetch_subject_areas(conn: oracledb.Connection) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT DISTINCT SUBJECT_AREA_NAME
        FROM {_SUBJECT_AREA_TABLE_MAP}
        WHERE IS_ACTIVE_FLAG = 'Y'
        ORDER BY SUBJECT_AREA_NAME
        """
    )
    rows = [str(row[0]) for row in cur.fetchall() if row and row[0]]
    cur.close()
    return rows


def _fetch_subject_area_mappings(conn: oracledb.Connection) -> dict[str, list[dict[str, str]]]:
    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT SUBJECT_AREA_NAME, TABLE_NAME, TABLE_ROLE
        FROM {_SUBJECT_AREA_TABLE_MAP}
        WHERE IS_ACTIVE_FLAG = 'Y'
        ORDER BY SUBJECT_AREA_NAME, DISPLAY_SEQUENCE, TABLE_NAME
        """
    )
    mappings: dict[str, list[dict[str, str]]] = {}
    for subject_area_name, table_name, table_role in cur.fetchall():
        subject_area = str(subject_area_name)
        mappings.setdefault(subject_area, []).append(
            {
                "table_name": str(table_name),
                "table_role": str(table_role or ""),
            }
        )
    cur.close()
    return mappings


def _fetch_subject_area_signals(conn: oracledb.Connection) -> list[dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT SUBJECT_AREA_NAME, SIGNAL_TYPE, SIGNAL_TEXT, SIGNAL_WEIGHT, SOURCE_TABLE_NAME, DISPLAY_SEQUENCE
        FROM {_SUBJECT_AREA_SIGNAL_LIB}
        WHERE IS_ACTIVE_FLAG = 'Y'
        ORDER BY SUBJECT_AREA_NAME, DISPLAY_SEQUENCE, SIGNAL_TEXT
        """
    )
    rows = [
        {
            "subject_area_name": str(subject_area_name),
            "signal_type": str(signal_type or ""),
            "signal_text": str(signal_text or ""),
            "signal_weight": float(signal_weight or 0),
            "source_table_name": str(source_table_name or ""),
            "display_sequence": int(display_sequence or 0),
        }
        for subject_area_name, signal_type, signal_text, signal_weight, source_table_name, display_sequence in cur.fetchall()
    ]
    cur.close()
    return rows

@mcp.tool()
def list_subject_areas() -> list[str]:
    """
    Returns the list of known subject areas (domains) in the data model.
    Use this as the first step before table search: check if the user's question
    fits a known pattern (e.g. Human Resources, Supply Chain Management, Finance).
    """
    pool = _get_oracle_pool()
    if pool is not None:
        try:
            conn = pool.acquire()
            try:
                subject_areas = _fetch_subject_areas(conn)
            finally:
                conn.close()
            if subject_areas:
                return subject_areas
        except Exception as e:
            logger.warning("list_subject_areas fallback due to metadata lookup failure: %s", e)
    return ["Ross IPO Inbound Planning & Optimization", "Finance", "Human Resources", "Supply Chain Management"]


# --- Tool 2: search_schema_objects ---

_SEARCH_STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "by",
    "for",
    "from",
    "in",
    "into",
    "is",
    "of",
    "on",
    "or",
    "show",
    "the",
    "to",
    "with",
}


def _tokenize_schema_query(text: str) -> list[str]:
    parts = re.split(r"[^a-z0-9]+", (text or "").lower())
    return [part for part in parts if len(part) >= 2 and part not in _SEARCH_STOP_WORDS]


_FALLBACK_SUBJECT_AREA_TABLE_MAP: dict[str, list[dict[str, str]]] = {
    "Ross IPO Inbound Planning & Optimization": [
        {"table_name": "IPO_DEMO_PURCHASE_ORDERS", "table_role": "Inbound purchase order fact"},
        {"table_name": "IPO_DEMO_DCS", "table_role": "Distribution center dimension"},
        {"table_name": "IPO_DEMO_VENDORS", "table_role": "Vendor dimension"},
        {"table_name": "IPO_DC_HEALTH", "table_role": "Distribution center capacity health"},
        {"table_name": "IPO_CONTROL_CENTER_DERI_7E034A", "table_role": "Control tower network status"},
        {"table_name": "IPO_PLANNER_SCENARIO_RUNS", "table_role": "Planner-led scenario run history, snapshot names, PO counts, changes, costs, and status"},
        {"table_name": "IPO_DEMO_SCENARIOS", "table_role": "Scenario header"},
        {"table_name": "IPO_DEMO_SCENARIO_ASSIGNMENTS", "table_role": "Scenario PO assignment recommendations"},
        {"table_name": "IPO_CONSTRAINT_POLICIES", "table_role": "Optimization constraints and guardrails"},
        {"table_name": "IPO_PUBLISH_READINESS", "table_role": "Publish readiness decision gate"},
        {"table_name": "IPO_WEATHER_INCIDENT_PO_ROWS", "table_role": "Weather incident daily short-horizon PO list; join to PO_18FE58 for SHIP_DATE date windows"},
        {"table_name": "IPO_WEATHER_INCIDENT_PO_18FE58", "table_role": "Weather incident PO ship-date and product details for short-horizon date filters"},
        {"table_name": "IPO_WEATHER_INCIDENT_AS_53FD9B", "table_role": "Weather incident reroute recommendations"},
        {"table_name": "IPO_NL2SQL_OBJECTS", "table_role": "Semantic table catalog"},
        {"table_name": "IPO_NL2SQL_COLUMNS", "table_role": "Semantic column catalog"},
    ],
    "Finance": [
        {"table_name": "AI_FCCS_RATIOS_V", "table_role": "Financial KPI and ratio view"},
        {"table_name": "AI_FCCS_ENTITY_VALUES_V", "table_role": "Entity-level financial values view"},
        {"table_name": "AI_FCCS_BUDGET_ACTUAL_V", "table_role": "Budget versus actual financials view"},
    ],
    "Human Resources": [
        {"table_name": "NL2_HR_LOCATION", "table_role": "HR location dimension"},
        {"table_name": "NL2_HR_DEPARTMENT", "table_role": "HR department dimension"},
        {"table_name": "NL2_HR_EMPLOYEE", "table_role": "HR employee dimension"},
        {"table_name": "NL2_HR_PAYROLL_MONTHLY", "table_role": "HR monthly payroll fact"},
        {"table_name": "NL2_HR_REQUISITION", "table_role": "HR recruiting requisition fact"},
    ],
    "Supply Chain Management": [
        {"table_name": "NL2_SC_SUPPLIER", "table_role": "Supply chain supplier dimension"},
        {"table_name": "NL2_SC_WAREHOUSE", "table_role": "Supply chain warehouse dimension"},
        {"table_name": "NL2_SC_PRODUCT", "table_role": "Supply chain product dimension"},
        {"table_name": "NL2_SC_PURCHASE_ORDER_LINE", "table_role": "Supply chain purchase order line fact"},
        {"table_name": "NL2_SC_INVENTORY_DAILY", "table_role": "Supply chain daily inventory fact"},
    ],
}


_FALLBACK_SUBJECT_AREA_SIGNAL_HINTS: dict[str, list[str]] = {
    "Ross IPO Inbound Planning & Optimization": [
        "ross ipo",
        "ross stores ipo",
        "inbound planning",
        "inbound optimization",
        "ipo portal",
        "ipo control center",
        "network status",
        "control tower",
        "purchase order",
        "open POs",
        "inbound units",
        "distribution center",
        "dc capacity",
        "dc health",
        "current assigned dc",
        "optimized dc",
        "vendor inbound volume",
        "flow packaway",
        "pre-ticket",
        "projected utilization",
        "over capacity",
        "under capacity",
        "scenario planning",
        "planner-led scenario runs",
        "planner led scenario runs",
        "scenarios I created",
        "user-initiated scenario runs",
        "execution history",
        "compare scenarios",
        "snapshot name",
        "POS by scenario",
        "balanced network",
        "scenario assignment",
        "transport cost",
        "estimated savings",
        "hard constraints",
        "publish readiness",
        "publish safe",
        "weather incident",
        "short horizon po window",
        "daily short horizon po window",
        "may 30 june 13",
        "ship date window",
        "inbound window bucket not date",
        "join po rows to po details",
        "cvdc",
        "azdc",
        "semantic catalog",
        "join hints",
    ],
    "Finance": [
        "finance",
        "financials",
        "revenue",
        "profit",
        "ebitda",
        "ebit",
        "budget",
        "actual",
        "variance",
        "cash flow",
        "debt",
        "ratio",
        "working capital",
        "balance sheet",
    ],
    "Human Resources": [
        "human resources",
        "hr",
        "employee",
        "headcount",
        "attrition",
        "turnover",
        "payroll",
        "compensation",
        "salary",
        "requisition",
        "hiring",
        "recruiting",
        "manager",
        "overtime",
    ],
    "Supply Chain Management": [
        "supply chain",
        "supplier",
        "vendor",
        "inventory",
        "warehouse",
        "purchase order",
        "stockout",
        "backorder",
        "lead time",
        "sku",
        "product",
        "freight",
        "receipt",
        "on hand",
    ],
}


def _score_subject_area_signal(question_lower: str, question_tokens: set[str], signal: dict[str, Any]) -> float:
    signal_text = str(signal.get("signal_text") or "").strip().lower()
    if not signal_text:
        return 0.0

    signal_tokens = set(_tokenize_schema_query(signal_text))
    overlap = question_tokens & signal_tokens
    phrase_match = signal_text in question_lower
    if not phrase_match and not overlap:
        return 0.0

    weight = float(signal.get("signal_weight") or 1.0)
    score = 0.0
    if phrase_match:
        score += weight * (2.6 if len(signal_tokens) > 1 else 2.0)
    if overlap:
        score += weight * (len(overlap) / max(len(signal_tokens), 1))
    return score


def _build_subject_area_candidates(
    question: str,
    signals: list[dict[str, Any]],
    mappings: dict[str, list[dict[str, str]]],
) -> list[dict[str, Any]]:
    question_lower = (question or "").strip().lower()
    question_tokens = set(_tokenize_schema_query(question))
    scores: dict[str, float] = {}
    matched_signals: dict[str, list[dict[str, Any]]] = {}

    for signal in signals:
        subject_area_name = str(signal.get("subject_area_name") or "").strip()
        if not subject_area_name:
            continue
        score = _score_subject_area_signal(question_lower, question_tokens, signal)
        if score <= 0:
            continue
        scores[subject_area_name] = scores.get(subject_area_name, 0.0) + score
        matched_signals.setdefault(subject_area_name, []).append(
            {
                "signal_text": str(signal.get("signal_text") or ""),
                "signal_type": str(signal.get("signal_type") or ""),
                "source_table_name": str(signal.get("source_table_name") or "") or None,
                "signal_weight": float(signal.get("signal_weight") or 0.0),
                "match_score": round(score, 3),
            }
        )

    if not scores:
        return []

    ranked = sorted(scores.items(), key=lambda item: (item[1], item[0]), reverse=True)
    total_score = sum(score for _, score in ranked) or ranked[0][1]
    candidates: list[dict[str, Any]] = []

    for subject_area_name, score in ranked[:3]:
        area_matches = sorted(
            matched_signals.get(subject_area_name, []),
            key=lambda item: (float(item.get("match_score") or 0), float(item.get("signal_weight") or 0), item.get("signal_text") or ""),
            reverse=True,
        )
        top_matches = area_matches[:8]
        matched_text = ", ".join(str(item.get("signal_text") or "") for item in top_matches[:4])
        candidates.append(
            {
                "subject_area_name": subject_area_name,
                "score": round(score, 3),
                "confidence": round(score / total_score, 3),
                "matched_signals": top_matches,
                "mapped_tables": mappings.get(subject_area_name, []),
                "reasoning": f"Matched {len(area_matches)} signals. Top evidence: {matched_text}" if matched_text else "Matched subject-area signals.",
            }
        )
    return candidates


def _fallback_determine_subject_area(question: str) -> dict[str, Any]:
    fallback_signals: list[dict[str, Any]] = []
    for subject_area_name, hints in _FALLBACK_SUBJECT_AREA_SIGNAL_HINTS.items():
        for display_sequence, hint in enumerate(hints, start=1):
            fallback_signals.append(
                {
                    "subject_area_name": subject_area_name,
                    "signal_type": "KEYWORD",
                    "signal_text": hint,
                    "signal_weight": 1.0,
                    "source_table_name": "",
                    "display_sequence": display_sequence,
                }
            )
    candidates = _build_subject_area_candidates(question, fallback_signals, _FALLBACK_SUBJECT_AREA_TABLE_MAP)
    return {
        "question": question,
        "best_match": candidates[0] if candidates else None,
        "candidates": candidates,
        "ambiguous": bool(len(candidates) > 1 and float(candidates[1].get("score") or 0) >= float(candidates[0].get("score") or 0) * 0.75) if candidates else False,
        "source": "fallback_library",
    }


def _fetch_subject_area_objects(conn: oracledb.Connection, subject_area_name: str) -> list[dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT m.SUBJECT_AREA_NAME,
               m.TABLE_NAME,
               m.TABLE_ROLE,
               m.DISPLAY_SEQUENCE,
               o.OBJECT_TYPE,
               NVL(tc.COMMENTS, '')
        FROM {_SUBJECT_AREA_TABLE_MAP} m
        LEFT JOIN USER_OBJECTS o
          ON o.OBJECT_NAME = m.TABLE_NAME
         AND o.OBJECT_TYPE IN ('TABLE', 'VIEW')
        LEFT JOIN USER_TAB_COMMENTS tc
          ON tc.TABLE_NAME = m.TABLE_NAME
         AND tc.TABLE_TYPE = o.OBJECT_TYPE
        WHERE m.IS_ACTIVE_FLAG = 'Y'
          AND UPPER(TRIM(m.SUBJECT_AREA_NAME)) = UPPER(TRIM(:subject_area_name))
        ORDER BY m.DISPLAY_SEQUENCE, m.TABLE_NAME
        """,
        subject_area_name=subject_area_name,
    )
    rows = [
        {
            "subject_area_name": str(found_subject_area_name or ""),
            "table_name": str(table_name or ""),
            "table_role": str(table_role or ""),
            "display_sequence": int(display_sequence or 0),
            "object_type": str(object_type or ""),
            "table_comment": str(table_comment or ""),
        }
        for found_subject_area_name, table_name, table_role, display_sequence, object_type, table_comment in cur.fetchall()
    ]
    cur.close()
    return rows


@mcp.tool()
def determine_subject_area(question: str) -> dict[str, Any]:
    """
    Determines the most likely subject area for a user's natural-language question.
    Uses a weighted library of keywords, KPI names, metric synonyms, business terms,
    and example questions to rank candidate subject areas and return the mapped tables.
    """
    normalized_question = (question or "").strip()
    if not normalized_question:
        return {
            "question": normalized_question,
            "best_match": None,
            "candidates": [],
            "ambiguous": False,
            "source": "input_validation",
            "error": "Question is empty.",
        }

    pool = _get_oracle_pool()
    if pool is None:
        return _fallback_determine_subject_area(normalized_question)

    try:
        conn = pool.acquire()
        try:
            signals = _fetch_subject_area_signals(conn)
            mappings = _fetch_subject_area_mappings(conn)
        finally:
            conn.close()
    except Exception as e:
        logger.warning("determine_subject_area fallback due to metadata lookup failure: %s", e)
        result = _fallback_determine_subject_area(normalized_question)
        result["warning"] = f"Fell back to in-code hints because metadata lookup failed: {e}"
        return result

    candidates = _build_subject_area_candidates(normalized_question, signals, mappings)
    if not candidates:
        return {
            "question": normalized_question,
            "best_match": None,
            "candidates": [],
            "ambiguous": False,
            "source": "signal_library",
            "warning": "No strong subject-area signal match found.",
        }

    return {
        "question": normalized_question,
        "best_match": candidates[0],
        "candidates": candidates,
        "ambiguous": bool(len(candidates) > 1 and float(candidates[1].get("score") or 0) >= float(candidates[0].get("score") or 0) * 0.75),
        "source": "signal_library",
    }


def _fetch_schema_catalog(conn: oracledb.Connection) -> list[dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT o.OBJECT_NAME, o.OBJECT_TYPE, NVL(tc.COMMENTS, '')
        FROM USER_OBJECTS o
        LEFT JOIN USER_TAB_COMMENTS tc
          ON tc.TABLE_NAME = o.OBJECT_NAME
         AND tc.TABLE_TYPE = o.OBJECT_TYPE
        WHERE o.OBJECT_TYPE IN ('TABLE', 'VIEW')
        ORDER BY o.OBJECT_NAME
        """
    )
    object_rows = cur.fetchall()
    cur.close()

    cur = conn.cursor()
    cur.execute(
        """
        SELECT c.TABLE_NAME, c.COLUMN_NAME, NVL(cc.COMMENTS, '')
        FROM USER_TAB_COLUMNS c
        LEFT JOIN USER_COL_COMMENTS cc
          ON cc.TABLE_NAME = c.TABLE_NAME
         AND cc.COLUMN_NAME = c.COLUMN_NAME
        ORDER BY c.TABLE_NAME, c.COLUMN_ID
        """
    )
    column_rows = cur.fetchall()
    cur.close()

    columns_by_table: dict[str, list[dict[str, str]]] = {}
    for table_name, column_name, comment in column_rows:
        columns_by_table.setdefault(str(table_name), []).append(
            {
                "column_name": str(column_name),
                "comment": str(comment or ""),
            }
        )

    catalog: list[dict[str, Any]] = []
    for object_name, object_type, comment in object_rows:
        name = str(object_name)
        catalog.append(
            {
                "table_name": name,
                "object_type": str(object_type),
                "table_comment": str(comment or ""),
                "columns": columns_by_table.get(name, []),
            }
        )
    return catalog


def _score_schema_entry(entry: dict[str, Any], query: str, tokens: list[str]) -> tuple[float, str]:
    table_name = str(entry.get("table_name") or "")
    table_name_lower = table_name.lower()
    table_comment = str(entry.get("table_comment") or "")
    table_comment_lower = table_comment.lower()
    columns = entry.get("columns") if isinstance(entry.get("columns"), list) else []

    score = 0.0
    matched_terms: list[str] = []
    matched_columns: list[str] = []

    normalized_query = " ".join(tokens)
    if normalized_query and normalized_query in table_name_lower:
        score += 8.0
    if normalized_query and normalized_query in table_comment_lower:
        score += 5.0

    for token in tokens:
        token_hit = False
        if token in table_name_lower:
            score += 5.0
            token_hit = True
        if token in table_comment_lower:
            score += 2.0
            token_hit = True
        for col in columns:
            column_name = str(col.get("column_name") or "")
            column_name_lower = column_name.lower()
            column_comment = str(col.get("comment") or "")
            column_comment_lower = column_comment.lower()
            if token in column_name_lower:
                score += 4.0
                token_hit = True
                if column_name not in matched_columns:
                    matched_columns.append(column_name)
            elif token in column_comment_lower:
                score += 1.5
                token_hit = True
                if column_name not in matched_columns:
                    matched_columns.append(column_name)
        if token_hit and token not in matched_terms:
            matched_terms.append(token)

    if not tokens and query.strip():
        if query.strip().lower() in table_name_lower:
            score += 5.0

    if score <= 0:
        return 0.0, ""

    normalized = min(1.0, score / max(8.0, len(tokens) * 6.0))
    reasoning_parts: list[str] = []
    if matched_terms:
        reasoning_parts.append(f"Matched terms: {', '.join(matched_terms[:4])}")
    if matched_columns:
        reasoning_parts.append(f"Relevant columns: {', '.join(matched_columns[:4])}")
    if table_comment:
        reasoning_parts.append(f"Comment hint: {table_comment[:80]}")
    if not reasoning_parts:
        reasoning_parts.append("Matched object name to the query.")
    return normalized, ". ".join(reasoning_parts)

@mcp.tool()
def search_schema_objects(subject_area_name: str) -> list[dict[str, Any]]:
    """
    Returns the tables or views mapped to a given subject area.

    Purpose: Resolve a subject area such as Finance, Human Resources, or Supply Chain Management
    to the schema objects configured for that domain.
    Input: subject_area_name (str) – e.g. "Finance", "Human Resources".
    Output: List of dicts with table_name, reasoning, object_type, and display ordering metadata.
    """
    normalized_subject_area_name = (subject_area_name or "").strip()
    if not normalized_subject_area_name:
        return []

    pool = _get_oracle_pool()
    if pool is None:
        fallback_rows = _FALLBACK_SUBJECT_AREA_TABLE_MAP.get(normalized_subject_area_name, [])
        return [
            {
                "subject_area_name": normalized_subject_area_name,
                "table_name": item["table_name"],
                "similarity_score": 1.0,
                "reasoning": f"Mapped from fallback subject-area configuration. {item['table_role']}",
                "object_type": "VIEW" if item["table_name"].startswith("AI_FCCS_") else "TABLE",
                "display_sequence": index,
            }
            for index, item in enumerate(fallback_rows, start=1)
        ]

    try:
        conn = pool.acquire()
        try:
            mapped_objects = _fetch_subject_area_objects(conn, normalized_subject_area_name)
        finally:
            conn.close()
    except Exception as e:
        logger.exception("search_schema_objects failed: %s", e)
        fallback_rows = _FALLBACK_SUBJECT_AREA_TABLE_MAP.get(normalized_subject_area_name, [])
        return [
            {
                "subject_area_name": normalized_subject_area_name,
                "table_name": item["table_name"],
                "similarity_score": 0.5,
                "reasoning": f"Fallback subject-area mapping after lookup error: {e}. {item['table_role']}",
                "object_type": "VIEW" if item["table_name"].startswith("AI_FCCS_") else "TABLE",
                "display_sequence": index,
            }
            for index, item in enumerate(fallback_rows, start=1)
        ]

    return [
        {
            "subject_area_name": row["subject_area_name"] or normalized_subject_area_name,
            "table_name": row["table_name"],
            "similarity_score": 1.0,
            "reasoning": row["table_role"] or row["table_comment"] or "Mapped from subject-area configuration.",
            "object_type": row["object_type"] or None,
            "display_sequence": row["display_sequence"],
        }
        for row in mapped_objects
        if row.get("table_name")
    ]


# --- Tool 3: get_table_metadata (Enhanced DDL) ---


def _format_data_type(row: dict[str, Any]) -> str:
    """Build a readable Oracle data type from ALL_TAB_COLUMNS row."""
    data_type = (row.get("DATA_TYPE") or "UNKNOWN").upper()
    if data_type in ("VARCHAR2", "CHAR", "RAW"):
        length = row.get("DATA_LENGTH")
        return f"{data_type}({length})" if length is not None else data_type
    if data_type in ("NUMBER", "FLOAT"):
        prec = row.get("DATA_PRECISION")
        scale = row.get("DATA_SCALE")
        if prec is not None:
            return f"NUMBER({prec},{scale})" if scale is not None else f"NUMBER({prec})"
        return "NUMBER"
    return data_type


def _wrap_text(text: str, width: int = 78) -> str:
    """Wrap long text at word boundaries for readability."""
    if not text or len(text) <= width:
        return text
    out: list[str] = []
    rest = text
    while rest:
        if len(rest) <= width:
            out.append(rest.strip())
            break
        chunk = rest[: width + 1]
        last_space = chunk.rfind(" ")
        if last_space > width // 2:
            line, rest = rest[:last_space], rest[last_space + 1 :].lstrip()
        else:
            line, rest = rest[:width], rest[width:].lstrip()
        out.append(line)
    return "\n".join(out)


def _read_lob_text(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "read"):
        try:
            return str(value.read() or "")
        except Exception:
            return ""
    return str(value)


def _fetch_semantic_table_metadata(conn: oracledb.Connection, table_name: str) -> dict[str, str]:
    cur = None
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT business_name,
                   subject_area,
                   grain,
                   description,
                   synonyms,
                   common_questions,
                   join_hints,
                   annotations,
                   nl2sql_prompt
            FROM IPO_NL2SQL_OBJECTS
            WHERE table_name = :tn
              AND run_id = (SELECT MAX(run_id) FROM IPO_MIGRATION_RUNS)
            """,
            tn=table_name,
        )
        row = cur.fetchone()
        if not row:
            return {}
        names = [d[0].lower() for d in cur.description]
        return {name: _read_lob_text(value).strip() for name, value in zip(names, row)}
    except Exception as e:
        logger.debug("No semantic table metadata for %s: %s", table_name, e)
        return {}
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass


def _fetch_semantic_column_metadata(conn: oracledb.Connection, table_name: str) -> dict[str, dict[str, str]]:
    cur = None
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT column_name,
                   business_name,
                   description,
                   semantic_type,
                   is_measure,
                   is_dimension,
                   is_identifier,
                   is_time,
                   default_aggregation,
                   unit,
                   synonyms,
                   examples,
                   annotations
            FROM IPO_NL2SQL_COLUMNS
            WHERE table_name = :tn
              AND run_id = (SELECT MAX(run_id) FROM IPO_MIGRATION_RUNS)
            """,
            tn=table_name,
        )
        names = [d[0].lower() for d in cur.description]
        rows: dict[str, dict[str, str]] = {}
        for row in cur.fetchall():
            item = {name: _read_lob_text(value).strip() for name, value in zip(names, row)}
            column_name = item.get("column_name", "").upper()
            if column_name:
                rows[column_name] = item
        return rows
    except Exception as e:
        logger.debug("No semantic column metadata for %s: %s", table_name, e)
        return {}
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass


def _semantic_flags(item: dict[str, str]) -> str:
    flags: list[str] = []
    if str(item.get("is_time") or "0") == "1":
        flags.append("time")
    if str(item.get("is_measure") or "0") == "1":
        flags.append("measure")
    if str(item.get("is_dimension") or "0") == "1":
        flags.append("dimension")
    if str(item.get("is_identifier") or "0") == "1":
        flags.append("identifier")
    semantic_type = item.get("semantic_type") or ""
    if semantic_type and semantic_type not in flags:
        flags.insert(0, semantic_type)
    return ", ".join(flags)


def _fetch_table_metadata(conn: oracledb.Connection, table_name: str) -> str:
    """Fetch metadata for one table and return a Markdown section. On error raises."""
    # A. Columns + comments
    cols_sql = """
        SELECT c.COLUMN_NAME, c.DATA_TYPE, c.DATA_LENGTH, c.DATA_PRECISION, c.DATA_SCALE, c.NULLABLE, cc.COMMENTS
        FROM ALL_TAB_COLUMNS c
        LEFT JOIN ALL_COL_COMMENTS cc ON c.OWNER = cc.OWNER AND c.TABLE_NAME = cc.TABLE_NAME AND c.COLUMN_NAME = cc.COLUMN_NAME
        WHERE c.TABLE_NAME = :tn AND c.OWNER = USER
        ORDER BY c.COLUMN_ID
    """
    cur = conn.cursor()
    cur.execute(cols_sql, tn=table_name)
    col_rows = [dict(zip([d[0] for d in cur.description], row)) for row in cur.fetchall()]
    cur.close()

    if not col_rows:
        raise ValueError(f"Table not found or no columns: {table_name}")

    # Table comment
    cur = conn.cursor()
    cur.execute(
        "SELECT COMMENTS FROM ALL_TAB_COMMENTS WHERE TABLE_NAME = :tn AND OWNER = USER",
        tn=table_name,
    )
    tab_comment_row = cur.fetchone()
    table_comment = (tab_comment_row[0] or "").strip() if tab_comment_row else ""
    cur.close()

    semantic_table = _fetch_semantic_table_metadata(conn, table_name)
    semantic_columns = _fetch_semantic_column_metadata(conn, table_name)

    # B. Constraints P and R
    cur = conn.cursor()
    cur.execute(
        """
        SELECT CONSTRAINT_NAME, CONSTRAINT_TYPE, R_OWNER, R_CONSTRAINT_NAME
        FROM ALL_CONSTRAINTS
        WHERE TABLE_NAME = :tn AND OWNER = USER AND CONSTRAINT_TYPE IN ('P','R')
        ORDER BY CONSTRAINT_TYPE, CONSTRAINT_NAME
        """,
        tn=table_name,
    )
    constraint_rows = [dict(zip([d[0] for d in cur.description], row)) for row in cur.fetchall()]
    cur.close()

    # C. FK column -> parent table.column
    cur = conn.cursor()
    cur.execute(
        """
        SELECT child.COLUMN_NAME AS CHILD_COL, parent_ac.TABLE_NAME AS PARENT_TABLE, parent_cc.COLUMN_NAME AS PARENT_COL
        FROM ALL_CONSTRAINTS child_ac
        JOIN ALL_CONS_COLUMNS child ON child_ac.OWNER = child.OWNER AND child_ac.CONSTRAINT_NAME = child.CONSTRAINT_NAME
        JOIN ALL_CONSTRAINTS parent_ac ON child_ac.R_OWNER = parent_ac.OWNER AND child_ac.R_CONSTRAINT_NAME = parent_ac.CONSTRAINT_NAME
        JOIN ALL_CONS_COLUMNS parent_cc ON parent_ac.OWNER = parent_cc.OWNER AND parent_ac.CONSTRAINT_NAME = parent_cc.CONSTRAINT_NAME AND child.POSITION = parent_cc.POSITION
        WHERE child_ac.TABLE_NAME = :tn AND child_ac.OWNER = USER AND child_ac.CONSTRAINT_TYPE = 'R'
        ORDER BY child.CONSTRAINT_NAME, child.POSITION
        """,
        tn=table_name,
    )
    fk_rows = [dict(zip([d[0] for d in cur.description], row)) for row in cur.fetchall()]
    cur.close()

    # D. Annotations (Oracle 23c+; view may not exist)
    annotation_rows: list[dict[str, Any]] = []
    annotations_available = True
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT COLUMN_NAME, ANNOTATION_NAME, ANNOTATION_VALUE
            FROM ALL_ANNOTATIONS_USAGE
            WHERE OBJECT_NAME = :tn AND OBJECT_TYPE = 'TABLE'
            ORDER BY COLUMN_NAME NULLS FIRST, ANNOTATION_NAME
            """,
            tn=table_name,
        )
        annotation_rows = [dict(zip([d[0] for d in cur.description], row)) for row in cur.fetchall()]
        cur.close()
    except oracledb.DatabaseError:
        annotations_available = False  # View not available (e.g. pre-23c)

    table_anns = [a for a in annotation_rows if a.get("COLUMN_NAME") is None]
    col_anns: dict[str, list[dict[str, Any]]] = {}
    for a in annotation_rows:
        if a.get("COLUMN_NAME") is not None:
            col = a["COLUMN_NAME"]
            col_anns.setdefault(col, []).append(a)

    # Build Markdown (human-readable, neatly formatted with explicit headings)
    lines = [
        "",
        f"**Table Name:** {table_name}",
        "",
    ]
    if table_comment:
        wrapped = _wrap_text(table_comment)
        lines.append("**Table Description:**")
        lines.append("")
        for para in wrapped.split("\n"):
            lines.append(para)
        lines.append("")
    if semantic_table:
        lines.append("**Semantic Catalog Guidance:**")
        lines.append("")
        semantic_fields = [
            ("Business name", "business_name"),
            ("Subject area", "subject_area"),
            ("Grain", "grain"),
            ("Description", "description"),
            ("Join hints", "join_hints"),
            ("NL2SQL prompt", "nl2sql_prompt"),
            ("Synonyms", "synonyms"),
            ("Common questions", "common_questions"),
        ]
        for label, key in semantic_fields:
            value = semantic_table.get(key, "")
            if value:
                lines.append(f"- **{label}:** {_wrap_text(value, 120)}")
        lines.append("")
    if annotations_available and table_anns:
        lines.append("**Table Annotations:**")
        lines.append("")
        for a in table_anns:
            lines.append(f"- {a.get('ANNOTATION_NAME')} = {a.get('ANNOTATION_VALUE') or '(empty)'}")
        lines.append("")
    lines.append("**Column Metadata:**")
    lines.append("")
    # Build table so each row is on its own line; wrap in code block so UI preserves newlines
    table_rows = [
        "Column Name | Data Type | Nullable | Description | Annotations",
        "------------|-----------|----------|------------|-------------",
    ]
    for r in col_rows:
        name = r.get("COLUMN_NAME") or ""
        dtype = _format_data_type(r)
        nullable = (r.get("NULLABLE") or "Y").upper()
        nullable_h = "No" if nullable == "N" else "Yes"
        comment_raw = (r.get("COMMENTS") or "").replace("\n", " ").strip()
        semantic = semantic_columns.get(str(name).upper(), {})
        semantic_parts: list[str] = []
        if semantic.get("description") and semantic.get("description") != comment_raw:
            semantic_parts.append(semantic["description"])
        flags = _semantic_flags(semantic)
        if flags:
            semantic_parts.append(f"Semantic role: {flags}")
        if semantic.get("default_aggregation"):
            semantic_parts.append(f"Default aggregation: {semantic['default_aggregation']}")
        if semantic.get("unit"):
            semantic_parts.append(f"Unit: {semantic['unit']}")
        if semantic.get("examples"):
            semantic_parts.append(f"Examples: {semantic['examples']}")
        if semantic_parts:
            comment_raw = " ".join(part for part in [comment_raw, *semantic_parts] if part)
        comment = comment_raw if comment_raw else "(No description)"
        comment_esc = comment.replace("|", "(pipe)")  # keep table columns intact if description contains |
        if not annotations_available:
            ann_cell = "N/A"
        else:
            anns = col_anns.get(name, [])
            if not anns:
                ann_cell = "-"
            else:
                parts = [f"{a.get('ANNOTATION_NAME')}={a.get('ANNOTATION_VALUE') or '(empty)'}" for a in anns]
                ann_cell = ", ".join(parts).replace("|", "(pipe)")
        table_rows.append(f"{name} | {dtype} | {nullable_h} | {comment_esc} | {ann_cell}")
    lines.append("```")
    lines.append("\n".join(table_rows))
    lines.append("```")
    lines.append("")
    lines.append("---")
    lines.append("")

    pk_constraints = [r for r in constraint_rows if (r.get("CONSTRAINT_TYPE") or "") == "P"]
    if pk_constraints:
        lines.append("### Primary key")
        lines.append("")
        for r in pk_constraints:
            cname = r.get("CONSTRAINT_NAME") or ""
            # PK columns for this constraint
            cur = conn.cursor()
            cur.execute(
                "SELECT COLUMN_NAME FROM ALL_CONS_COLUMNS WHERE OWNER = USER AND CONSTRAINT_NAME = :cn ORDER BY POSITION",
                cn=cname,
            )
            pk_cols = [row[0] for row in cur.fetchall()]
            cur.close()
            lines.append(f"- **{cname}**: {', '.join(pk_cols)}")
        lines.append("")
        lines.append("---")
        lines.append("")

    if fk_rows:
        lines.append("### Foreign keys")
        lines.append("")
        for r in fk_rows:
            child_col = r.get("CHILD_COL") or ""
            parent_t = r.get("PARENT_TABLE") or ""
            parent_c = r.get("PARENT_COL") or ""
            lines.append(f"- `{child_col}` → **{parent_t}.{parent_c}**")
        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)


@mcp.tool()
def get_table_metadata(table_names: str) -> str:
    """
    Retrieves detailed structural information, foreign keys, and annotations for
    specific tables to help the LLM write correct SQL.
    Input: comma-separated list of table names (string). Output: structured text/markdown (columns, types, relationships).
    """
    if not table_names:
        return "No tables requested."

    pool = _get_oracle_pool()
    if pool is None:
        if _oracle_pool_error:
            return f"Could not connect to Oracle: {_oracle_pool_error}"
        return (
            "Oracle is not configured. Set environment variables: "
            "**ORACLE_NL2SQL_DSN**, **ORACLE_NL2SQL_USER**, **ORACLE_NL2SQL_PASSWORD** "
            "(and optionally **ORACLE_NL2SQL_WALLET_PATH**, **ORACLE_NL2SQL_WALLET_PASSWORD** for wallet/mTLS)."
        )

    # Support both comma-separated string and list-like values defensively.
    if isinstance(table_names, str):
        raw_names = [
            part.strip()
            for part in table_names.split(",")
            if part.strip()
        ]
    elif isinstance(table_names, list):
        raw_names = [(str(name) or "").strip() for name in table_names if str(name).strip()]
    else:
        raw_names = [str(table_names).strip()] if str(table_names).strip() else []

    if not raw_names:
        return "No tables requested."

    sections: list[str] = []
    for raw_name in raw_names:
        table_name = (raw_name or "").strip().upper()
        if not table_name:
            continue
        try:
            conn = pool.acquire()
            try:
                section = _fetch_table_metadata(conn, table_name)
                sections.append(section)
            finally:
                conn.close()
        except Exception as e:
            sections.append(f"## Table: {table_name}\n\n*Error: table not found or no access.* ({e})")

    if not sections:
        return "No valid table names provided."
    return "\n\n---\n\n".join(sections)


# --- Tool 4: get_sample_data ---

SAMPLE_DATA_GUIDANCE = (
    "Dates in this sample are formatted as ISO strings (YYYY-MM-DD) for JSON compatibility. "
    "In generated Oracle SQL, you MUST treat these columns as DATE/TIMESTAMP types and use "
    "TO_DATE() or ANSI date literals (DATE '2023-01-01'). DO NOT compare them as raw strings."
)


def _serialize_cell(value: Any) -> Any:
    """Make a cell value JSON-serializable: dates to ISO strings, Decimal to int/float."""
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    return value


@mcp.tool()
def get_sample_data(table_name: str, limit: int = 3) -> dict[str, Any]:
    """
    Fetches actual row values from a table to resolve ambiguity (e.g. is 'Country'
    stored as 'USA' or 'US'?). Use before writing or refining SQL.
    """
    raw = (table_name or "").strip()
    if not re.match(r"^[A-Za-z0-9_]+$", raw):
        return {
            "data": [],
            "guidance": SAMPLE_DATA_GUIDANCE,
            "error": "Invalid table name: only letters, numbers, and underscores allowed.",
        }
    table_name = raw.upper()
    limit = max(1, min(int(limit), 100))

    pool = _get_oracle_pool()
    if pool is None:
        err = _oracle_pool_error or "Oracle is not configured."
        return {"data": [], "guidance": SAMPLE_DATA_GUIDANCE, "error": err}

    try:
        conn = pool.acquire()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT COLUMN_NAME FROM ALL_TAB_COLUMNS
                WHERE TABLE_NAME = :tn AND OWNER = USER
                  AND DATA_TYPE NOT IN ('BLOB', 'CLOB', 'NCLOB', 'BFILE', 'LONG')
                ORDER BY COLUMN_ID
                """,
                tn=table_name,
            )
            col_rows = cur.fetchall()
            cur.close()
            if not col_rows:
                return {
                    "data": [],
                    "guidance": SAMPLE_DATA_GUIDANCE,
                    "error": "Table not found or no non-LOB columns.",
                }
            cols = [r[0] for r in col_rows]
            col_list = ", ".join(f'"{c}"' for c in cols)
            sql = f"SELECT {col_list} FROM {table_name} FETCH FIRST :lim ROWS ONLY"
            cur = conn.cursor()
            cur.execute(sql, lim=limit)
            rows_data = cur.fetchall()
            col_names = [d[0] for d in cur.description]
            cur.close()
            data = [
                {col_names[i]: _serialize_cell(val) for i, val in enumerate(row)}
                for row in rows_data
            ]
            return {"data": data, "guidance": SAMPLE_DATA_GUIDANCE}
        finally:
            conn.close()
    except Exception as e:
        logger.exception("get_sample_data failed: %s", e)
        return {
            "data": [],
            "guidance": SAMPLE_DATA_GUIDANCE,
            "error": str(e),
        }


# --- Tool 5: execute_read_only_sql ---

_READ_ONLY_FORBIDDEN = re.compile(
    r"(?i)\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|GRANT|REVOKE|EXECUTE)\b"
)


def _validate_read_only_sql(sql: str) -> str | None:
    """Return None if the query passes read-only checks; otherwise a short reason string."""
    s = (sql or "").strip()
    if not s:
        return "query is empty"
    if ";" in sql:
        return "semicolon not allowed (statement chaining forbidden)"
    if not re.search(r"^\s*(SELECT|WITH)\s", sql, re.IGNORECASE):
        return "must start with SELECT or WITH"
    if _READ_ONLY_FORBIDDEN.search(sql):
        return "read-only violation: forbidden keyword"
    return None


@mcp.tool()
def execute_read_only_sql(sql_query: str) -> dict[str, Any]:
    """
    Safely executes read-only SQL and returns results. Only SELECT and WITH
    queries are allowed; results are automatically capped at 25 rows by the tool.
    DO NOT add FETCH FIRST, ROWNUM, or LIMIT clauses to restrict rows — the tool
    handles the cap. Returns a JSON result set or a structured error message for
    LLM self-correction.
    """
    sql = (sql_query or "").strip()
    validation_fail = _validate_read_only_sql(sql_query)
    if validation_fail is not None:
        return {
            "status": "error",
            "code": None,
            "message": f"Read-only check failed: {validation_fail}",
        }

    pool = _get_oracle_pool()
    if pool is None:
        return {
            "status": "error",
            "code": None,
            "message": _oracle_pool_error or "Oracle is not configured.",
        }

    try:
        conn = pool.acquire()
        try:
            cur = conn.cursor()
            cur.execute(sql)
            rows = cur.fetchmany(25)
            col_names = [d[0] for d in cur.description] if cur.description else []
            cur.close()
            data = [
                {col_names[i]: _serialize_cell(val) for i, val in enumerate(row)}
                for row in rows
            ]
            return {"status": "ok", "columns": col_names, "data": data}
        finally:
            conn.close()
    except oracledb.Error as e:
        code: Any = None
        message = str(e)
        if len(e.args) > 0:
            obj = e.args[0]
            if hasattr(obj, "code"):
                code = obj.code
            if hasattr(obj, "message"):
                message = obj.message
        return {"status": "error", "code": code, "message": message}


if __name__ == "__main__":
    # Run with SSE on a dedicated port for Talk2Everything (e.g. 8082 to avoid clashing with Agentic Tools on 8081)
    # Stateless HTTP avoids Docket-backed session storage, which is unnecessary
    # for this local SSE deployment and can fail when transitive redis shims drift.
    host = os.environ["NL2SQL_MCP_HOST"]
    port = int(os.environ["NL2SQL_MCP_PORT"])
    mcp.run(transport="sse", host=host, port=port, stateless_http=True)
