from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from app.mcp_manager import ACTIVE_TOOLS

DEFAULT_TABLE_NAME = ""
_CACHE_TTL_SECONDS = 300

_schema_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_metadata_cache: Dict[str, Tuple[float, str]] = {}
_cache_lock = asyncio.Lock()

_FALLBACK_SCHEMA_MAP: Dict[str, Dict[str, Any]] = {
    DEFAULT_TABLE_NAME: {
        "metrics": [
            {"value": "total_net_profit", "label": "total net profit", "column": "TOTAL_NET_PROFIT"},
            {"value": "gross_profit", "label": "gross profit", "column": "GROSS_PROFIT"},
            {"value": "ebitda", "label": "ebitda", "column": "EBITDA"},
            {"value": "quick_ratio", "label": "quick ratio", "column": "QUICK_RATIO"},
        ],
        "dimensions": [
            {"value": "entity_name", "label": "entity name", "column": "ENTITY_NAME"},
            {"value": "entity_code", "label": "entity code", "column": "ENTITY_CODE"},
            {"value": "fiscal_year", "label": "fiscal year", "column": "FISCAL_YEAR"},
            {"value": "month", "label": "month", "column": "MONTH"},
        ],
        "periods": ["FY23", "FY24", "FY25", "FY26"],
        "filters": [
            {"value": "entity_name", "label": "filter by entity name"},
            {"value": "fiscal_year", "label": "filter by fiscal year"},
            {"value": "month", "label": "filter by month"},
            {"value": "positive_values", "label": "only positive values"},
        ],
        "columns": [
            {"name": "ENTITY_NAME", "type": "VARCHAR2"},
            {"name": "ENTITY_CODE", "type": "VARCHAR2"},
            {"name": "FISCAL_YEAR", "type": "VARCHAR2"},
            {"name": "MONTH", "type": "VARCHAR2"},
            {"name": "TOTAL_NET_PROFIT", "type": "NUMBER"},
            {"name": "GROSS_PROFIT", "type": "NUMBER"},
            {"name": "EBITDA", "type": "NUMBER"},
            {"name": "QUICK_RATIO", "type": "NUMBER"},
        ],
    }
}

_NUMERIC_TYPE_PREFIXES = (
    "NUMBER",
    "FLOAT",
    "INTEGER",
    "DECIMAL",
    "NUMERIC",
    "BINARY_FLOAT",
    "BINARY_DOUBLE",
)
_PERIOD_NAME_TOKENS = ("year", "month", "quarter", "period", "date", "time", "week")
_NON_METRIC_TOKENS = ("id", "code", "key", "year", "month", "quarter", "date", "time", "period")
_ACTION_PATTERNS = {
    "chart": ("chart", "plot", "graph", "visual", "visualize"),
    "compare": ("compare", "comparison", "versus", "vs"),
    "trend": ("trend", "over time", "history"),
    "summarize": ("summarize", "summary", "highlight", "overview"),
    "export": ("export", "download"),
    "email": ("email", "mail"),
}
_MONTH_NAMES = {
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
    "jan",
    "feb",
    "mar",
    "apr",
    "jun",
    "jul",
    "aug",
    "sep",
    "sept",
    "oct",
    "nov",
    "dec",
}


def _normalize_table_name(table_name: Optional[str]) -> str:
    raw = (table_name or "").strip().upper()
    return raw


def _cache_is_fresh(ts: float) -> bool:
    return (time.time() - ts) < _CACHE_TTL_SECONDS


async def _resolve_nl2sql_tool(tool_suffix: str):
    normalized_suffix = tool_suffix.lower()
    for tool in ACTIVE_TOOLS:
        if tool.name.lower().endswith(normalized_suffix):
            return tool
    return None


async def _invoke_tool(tool_suffix: str, args: Dict[str, Any]) -> Any:
    tool = await _resolve_nl2sql_tool(tool_suffix)
    if tool is None:
        return None
    if hasattr(tool, "ainvoke"):
        result = await tool.ainvoke(args)
    else:
        result = tool.invoke(args)
    if isinstance(result, str):
        try:
            return json.loads(result)
        except Exception:
            return result
    return result


def _coerce_metadata_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if result is None:
        return ""
    if isinstance(result, (dict, list)):
        return json.dumps(result)
    return str(result)


def _humanize_identifier(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().replace("_", " ")).strip().lower()


