"""
NL2SQL MCP Server for Talk2Everything application.

Provides placeholder tools for natural-language-to-SQL operations on an Oracle database.
Tools can be expanded with real implementations (schema search, DDL, sample data,
read-only SQL execution, insights, and Vega-Lite chart generation).
"""

from __future__ import annotations

import logging
import os
import re
import threading
from datetime import date, datetime
from decimal import Decimal
import json
from pathlib import Path
from typing import Any, Literal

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
import numpy as np
import pandas as pd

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
    return ["Finance", "Human Resources", "Supply Chain Management"]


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
    queries are allowed; results are automatically capped at 100 rows by the tool.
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
            rows = cur.fetchmany(100)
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


# --- Tool 6: analyze_data_insights ---

def _build_data_briefing(df: pd.DataFrame, numeric_cols: list[str], date_cols: list[str]) -> str:
    """Build the Markdown Data Briefing from a prepared DataFrame and column lists."""
    lines = ["### AUTOMATED DATA ANALYSIS REPORT", ""]
    n_rows, n_cols = df.shape
    lines.append("**1. Overview:**")
    lines.append(f"- {n_rows} records analyzed.")
    lines.append(f"- Columns: {', '.join(df.columns.tolist())}.")
    lines.append("")

    # Section 2: Key Statistics (numeric only)
    lines.append("**2. Key Statistics:**")
    if not numeric_cols:
        lines.append("No numeric columns for statistics.")
    else:
        desc = df[numeric_cols].describe()
        header = "| Column | Count | Mean | Std Dev | Min | 25% | 50% | 75% | Max |"
        sep = "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |"
        lines.append(header)
        lines.append(sep)
        for col in numeric_cols:
            r = desc[col]
            count = int(r.get("count", 0))
            mean = r.get("mean", np.nan)
            std = r.get("std", np.nan)
            mn = r.get("min", np.nan)
            p25 = r.get("25%", np.nan)
            p50 = r.get("50%", np.nan)
            p75 = r.get("75%", np.nan)
            mx = r.get("max", np.nan)
            def _fmt(x: float) -> str:
                if np.isnan(x):
                    return "—"
                if abs(x) >= 1e4 or (abs(x) < 0.01 and x != 0):
                    return f"{x:.2e}"
                return f"{x:.2f}"
            lines.append(
                f"| {col} | {count} | {_fmt(mean)} | {_fmt(std)} | {_fmt(mn)} | {_fmt(p25)} | {_fmt(p50)} | {_fmt(p75)} | {_fmt(mx)} |"
            )
    lines.append("")

    # Section 3: Anomalies (Z-score > 3)
    lines.append("**3. Anomalies Detected (Z-Score > 3):**")
    # per_col: col -> (total_count, list of (row_id, value, z, context) up to 5 examples)
    per_col_outliers: dict[str, tuple[int, list[tuple[int, float, float, str]]]] = {}
    for col in numeric_cols:
        s = df[col]
        mean, std = s.mean(), s.std()
        if std == 0 or np.isnan(std):
            continue
        z = (s - mean) / std
        mask = np.abs(z) > 3
        indices = np.where(mask)[0]
        total = len(indices)
        examples: list[tuple[int, float, float, str]] = []
        for idx in indices[:5]:
            row_id = int(idx)
            val = float(s.iloc[idx])
            z_val = float(z.iloc[idx])
            context_parts = [
                f"{c}={df[c].iloc[idx]}"
                for c in df.columns
                if c != col and df[c].iloc[idx] is not None and pd.notna(df[c].iloc[idx])
            ][:5]
            context = ", ".join(str(p) for p in context_parts) if context_parts else "—"
            examples.append((row_id, val, z_val, context))
        if total > 0:
            per_col_outliers[col] = (total, examples)
    if not per_col_outliers:
        lines.append("No significant anomalies detected (Z-Score > 3).")
    else:
        for col, (total, examples) in per_col_outliers.items():
            lines.append(f"- **{col}:** {total} outlier(s) found.")
            for row_id, val, z_val, context in examples:
                lines.append(f"  - Row {row_id}: Value = {val:.2f} (Z-Score: {z_val:.2f}). Context: {context}.")
    lines.append("")

    # Section 4: Trends (time series)
    lines.append("**4. Time Series Analysis:**")
    if not date_cols or not numeric_cols:
        lines.append("No date column or no numeric column available for trend analysis.")
    else:
        date_col = date_cols[0]
        value_col = numeric_cols[0]
        s_date = pd.to_datetime(df[date_col], errors="coerce")
        valid = s_date.notna()
        if valid.sum() < 2:
            lines.append("Insufficient valid dates for trend analysis.")
        else:
            d = df.loc[valid].copy()
            d = d.sort_values(date_col)
            d["_period"] = d[date_col].dt.to_period("M")
            period_means = d.groupby("_period", observed=True)[value_col].mean()
            if len(period_means) < 2:
                lines.append("Insufficient periods for trend.")
            else:
                x = np.arange(len(period_means))
                y = period_means.values.astype(float)
                slope = float(np.polyfit(x, y, 1)[0])
                start_d = d[date_col].min()
                end_d = d[date_col].max()
                lines.append(f"- Date Range: {start_d} to {end_d}.")
                if slope > 1e-6:
                    lines.append(f"- **{value_col}:** Strong Positive Trend.")
                elif slope < -1e-6:
                    lines.append(f"- **{value_col}:** Strong Negative Trend.")
                else:
                    lines.append(f"- **{value_col}:** Flat trend.")
                # Optional seasonality: which quarter has highest mean
                d["_q"] = d[date_col].dt.quarter
                q_means = d.groupby("_q", observed=True)[value_col].mean()
                if len(q_means) >= 2:
                    peak_q = int(q_means.idxmax())
                    lines.append(f"- **Seasonality:** Peak values observed in Q{peak_q}.")
    lines.append("")

    # Section 5: Key Correlations
    lines.append("**5. Key Correlations:**")
    if len(numeric_cols) < 2:
        lines.append("Need at least two numeric columns for correlation.")
    else:
        corr = df[numeric_cols].corr()
        strong: list[tuple[str, str, float]] = []
        for i, a in enumerate(numeric_cols):
            for b in numeric_cols[i + 1 :]:
                r = corr.loc[a, b]
                if np.isnan(r):
                    continue
                if abs(r) > 0.8:
                    strong.append((a, b, float(r)))
        if not strong:
            lines.append("No strong correlations (|r| > 0.8) found.")
        else:
            for a, b, r in strong:
                direction = "positive" if r > 0 else "negative"
                lines.append(f"- Strong {direction} correlation ({r:.2f}) between '{a}' and '{b}'.")
    return "\n".join(lines)