def _column_value(value: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", (value or "").strip().lower()).strip("_")


def _parse_columns_from_metadata(metadata_text: str) -> List[Dict[str, str]]:
    columns: List[Dict[str, str]] = []
    seen: set[str] = set()

    code_blocks = re.findall(r"```(?:[a-zA-Z0-9_+-]+)?\n([\s\S]*?)```", metadata_text or "", flags=re.MULTILINE)
    for block in code_blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 3:
            continue
        header = lines[0].lower()
        if "column name" not in header or "data type" not in header:
            continue
        for line in lines[2:]:
            parts = [part.strip() for part in line.split("|")]
            if len(parts) < 2:
                continue
            name = (parts[0] or "").strip().upper()
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
                continue
            if name in seen:
                continue
            seen.add(name)
            columns.append({"name": name, "type": (parts[1] or "").strip()})

    if columns:
        return columns

    for match in re.finditer(r"\b([A-Z][A-Z0-9_]{1,})\b(?:\s*[:|-]\s*([A-Za-z0-9_()]+))?", metadata_text or ""):
        name = match.group(1)
        if name in seen:
            continue
        seen.add(name)
        columns.append({"name": name, "type": (match.group(2) or "").strip()})
        if len(columns) >= 50:
            break
    return columns


def _is_numeric_type(type_name: str) -> bool:
    upper = (type_name or "").strip().upper()
    return any(upper.startswith(prefix) for prefix in _NUMERIC_TYPE_PREFIXES)


def _is_period_column(column_name: str) -> bool:
    lower = _humanize_identifier(column_name)
    return any(token in lower for token in _PERIOD_NAME_TOKENS)


def _is_metric_column(column: Dict[str, str]) -> bool:
    name = str(column.get("name") or "")
    lower = _humanize_identifier(name)
    if any(token in lower for token in _NON_METRIC_TOKENS):
        return False
    return _is_numeric_type(str(column.get("type") or ""))


def _dedupe_items(items: List[Dict[str, str]], key_field: str = "value") -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        key = str(item.get(key_field) or "")
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _build_schema_options_from_columns(columns: List[Dict[str, str]]) -> Dict[str, Any]:
    metrics: List[Dict[str, str]] = []
    dimensions: List[Dict[str, str]] = []
    filters: List[Dict[str, str]] = []
    periods: List[str] = []

    for column in columns:
        name = str(column.get("name") or "").strip().upper()
        if not name:
            continue
        label = _humanize_identifier(name)
        value = _column_value(name)
        entry = {"value": value, "label": label, "column": name}

        if _is_metric_column(column):
            metrics.append(entry)
        else:
            dimensions.append(entry)

        if _is_period_column(name):
            periods.append(label)

    filter_columns = dimensions[:6]
    for item in filter_columns:
        filters.append({"value": item["value"], "label": f"filter by {item['label']}"})
    if metrics:
        filters.append({"value": "positive_values", "label": "only positive values"})
        filters.append({"value": "negative_values", "label": "only negative values"})

    return {
        "metrics": _dedupe_items(metrics)[:12],
        "dimensions": _dedupe_items(dimensions)[:12],
        "periods": list(dict.fromkeys(periods))[:8],
        "filters": _dedupe_items(filters)[:8],
        "columns": columns[:40],
    }


def _fallback_schema_options(table_name: str) -> Optional[Dict[str, Any]]:
    normalized = _normalize_table_name(table_name)
    if not normalized:
        return None
    return _FALLBACK_SCHEMA_MAP.get(normalized)


async def get_schema_options(table_name: Optional[str]) -> Dict[str, Any]:
    normalized = _normalize_table_name(table_name)
    if not normalized:
        raise ValueError("No table selected yet")
    async with _cache_lock:
        cached = _schema_cache.get(normalized)
        if cached and _cache_is_fresh(cached[0]):
            return cached[1]

    metadata_text = await get_table_metadata_text(normalized)
    columns = _parse_columns_from_metadata(metadata_text)
    schema_options = _build_schema_options_from_columns(columns) if columns else None
    source = "live_mcp"
    if not schema_options or not schema_options.get("columns"):
        fallback = _fallback_schema_options(normalized)
        if fallback is not None:
            schema_options = dict(fallback)
            source = "fallback"
        else:
            raise ValueError(f"Could not load metadata for table {normalized}")
    schema_options["source"] = source

    async with _cache_lock:
        _schema_cache[normalized] = (time.time(), schema_options)
    return schema_options


async def get_table_metadata_text(table_name: Optional[str]) -> str:
    normalized = _normalize_table_name(table_name)
    async with _cache_lock:
        cached = _metadata_cache.get(normalized)
        if cached and _cache_is_fresh(cached[0]):
            return cached[1]

    result = await _invoke_tool("get_table_metadata", {"table_names": normalized})
    text = _coerce_metadata_text(result)
    if not text.strip():
        fallback = _fallback_schema_options(normalized)
        if fallback is not None:
            text = json.dumps(fallback)
    async with _cache_lock:
        _metadata_cache[normalized] = (time.time(), text)
    return text


def _phrase_variants(label: str, value: str) -> List[str]:
    variants = {label.strip().lower(), value.replace("_", " ").strip().lower()}
    lower = label.strip().lower()
    for prefix in ("total ", "avg ", "average ", "sum ", "count "):
        if lower.startswith(prefix):
            variants.add(lower[len(prefix):].strip())
    return [variant for variant in variants if variant]


def _match_schema_terms(query_lower: str, schema_options: Dict[str, Any]) -> List[Dict[str, str]]:
    tokens: List[Dict[str, str]] = []
    for token_type in ("metrics", "dimensions"):
        items = schema_options.get(token_type) or []
        for item in items:
            if not isinstance(item, dict):
                continue
            value = str(item.get("value") or "").strip()
            label = str(item.get("label") or value).strip()
            if not value:
                continue
            variants = _phrase_variants(label, value)
            if any(variant and variant in query_lower for variant in variants):
                tokens.append(
                    {
                        "type": "metric" if token_type == "metrics" else "dimension",
                        "value": value,
                        "label": label,
                    }
                )
    return tokens


def _detect_action_tokens(query_lower: str) -> List[Dict[str, str]]:
    tokens: List[Dict[str, str]] = []
    for action, patterns in _ACTION_PATTERNS.items():
        if any(pattern in query_lower for pattern in patterns):
            tokens.append({"type": "action", "value": action, "label": action})
    return tokens


def _detect_period_tokens(query: str, query_lower: str) -> List[Dict[str, str]]:
    tokens: List[Dict[str, str]] = []
    for match in re.findall(r"\bFY\d{2,4}\b", query, flags=re.IGNORECASE):
        normalized = match.upper()
        tokens.append({"type": "period", "value": normalized, "label": normalized})
    for match in re.findall(r"\bQ[1-4]\b", query, flags=re.IGNORECASE):
        normalized = match.upper()
        tokens.append({"type": "period", "value": normalized, "label": normalized})
    for match in re.findall(r"\b20\d{2}\b", query):
        tokens.append({"type": "period", "value": match, "label": match})
    for month in _MONTH_NAMES:
        if re.search(rf"\b{re.escape(month)}\b", query_lower):
            tokens.append({"type": "period", "value": month, "label": month})
    return tokens


def _detect_filter_tokens(query_lower: str) -> List[Dict[str, str]]:
    tokens: List[Dict[str, str]] = []
    top_match = re.search(r"\btop\s+(\d+)\b", query_lower)
    if top_match:
        label = f"top {top_match.group(1)}"
        tokens.append({"type": "filter", "value": label.replace(" ", "_"), "label": label})
    bottom_match = re.search(r"\bbottom\s+(\d+)\b", query_lower)
    if bottom_match:
        label = f"bottom {bottom_match.group(1)}"
        tokens.append({"type": "filter", "value": label.replace(" ", "_"), "label": label})
    if "positive" in query_lower:
        tokens.append({"type": "filter", "value": "positive_values", "label": "positive values"})
    if "negative" in query_lower:
        tokens.append({"type": "filter", "value": "negative_values", "label": "negative values"})
    return tokens


def _dedupe_tokens(tokens: List[Dict[str, str]]) -> List[Dict[str, str]]:
    seen: set[Tuple[str, str]] = set()
    deduped: List[Dict[str, str]] = []
    for token in tokens:
        key = (str(token.get("type") or ""), str(token.get("value") or ""))
        if not key[0] or not key[1] or key in seen:
            continue
        seen.add(key)
        deduped.append(token)
    return deduped


async def parse_intent(query: str, table_name: Optional[str]) -> Tuple[List[Dict[str, str]], float]:
    query_text = (query or "").strip()
    query_lower = query_text.lower()
    tokens: List[Dict[str, str]] = []
    if _normalize_table_name(table_name):
        schema_options = await get_schema_options(table_name)
        tokens.extend(_match_schema_terms(query_lower, schema_options))
    tokens.extend(_detect_period_tokens(query_text, query_lower))
    tokens.extend(_detect_filter_tokens(query_lower))
    tokens.extend(_detect_action_tokens(query_lower))
    deduped = _dedupe_tokens(tokens)
    if deduped:
        confidence = min(0.95, 0.45 + (0.1 * min(len(deduped), 4)))
        return deduped, confidence
    return [{"type": "action", "value": "analyze", "label": "analyze"}], 0.2