@mcp.tool()
def analyze_data_insights(data_rows: list[dict[str, Any]] | str, user_question: str) -> str:
    """
    Performs statistical analysis (describe, correlations, Z-score outliers,
    time-series trend) on SQL result rows and returns a Markdown 'Data Briefing'
    for the LLM to use when writing its final response.
    Accepts data_rows as a list of dicts or a JSON string of that list.
    """
    rows: list[dict[str, Any]]
    if isinstance(data_rows, str):
        try:
            rows = json.loads(data_rows)
        except (json.JSONDecodeError, TypeError):
            return "### AUTOMATED DATA ANALYSIS REPORT\n\nInvalid data_rows: expected a list or JSON array string."
        if not isinstance(rows, list):
            return "### AUTOMATED DATA ANALYSIS REPORT\n\nInvalid data_rows: expected a list or JSON array string."
    else:
        rows = data_rows if isinstance(data_rows, list) else []
    if len(rows) == 0:
        return "### AUTOMATED DATA ANALYSIS REPORT\n\nNo data provided for analysis."

    try:
        df = pd.DataFrame(rows)
        if df.empty:
            return "### AUTOMATED DATA ANALYSIS REPORT\n\nNo data provided for analysis."

        numeric_cols: list[str] = []
        for col in df.columns:
            ser = pd.to_numeric(df[col], errors="coerce")
            if ser.notna().any():
                df[col] = ser
                numeric_cols.append(col)
            else:
                # Try datetime (e.g. ISO strings from execute_read_only_sql)
                as_dt = pd.to_datetime(df[col], errors="coerce")
                if as_dt.notna().any():
                    df[col] = as_dt

        date_cols = [
            c
            for c in df.columns
            if pd.api.types.is_datetime64_any_dtype(df[c])
        ]
        # Re-identify numeric columns after coercion (in case we overwrote)
        numeric_cols = [
            c
            for c in df.columns
            if c not in date_cols and pd.api.types.is_numeric_dtype(df[c])
        ]

        return _build_data_briefing(df, numeric_cols, date_cols)
    except Exception as e:
        logger.exception("analyze_data_insights failed: %s", e)
        return f"### AUTOMATED DATA ANALYSIS REPORT\n\n**Error:** Analysis failed: {e!s}"


# --- Tool 7: generate_vega_spec ---

_VEGA_SCHEMA = "https://vega.github.io/schema/vega-lite/v5.json"
_MAX_VEGA_ROWS = 2000
_VEGA_CATEGORICAL_SCHEME = "tableau10"


def _vega_tooltip_fields(
    chart_type: str,
    x_field: str,
    y_field: str,
    category_field: str | None = None,
    secondary_y_field: str | None = None,
) -> list[dict[str, Any]]:
    x_type = "nominal" if chart_type in ("bar", "pie", "stacked_bar", "grouped_bar") else "ordinal"
    tooltip: list[dict[str, Any]] = [
        {"field": x_field, "type": x_type},
        {"field": y_field, "type": "quantitative"},
    ]
    if category_field:
        tooltip.append({"field": category_field, "type": "nominal"})
    if secondary_y_field:
        tooltip.append({"field": secondary_y_field, "type": "quantitative"})
    return tooltip


def _vega_nominal_color_encoding(field_name: str) -> dict[str, Any]:
    return {
        "field": field_name,
        "type": "nominal",
        "legend": None,
        "scale": {"scheme": _VEGA_CATEGORICAL_SCHEME},
    }


@mcp.tool()
def generate_vega_spec(
    data: list[dict[str, Any]] | str,
    chart_type: Literal["bar", "line", "pie", "scatter", "stacked_bar", "grouped_bar", "combo"],
    x_field: str,
    y_field: str,
    title: str = "Data Visualization",
    category_field: str | None = None,
    secondary_y_field: str | None = None,
) -> str:
    """
    Generates a complete, self-contained Vega-Lite v5 JSON specification for common chart types.
    Returns a JSON string that the web app can parse and render. Use when the user asks for a chart.
    For complex visualizations (e.g. Sankey, geospatial), the LLM should skip this tool and generate
    Vega-Lite JSON directly in the response.
    """
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (json.JSONDecodeError, TypeError):
            data = []
    if not isinstance(data, list):
        data = []
    values = data[: _MAX_VEGA_ROWS]
    truncated = len(data) > _MAX_VEGA_ROWS
    spec: dict[str, Any] = {
        "$schema": _VEGA_SCHEMA,
        "title": title or "Data Visualization",
        "data": {"values": values},
    }
    if truncated:
        spec["meta"] = {"truncated": True, "total_rows": len(data), "displayed_rows": _MAX_VEGA_ROWS}
    spec["width"] = "container"
    spec["height"] = 400

    tooltip = _vega_tooltip_fields(chart_type, x_field, y_field, category_field, secondary_y_field)

    if chart_type == "pie":
        spec["mark"] = {"type": "arc", "tooltip": True}
        spec["encoding"] = {
            "theta": {"field": y_field, "type": "quantitative"},
            "color": {"field": x_field, "type": "nominal"},
            "order": {"field": y_field, "sort": "descending"},
            "tooltip": _vega_tooltip_fields("pie", x_field, y_field, category_field),
        }
        return json.dumps(spec)

    if chart_type == "combo":
        if not secondary_y_field:
            spec["description"] = "Combo chart requires secondary_y_field."
            spec["mark"] = "bar"
            spec["encoding"] = {
                "x": {"field": x_field, "type": "nominal"},
                "y": {"field": y_field, "type": "quantitative"},
                "color": _vega_nominal_color_encoding(x_field),
            }
            return json.dumps(spec)
        spec["layer"] = [
            {
                "mark": "bar",
                "encoding": {
                    "x": {"field": x_field, "type": "nominal"},
                    "y": {"field": y_field, "type": "quantitative"},
                    "color": _vega_nominal_color_encoding(x_field),
                    "tooltip": tooltip,
                },
            },
            {
                "mark": {"type": "line", "point": True},
                "encoding": {
                    "x": {"field": x_field, "type": "nominal"},
                    "y": {"field": secondary_y_field, "type": "quantitative"},
                    "color": {"value": "#e74c3c"},
                    "tooltip": _vega_tooltip_fields("combo", x_field, secondary_y_field, category_field),
                },
            },
        ]
        spec["resolve"] = {"scale": {"y": "independent"}}
        spec["selection"] = {"grid": {"type": "interval", "bind": "scales"}}
        return json.dumps(spec)

    mark = "bar"
    if chart_type == "line":
        mark = "line"
    elif chart_type == "scatter":
        mark = "point"

    encoding: dict[str, Any] = {
        "x": {"field": x_field, "type": "nominal"},
        "y": {"field": y_field, "type": "quantitative"},
        "tooltip": tooltip,
    }
    if category_field:
        encoding["color"] = {
            "field": category_field,
            "type": "nominal",
            "scale": {"scheme": _VEGA_CATEGORICAL_SCHEME},
        }
        if chart_type == "stacked_bar":
            encoding["x"] = {"field": x_field, "type": "nominal"}
            encoding["y"] = {"field": y_field, "type": "quantitative"}
            # Vega-Lite stacks by default when color is set on bar
        elif chart_type == "grouped_bar":
            encoding["xOffset"] = {"field": category_field}
    elif chart_type == "bar":
        encoding["color"] = _vega_nominal_color_encoding(x_field)

    spec["mark"] = mark
    spec["encoding"] = encoding
    spec["selection"] = {"grid": {"type": "interval", "bind": "scales"}}
    return json.dumps(spec)


if __name__ == "__main__":
    # Run with SSE on a dedicated port for Talk2Everything (e.g. 8082 to avoid clashing with Agentic Tools on 8081)
    # Stateless HTTP avoids Docket-backed session storage, which is unnecessary
    # for this local SSE deployment and can fail when transitive redis shims drift.
    mcp.run(transport="sse", host="0.0.0.0", port=8082, stateless_http=True)
