from __future__ import annotations

from datetime import datetime
import json
import re
from typing import Any, Dict, List, Optional

from app.sql_business_reasoning import (
    build_query_semantics,
    build_sql_business_reasoning,
)


NL2SQL_TOOL_SUFFIXES = (
    "list_subject_areas",
    "determine_subject_area",
    "search_schema_objects",
    "get_table_metadata",
    "get_sample_data",
    "execute_read_only_sql",
    "analyze_data_insights",
    "generate_vega_spec",
)


def is_nl2sql_tool(tool_name: str) -> bool:
    name = (tool_name or "").strip().lower()
    return any(name.endswith(suffix) for suffix in NL2SQL_TOOL_SUFFIXES)


def _parse_json_maybe(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str):
        return value
    raw = value.strip()
    if not raw:
        return value
    try:
        return json.loads(raw)
    except Exception:
        return value


def _normalize_rows(result: Any) -> List[Dict[str, Any]]:
    parsed = _parse_json_maybe(result)
    if isinstance(parsed, list):
        return [row for row in parsed if isinstance(row, dict)]
    if not isinstance(parsed, dict):
        return []

    columns = parsed.get("columns")
    for key in ("rows", "data", "result"):
        rows = parsed.get(key)
        if isinstance(rows, list):
            if rows and isinstance(rows[0], dict):
                return [row for row in rows if isinstance(row, dict)]
            if rows and isinstance(rows[0], list) and isinstance(columns, list):
                out: List[Dict[str, Any]] = []
                for row in rows:
                    if not isinstance(row, list):
                        continue
                    out.append(
                        {str(columns[i]): row[i] if i < len(row) else None for i in range(len(columns))}
                    )
                return out
            if not rows:
                return []
    return []


def _normalize_table_name(value: Any) -> str:
    return str(value or "").strip().strip('"')


def _table_lookup_key(value: Any) -> str:
    normalized = _normalize_table_name(value)
    if not normalized:
        return ""
    return normalized.split(".")[-1].upper()


def _parse_table_names_arg(value: Any) -> List[str]:
    raw = str(value or "").strip()
    if not raw:
        return []
    tables: List[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        table_name = _normalize_table_name(part)
        lookup_key = _table_lookup_key(table_name)
        if not table_name or not lookup_key or lookup_key in seen:
            continue
        seen.add(lookup_key)
        tables.append(table_name)
    return tables


def _extract_table_names_from_sql(sql: str) -> List[str]:
    raw = (sql or "").strip()
    if not raw:
        return []
    tables: List[str] = []
    seen: set[str] = set()
    for match in re.finditer(r"\b(?:from|join)\s+([A-Za-z0-9_.$\"]+)", raw, flags=re.IGNORECASE):
        table_name = _normalize_table_name(match.group(1))
        lookup_key = _table_lookup_key(table_name)
        if not table_name or not lookup_key or lookup_key in seen:
            continue
        seen.add(lookup_key)
        tables.append(table_name)
    return tables


def _build_working_tables(
    table_names: List[str],
    *,
    sql_used: bool = False,
    metadata_loaded: bool = False,
    sample_checked: bool = False,
) -> List[Dict[str, Any]]:
    working_tables: List[Dict[str, Any]] = []
    for index, table_name in enumerate(table_names):
        if not table_name:
            continue
        role = None
        if sql_used:
            role = "primary" if index == 0 else "joined"
        working_tables.append(
            {
                "table_name": table_name,
                "role": role,
                "similarity_score": None,
                "reasoning": None,
                "object_type": None,
                "metadata_loaded": metadata_loaded,
                "sample_checked": sample_checked,
                "sql_used": sql_used,
            }
        )
    return working_tables


def _stringify_sample_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value).strip()


def _build_sample_preview(rows: List[Dict[str, Any]], table_name: str) -> Dict[str, Any]:
    max_preview_values = 4
    preferred_tokens = (
        "status",
        "type",
        "category",
        "name",
        "code",
        "country",
        "state",
        "city",
        "region",
        "entity",
        "department",
        "supplier",
        "warehouse",
        "product",
        "location",
    )
    fields: List[Dict[str, Any]] = []
    if not rows:
        return {
            "table_name": table_name,
            "row_count": 0,
            "fields": [],
        }

    sample_columns = list(rows[0].keys())
    scored_columns: list[tuple[int, str]] = []
    for column in sample_columns:
        values: list[str] = []
        seen: set[str] = set()
        for row in rows:
            value = _stringify_sample_value(row.get(column))
            if not value or value in seen:
                continue
            seen.add(value)
            values.append(value)
        if not values:
            continue
        score = 0
        lower = column.lower()
        if any(token in lower for token in preferred_tokens):
            score += 50
        if any(char.isalpha() for char in " ".join(values)):
            score += 20
        if len(values) <= max_preview_values + 1:
            score += 15
        if len(values) == len(rows):
            score -= 5
        scored_columns.append((score, column))

    scored_columns.sort(reverse=True)
    for _, column in scored_columns[:4]:
        values: list[str] = []
        seen: set[str] = set()
        for row in rows:
            value = _stringify_sample_value(row.get(column))
            if not value or value in seen:
                continue
            seen.add(value)
            values.append(value)
        if values:
            fields.append(
                {
                    "column_name": column,
                    "values": values[:max_preview_values],
                    "total_distinct_values": len(values),
                }
            )

    return {
        "table_name": table_name,
        "row_count": len(rows),
        "fields": fields,
    }


def _extract_bullet_lines(lines: List[str]) -> List[str]:
    bullets: List[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("- "):
            bullets.append(stripped[2:].strip())
        elif stripped.startswith("  - "):
            bullets.append(stripped[4:].strip())
    return bullets


def _parse_statistics_table(lines: List[str]) -> List[str]:
    rows = [line.strip() for line in lines if line.strip().startswith("|")]
    if len(rows) < 3:
        return []
    summaries: List[str] = []
    for row in rows[2:5]:
        parts = [part.strip() for part in row.strip("|").split("|")]
        if len(parts) < 9:
            continue
        column, _count, mean, _std, minimum, _p25, _p50, _p75, maximum = parts[:9]
        summaries.append(f"{column}: mean {mean}, range {minimum} to {maximum}")
    return summaries


def _parse_analysis_report(report: Any) -> Dict[str, List[str]]:
    text = report if isinstance(report, str) else str(report or "")
    section_map = {
        "overview": [],
        "statistics": [],
        "anomalies": [],
        "trends": [],
        "correlations": [],
    }
    if not text.strip():
        return section_map

    current_key: str | None = None
    section_lines: dict[str, List[str]] = {key: [] for key in section_map}
    heading_to_key = {
        "overview": "overview",
        "key statistics": "statistics",
        "anomalies detected (z-score > 3)": "anomalies",
        "time series analysis": "trends",
        "key correlations": "correlations",
    }

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        match = re.match(r"^\*\*\d+\.\s*(.+?)\:\*\*$", line.strip(), flags=re.IGNORECASE)
        if match:
            heading = match.group(1).strip().lower()
            current_key = heading_to_key.get(heading)
            continue
        if current_key:
            section_lines[current_key].append(line)

    section_map["overview"] = _extract_bullet_lines(section_lines["overview"])
    section_map["statistics"] = _parse_statistics_table(section_lines["statistics"])
    section_map["anomalies"] = _extract_bullet_lines(section_lines["anomalies"])
    section_map["trends"] = _extract_bullet_lines(section_lines["trends"])
    section_map["correlations"] = _extract_bullet_lines(section_lines["correlations"])
    return section_map


def _build_subject_area_summary(value: Any) -> Dict[str, Any]:
    parsed = _parse_json_maybe(value)
    if not isinstance(parsed, dict):
        return {}
    best_match = parsed.get("best_match") if isinstance(parsed.get("best_match"), dict) else {}
    candidates = parsed.get("candidates") if isinstance(parsed.get("candidates"), list) else []
    matched_signals = best_match.get("matched_signals") if isinstance(best_match.get("matched_signals"), list) else []
    mapped_tables = best_match.get("mapped_tables") if isinstance(best_match.get("mapped_tables"), list) else []
    return {
        "question": str(parsed.get("question") or "").strip(),
        "subject_area_name": str(best_match.get("subject_area_name") or "").strip() or None,
        "confidence": float(best_match.get("confidence") or 0) if best_match else None,
        "ambiguous": bool(parsed.get("ambiguous")),
        "source": str(parsed.get("source") or "").strip() or None,
        "reasoning": str(best_match.get("reasoning") or parsed.get("warning") or "").strip() or None,
        "matched_signals": [
            str(signal.get("signal_text") or "").strip()
            for signal in matched_signals[:4]
            if isinstance(signal, dict) and str(signal.get("signal_text") or "").strip()
        ],
        "mapped_tables": [
            str(item.get("table_name") or "").strip()
            for item in mapped_tables[:5]
            if isinstance(item, dict) and str(item.get("table_name") or "").strip()
        ],
        "candidates": [
            {
                "subject_area_name": str(candidate.get("subject_area_name") or "").strip(),
                "confidence": float(candidate.get("confidence") or 0) if isinstance(candidate, dict) else None,
                "reasoning": str(candidate.get("reasoning") or "").strip() if isinstance(candidate, dict) else None,
            }
            for candidate in candidates[:3]
            if isinstance(candidate, dict) and str(candidate.get("subject_area_name") or "").strip()
        ],
        "warning": str(parsed.get("warning") or "").strip() or None,
    }


def _merge_sample_previews(existing: Any, incoming: Any) -> List[Dict[str, Any]]:
    merged_by_key: dict[str, Dict[str, Any]] = {}

    def apply(items: Any) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            table_name = _normalize_table_name(item.get("table_name"))
            lookup_key = _table_lookup_key(table_name)
            if not table_name or not lookup_key:
                continue
            current = merged_by_key.get(lookup_key, {"table_name": table_name, "row_count": 0, "fields": []})
            current["table_name"] = table_name
            current["row_count"] = max(int(current.get("row_count") or 0), int(item.get("row_count") or 0))
            field_map: dict[str, Dict[str, Any]] = {
                str(field.get("column_name") or ""): field
                for field in current.get("fields", [])
                if isinstance(field, dict) and str(field.get("column_name") or "")
            }
            for field in item.get("fields", []) if isinstance(item.get("fields"), list) else []:
                if not isinstance(field, dict):
                    continue
                column_name = str(field.get("column_name") or "").strip()
                if not column_name:
                    continue
                values = field.get("values") if isinstance(field.get("values"), list) else []
                existing_values = field_map.get(column_name, {}).get("values", [])
                merged_values: list[str] = []
                seen_values: set[str] = set()
                for value in [*existing_values, *values]:
                    text = _stringify_sample_value(value)
                    if not text or text in seen_values:
                        continue
                    seen_values.add(text)
                    merged_values.append(text)
                field_map[column_name] = {
                    "column_name": column_name,
                    "values": merged_values[:4],
                    "total_distinct_values": max(
                        int(field_map.get(column_name, {}).get("total_distinct_values") or 0),
                        int(field.get("total_distinct_values") or 0),
                        len(merged_values),
                    ),
                }
            current["fields"] = list(field_map.values())[:4]
            merged_by_key[lookup_key] = current

    apply(existing)
    apply(incoming)
    return list(merged_by_key.values())


def _coerce_number(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        raw = value.strip().replace(",", "")
        if not raw:
            return None
        try:
            return float(raw)
        except Exception:
            return None
    return None


def _find_entity_field(rows: List[Dict[str, Any]]) -> Optional[str]:
    if not rows:
        return None
    keys = [str(k) for k in rows[0].keys()]
    preferred_patterns = (
        "entity_name",
        "entity",
        "name",
        "company",
        "business_unit",
        "segment",
    )
    for pattern in preferred_patterns:
        for key in keys:
            lower = key.lower()
            if pattern in lower and "value" not in lower:
                return key
    return keys[0] if keys else None


def _find_numeric_field(rows: List[Dict[str, Any]]) -> Optional[str]:
    if not rows:
        return None
    keys = [str(k) for k in rows[0].keys()]
    scored: List[tuple[int, str]] = []
    for key in keys:
        values = [_coerce_number(row.get(key)) for row in rows[:30]]
        numeric_count = sum(1 for value in values if value is not None)
        if numeric_count == 0:
            continue
        score = numeric_count
        lower = key.lower()
        if any(token in lower for token in ("profit", "revenue", "amount", "ratio", "value", "ebitda", "total")):
            score += 50
        if any(token in lower for token in ("year", "month", "date", "id", "code")):
            score -= 10
        scored.append((score, key))
    if not scored:
        return None
    scored.sort(reverse=True)
    return scored[0][1]


def _find_secondary_dimension_field(
    rows: List[Dict[str, Any]],
    *,
    primary_field: Optional[str],
    numeric_field: Optional[str],
) -> Optional[str]:
    if not rows:
        return None

    candidates: List[tuple[int, str]] = []
    row_count = len(rows)
    keys = [str(k) for k in rows[0].keys()]

    for key in keys:
        if key == primary_field or key == numeric_field:
            continue
        values = [row.get(key) for row in rows[:50]]
        non_null_values = [value for value in values if value not in (None, "")]
        if not non_null_values:
            continue

        numeric_count = sum(1 for value in non_null_values if _coerce_number(value) is not None)
        if numeric_count >= max(1, int(len(non_null_values) * 0.7)):
            continue

        distinct_values = {str(value).strip() for value in non_null_values if str(value).strip()}
        distinct_count = len(distinct_values)
        if distinct_count <= 1:
            continue

        lower = key.lower()
        score = 0
        if any(token in lower for token in ("half", "quarter", "month", "year", "period", "date", "time", "week", "fy")):
            score += 50
        if any(token in lower for token in ("type", "category", "segment", "region", "status")):
            score += 20
        if "code" in lower:
            score += 10
        if "id" in lower:
            score -= 10
        if distinct_count <= 12:
            score += 15
        if distinct_count >= max(10, row_count):
            score -= 20
        score += max(0, 12 - distinct_count)
        candidates.append((score, key))

    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][1]


def _prefer_table_role(current_role: Any, incoming_role: Any) -> str | None:
    priorities = {
        "primary": 3,
        "joined": 2,
        "context": 1,
        "metadata": 1,
        "sample": 1,
    }
    current = str(current_role or "").strip().lower()
    incoming = str(incoming_role or "").strip().lower()
    if not incoming:
        return current or None
    if priorities.get(incoming, 0) >= priorities.get(current, 0):
        return incoming
    return current or None


def _merge_working_tables(
    existing: Any,
    incoming: Any,
    table_candidates: Any,
) -> List[Dict[str, Any]]:
    merged_by_key: dict[str, Dict[str, Any]] = {}
    candidate_list = table_candidates if isinstance(table_candidates, list) else []
    candidate_by_key = {
        _table_lookup_key(candidate.get("table_name")): candidate
        for candidate in candidate_list
        if isinstance(candidate, dict) and _table_lookup_key(candidate.get("table_name"))
    }

    def apply(items: Any) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            table_name = _normalize_table_name(item.get("table_name"))
            lookup_key = _table_lookup_key(table_name)
            if not table_name or not lookup_key:
                continue
            current = merged_by_key.get(
                lookup_key,
                {
                    "table_name": table_name,
                    "role": None,
                    "similarity_score": None,
                    "reasoning": None,
                    "object_type": None,
                    "metadata_loaded": False,
                    "sample_checked": False,
                    "sql_used": False,
                },
            )
            current["table_name"] = current.get("table_name") or table_name
            current["role"] = _prefer_table_role(current.get("role"), item.get("role"))
            current["metadata_loaded"] = bool(current.get("metadata_loaded")) or bool(item.get("metadata_loaded"))
            current["sample_checked"] = bool(current.get("sample_checked")) or bool(item.get("sample_checked"))
            current["sql_used"] = bool(current.get("sql_used")) or bool(item.get("sql_used"))
            if item.get("similarity_score") is not None:
                current["similarity_score"] = item.get("similarity_score")
            if item.get("reasoning"):
                current["reasoning"] = item.get("reasoning")
            if item.get("object_type"):
                current["object_type"] = item.get("object_type")
            merged_by_key[lookup_key] = current

    apply(existing)
    apply(incoming)

    for lookup_key, candidate in candidate_by_key.items():
        current = merged_by_key.get(lookup_key)
        if not current:
            continue
        if current.get("similarity_score") is None and candidate.get("similarity_score") is not None:
            current["similarity_score"] = candidate.get("similarity_score")
        if not current.get("reasoning") and candidate.get("reasoning"):
            current["reasoning"] = candidate.get("reasoning")
        if not current.get("object_type") and candidate.get("object_type"):
            current["object_type"] = candidate.get("object_type")

    role_priority = {"primary": 3, "joined": 2}
    return sorted(
        merged_by_key.values(),
        key=lambda item: (
            -role_priority.get(str(item.get("role") or "").lower(), 0),
            -int(bool(item.get("sql_used"))),
            -int(bool(item.get("metadata_loaded"))),
            -int(bool(item.get("sample_checked"))),
            str(item.get("table_name") or ""),
        ),
    )


def _format_total(value: float) -> str:
    abs_value = abs(value)
    currency = "$"
    if abs_value >= 1_000_000_000:
        return f"{currency}{value / 1_000_000_000:.2f}B"
    if abs_value >= 1_000_000:
        return f"{currency}{value / 1_000_000:.1f}M"
    if abs_value >= 1_000:
        return f"{currency}{value / 1_000:.1f}K"
    return f"{currency}{value:.0f}"


def _is_ratio_like_metric(field_name: Optional[str]) -> bool:
    lower = str(field_name or "").strip().lower()
    return any(
        token in lower
        for token in (
            "ratio",
            "rate",
            "margin",
            "multiple",
            "score",
            "index",
            "yield",
            "pct",
            "percent",
        )
    )


def _is_currency_like_metric(field_name: Optional[str]) -> bool:
    lower = str(field_name or "").strip().lower()
    return any(
        token in lower
        for token in (
            "profit",
            "revenue",
            "amount",
            "ebitda",
            "income",
            "expense",
            "cost",
            "sales",
            "cash",
            "balance",
            "asset",
            "liability",
            "total",
        )
    )


def _format_metric_value(value: float, field_name: Optional[str]) -> str:
    if _is_currency_like_metric(field_name) and not _is_ratio_like_metric(field_name):
        return _format_total(value)

    abs_value = abs(value)
    if abs_value >= 1_000_000_000:
        return f"{value / 1_000_000_000:.2f}B"
    if abs_value >= 1_000_000:
        return f"{value / 1_000_000:.2f}M"
    if abs_value >= 1_000:
        return f"{value / 1_000:.1f}K"
    if abs_value >= 100:
        return f"{value:.1f}"
    if abs_value >= 10:
        return f"{value:.2f}"
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _build_result_metrics(
    rows: List[Dict[str, Any]],
    *,
    numeric_field: Optional[str],
    entity_field: Optional[str],
    chart_data: List[Dict[str, Any]],
) -> List[Dict[str, str]]:
    numeric_values = [
        _coerce_number(row.get(numeric_field)) for row in rows
    ] if numeric_field else []
    clean_values = [float(value) for value in numeric_values if value is not None]

    metrics: List[Dict[str, str]] = [
        {"label": "Rows", "value": str(len(rows)), "sub": "returned"},
        {"label": "Metric", "value": numeric_field or "n/a", "sub": "selected field"},
    ]

    if not clean_values or not numeric_field:
        return metrics

    if _is_ratio_like_metric(numeric_field):
        average_value = sum(clean_values) / len(clean_values)
        metrics.append({
            "label": "Average",
            "value": _format_metric_value(average_value, numeric_field),
            "sub": numeric_field,
        })
        metrics.append({
            "label": "Range",
            "value": f"{_format_metric_value(min(clean_values), numeric_field)} to {_format_metric_value(max(clean_values), numeric_field)}",
            "sub": "min to max",
        })
        if chart_data:
            metrics.append({
                "label": "Highest",
                "value": _format_metric_value(float(chart_data[0]["value"]), numeric_field),
                "sub": str(chart_data[0]["name"] or "highest entity"),
            })
        return metrics

    total_value = sum(clean_values)
    metrics.append({
        "label": "Total",
        "value": _format_metric_value(total_value, numeric_field),
        "sub": numeric_field,
    })
    if chart_data and entity_field:
        metrics.append({
            "label": "Top entity",
            "value": str(chart_data[0]["name"]),
            "sub": "highest value",
        })
    return metrics


def _normalize_schema_candidates(value: Any) -> List[Dict[str, Any]]:
    items = value if isinstance(value, list) else []
    candidates: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        table_name = str(item.get("table_name") or "").strip()
        if not table_name or table_name in seen:
            continue
        seen.add(table_name)
        score = item.get("similarity_score")
        try:
            numeric_score = float(score) if score is not None else None
        except Exception:
            numeric_score = None
        candidates.append(
            {
                "table_name": table_name,
                "similarity_score": round(numeric_score, 3) if numeric_score is not None else None,
                "reasoning": str(item.get("reasoning") or "").strip() or None,
                "object_type": str(item.get("object_type") or "").strip() or None,
            }
        )
        if len(candidates) >= 6:
            break
    return candidates


def build_nl2sql_state_snapshot(tool_name: str, args: Dict[str, Any], result: Any) -> Optional[Dict[str, Any]]:
    name = (tool_name or "").strip()
    normalized_name = name.lower()
    args = args if isinstance(args, dict) else {}
    parsed = _parse_json_maybe(result)

    if normalized_name.endswith("determine_subject_area"):
        subject_area = _build_subject_area_summary(parsed)
        subject_area_name = str(subject_area.get("subject_area_name") or "").strip()
        return {
            "tool_name": name,
            "subject_area": subject_area,
            "lineage_entry": {
                "kind": "subject_area",
                "tool_name": name,
                "label": f"Subject area routing{f': {subject_area_name}' if subject_area_name else ''}",
                "timestamp": _iso_utc_now(),
            },
        }

    if normalized_name.endswith("execute_read_only_sql"):
        rows = _normalize_rows(parsed)
        sql_query = str(args.get("sql_query") or "").strip()
        sql_tables = _extract_table_names_from_sql(sql_query)
        result_meta = parsed if isinstance(parsed, dict) else {}
        row_limit = result_meta.get("row_limit")
        try:
            row_limit = int(row_limit) if row_limit is not None else None
        except Exception:
            row_limit = None
        result_truncated = bool(result_meta.get("truncated") is True)
        result_message = str(result_meta.get("message") or "").strip() or None
        returned_row_count = len(rows)
        payload: Dict[str, Any] = {
            "tool_name": name,
            "sql": sql_query,
            "table_name": sql_tables[0] if sql_tables else None,
            "working_tables": _build_working_tables(sql_tables, sql_used=True),
            "run_status": "completed",
            "row_count": returned_row_count,
            "row_limit": row_limit,
            "result_truncated": result_truncated,
            "result_rows": rows,
            "message": result_message,
        }
        if not rows:
            payload["metrics"] = []
            payload["chart_data"] = []
            payload["anomalies"] = []
            payload["message"] = "SQL execution completed but returned no rows."
            payload["query_semantics"] = build_query_semantics(
                sql=sql_query,
                rows=rows,
            )
            payload["sql_reasoning"] = build_sql_business_reasoning(sql=sql_query, rows=rows)
            return payload

        entity_field = _find_entity_field(rows)
        numeric_field = _find_numeric_field(rows)
        secondary_dimension_field = _find_secondary_dimension_field(
            rows,
            primary_field=entity_field,
            numeric_field=numeric_field,
        )
        chart_data: List[Dict[str, Any]] = []
        numeric_values: List[float] = []
        for row in rows:
            numeric_value = _coerce_number(row.get(numeric_field)) if numeric_field else None
            if numeric_value is None:
                continue
            numeric_values.append(float(numeric_value))
            if entity_field:
                primary_label = str(row.get(entity_field) or "Unknown")[:24]
                series_label = (
                    str(row.get(secondary_dimension_field) or "").strip()[:24]
                    if secondary_dimension_field
                    else ""
                )
                chart_data.append(
                    {
                        "name": primary_label,
                        "value": round(numeric_value, 2),
                        "isNegative": numeric_value < 0,
                        "groupName": primary_label,
                        "seriesName": series_label or None,
                        "displayName": f"{primary_label} · {series_label}" if series_label else primary_label,
                    }
                )
        chart_data.sort(key=lambda item: item["value"], reverse=True)

        anomalies: List[Dict[str, Any]] = []
        negative_items = [item for item in chart_data if item["isNegative"]]
        for item in negative_items[:3]:
            anomalies.append(
                {
                    "severity": "warn",
                    "entityName": item["name"],
                    "message": f"{item['name']} is below zero in the current result set.",
                    "drillQuery": f"Show the period trend for {item['name']}",
                }
            )
        total_value = sum(numeric_values)
        if chart_data and total_value > 0 and not _is_ratio_like_metric(numeric_field):
            top_value = float(chart_data[0]["value"])
            concentration = top_value / total_value if total_value else 0.0
            if concentration >= 0.3:
                anomalies.append(
                    {
                        "severity": "info",
                        "entityName": chart_data[0]["name"],
                        "message": f"{chart_data[0]['name']} contributes {concentration * 100:.1f}% of the total value.",
                        "drillQuery": f"Break down {chart_data[0]['name']} by month",
                    }
                )

        metrics = _build_result_metrics(
            rows,
            numeric_field=numeric_field,
            entity_field=entity_field,
            chart_data=chart_data,
        )

        payload.update(
            {
                "metrics": metrics,
                "chart_data": chart_data[:12],
                "anomalies": anomalies,
                "row_count": returned_row_count,
                "entity_field": entity_field,
                "value_field": numeric_field,
                "dimension_fields": [
                    field for field in (entity_field, secondary_dimension_field) if field
                ],
                "table_name": sql_tables[0] if sql_tables else None,
                "lineage_entry": {
                    "kind": "sql_execution",
                    "tool_name": name,
                    "label": "SQL execution",
                    "sql": sql_query,
                    "row_count": returned_row_count,
                    "row_limit": row_limit,
                    "truncated": result_truncated,
                    "timestamp": _iso_utc_now(),
                },
            }
        )
        payload["query_semantics"] = build_query_semantics(
            sql=sql_query,
            rows=rows,
            value_field=numeric_field,
            entity_field=entity_field,
            secondary_dimension_field=secondary_dimension_field,
            dimension_fields=payload.get("dimension_fields"),
        )
        payload["sql_reasoning"] = build_sql_business_reasoning(
            sql=sql_query,
            rows=rows,
            value_field=numeric_field,
            entity_field=entity_field,
            secondary_dimension_field=secondary_dimension_field,
            dimension_fields=payload.get("dimension_fields"),
        )
        return payload

    if normalized_name.endswith("get_sample_data"):
        rows = _normalize_rows(parsed)
        columns = list(rows[0].keys()) if rows else []
        table_name = str(args.get("table_name") or "").strip()
        return {
            "tool_name": name,
            "table_name": table_name or None,
            "working_tables": _build_working_tables(
                [table_name] if table_name else [],
                sample_checked=True,
            ),
            "sample_columns": columns,
            "sample_previews": [_build_sample_preview(rows, table_name)] if table_name else [],
            "row_count": len(rows),
            "lineage_entry": {
                "kind": "sample_data",
                "tool_name": name,
                "label": f"Sample data{f' for {table_name}' if table_name else ''}",
                "timestamp": _iso_utc_now(),
            },
        }

    if normalized_name.endswith("get_table_metadata"):
        table_names = str(args.get("table_names") or args.get("table_name") or "").strip()
        columns = _extract_columns_from_metadata_text(parsed)
        metadata_tables = _parse_table_names_arg(table_names)
        return {
            "tool_name": name,
            "table_name": metadata_tables[0] if metadata_tables else None,
            "working_tables": _build_working_tables(
                metadata_tables,
                metadata_loaded=True,
            ),
            "metadata_columns": columns[:40],
            "lineage_entry": {
                "kind": "metadata",
                "tool_name": name,
                "label": f"Metadata lookup{f' for {table_names}' if table_names else ''}",
                "timestamp": _iso_utc_now(),
            },
        }

    if normalized_name.endswith("search_schema_objects"):
        candidates = _normalize_schema_candidates(parsed)
        return {
            "tool_name": name,
            "table_name": candidates[0].get("table_name") if candidates else None,
            "table_candidates": candidates,
            "lineage_entry": {
                "kind": "schema_search",
                "tool_name": name,
                "label": f"Schema search{f' ({len(candidates)} candidates)' if candidates else ''}",
                "timestamp": _iso_utc_now(),
            },
        }

    if normalized_name.endswith("analyze_data_insights"):
        insights = _parse_analysis_report(parsed)
        return {
            "tool_name": name,
            "analysis_insights": insights,
            "lineage_entry": {
                "kind": "insight_analysis",
                "tool_name": name,
                "label": "Insight analysis",
                "timestamp": _iso_utc_now(),
            },
        }

    if normalized_name.endswith("generate_vega_spec"):
        spec = _parse_json_maybe(parsed)
        if not isinstance(spec, dict):
            return None
        schema = str(spec.get("$schema") or "")
        if "vega-lite" not in schema:
            return None
        return {
            "tool_name": name,
            "vega_spec": spec,
            "lineage_entry": {
                "kind": "visualization",
                "tool_name": name,
                "label": "Visualization",
                "timestamp": _iso_utc_now(),
            },
        }

    return None


def merge_nl2sql_artifacts(
    existing: Optional[Dict[str, Any]],
    *,
    tool_name: str,
    args: Dict[str, Any],
    snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    merged: Dict[str, Any] = dict(existing or {})
    merged["is_visible"] = True
    merged["detected_tool_name"] = tool_name

    inferred_table = (
        str(args.get("table_name") or "").strip()
        or str(args.get("table_names") or "").split(",")[0].strip()
        or _extract_table_name_from_sql(str(args.get("sql_query") or ""))
        or merged.get("table_name")
        or "AI_FCCS_RATIOS_V"
    )
    merged["table_name"] = inferred_table
    if "lineage" not in merged or not isinstance(merged.get("lineage"), list):
        merged["lineage"] = []
    if "working_tables" not in merged or not isinstance(merged.get("working_tables"), list):
        merged["working_tables"] = []
    if "sample_previews" not in merged or not isinstance(merged.get("sample_previews"), list):
        merged["sample_previews"] = []
    if "run_status" not in merged:
        merged["run_status"] = "running"

    if not snapshot:
        return merged

    field_map = {
        "sql": "sql",
        "metrics": "metrics",
        "chart_data": "chart_data",
        "anomalies": "anomalies",
        "table_candidates": "table_candidates",
        "working_tables": "working_tables",
        "metadata_columns": "metadata_columns",
        "sample_columns": "sample_columns",
        "subject_area": "subject_area",
        "analysis_insights": "analysis_insights",
        "suggestions": "suggestions",
        "row_count": "row_count",
        "row_limit": "row_limit",
        "result_truncated": "result_truncated",
        "result_rows": "result_rows",
        "vega_spec": "vega_spec",
        "message": "message",
        "entity_field": "entity_field",
        "value_field": "value_field",
        "dimension_fields": "dimension_fields",
        "query_semantics": "query_semantics",
        "sql_reasoning": "sql_reasoning",
        "run_status": "run_status",
    }
    for source_key, target_key in field_map.items():
        if source_key in snapshot and snapshot.get(source_key) is not None:
            merged[target_key] = snapshot[source_key]
    if snapshot.get("table_name"):
        merged["table_name"] = snapshot["table_name"]
    merged["working_tables"] = _merge_working_tables(
        merged.get("working_tables"),
        snapshot.get("working_tables"),
        merged.get("table_candidates"),
    )
    merged["sample_previews"] = _merge_sample_previews(
        merged.get("sample_previews"),
        snapshot.get("sample_previews"),
    )
    if merged.get("sql"):
        semantics_kwargs = {
            "sql": str(merged.get("sql") or ""),
            "rows": merged.get("result_rows"),
            "value_field": str(merged.get("value_field") or "") or None,
            "entity_field": str(merged.get("entity_field") or "") or None,
            "dimension_fields": merged.get("dimension_fields"),
            "metadata_columns": merged.get("metadata_columns"),
            "working_tables": merged.get("working_tables"),
        }
        query_semantics = build_query_semantics(**semantics_kwargs)
        sql_reasoning = build_sql_business_reasoning(**semantics_kwargs)
        if query_semantics:
            merged["query_semantics"] = query_semantics
        if sql_reasoning:
            merged["sql_reasoning"] = sql_reasoning

    lineage_entry = snapshot.get("lineage_entry")
    if isinstance(lineage_entry, dict):
        lineage = merged["lineage"]
        key = (
            str(lineage_entry.get("kind") or ""),
            str(lineage_entry.get("tool_name") or ""),
            str(lineage_entry.get("sql") or ""),
        )
        existing_keys = {
            (
                str(item.get("kind") or ""),
                str(item.get("tool_name") or ""),
                str(item.get("sql") or ""),
            )
            for item in lineage
            if isinstance(item, dict)
        }
        if key not in existing_keys:
            lineage.append(lineage_entry)
    return merged


def _extract_business_label(comment: str, annotations: str) -> str:
    for text in (annotations, comment):
        match = re.search(
            r"(?:business|display|glossary|semantic)[ _.-]*(?:label|name)\s*[:=]\s*([^,;|]+)",
            text or "",
            flags=re.IGNORECASE,
        )
        if match:
            return re.sub(r"\s+", " ", match.group(1)).strip()[:100]
    return ""


def _normalize_metadata_column(item: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(item, dict):
        return None
    name = str(item.get("name") or item.get("column_name") or item.get("COLUMN_NAME") or "").strip()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_$#]*", name):
        return None
    data_type = str(item.get("type") or item.get("data_type") or item.get("DATA_TYPE") or "").strip()
    comment = str(
        item.get("comment") or item.get("comments") or item.get("description")
        or item.get("COMMENTS") or ""
    ).strip()
    annotations_value = item.get("annotations") or item.get("annotation") or item.get("ANNOTATIONS") or ""
    annotations = json.dumps(annotations_value) if isinstance(annotations_value, dict) else str(annotations_value).strip()
    annotation_label = ""
    if isinstance(annotations_value, dict):
        normalized_annotations = {
            str(key).strip().lower().replace(" ", "_"): value
            for key, value in annotations_value.items()
        }
        annotation_label = str(
            normalized_annotations.get("business_label")
            or normalized_annotations.get("display_name")
            or normalized_annotations.get("glossary_label")
            or normalized_annotations.get("semantic_label")
            or ""
        ).strip()
    business_label = str(
        item.get("business_label") or item.get("display_name")
        or item.get("glossary_label") or item.get("semantic_label") or ""
    ).strip() or annotation_label or _extract_business_label(comment, annotations)
    column: Dict[str, Any] = {"name": name, "type": data_type}
    nullable = item.get("nullable") if "nullable" in item else item.get("NULLABLE")
    if nullable is not None:
        column["nullable"] = str(nullable).strip()
    if comment and comment.lower() != "(no description)":
        column["comment"] = re.sub(r"\s+", " ", comment)[:500]
    if annotations and annotations.lower() not in {"-", "n/a"}:
        column["annotations"] = annotations_value if isinstance(annotations_value, dict) else annotations[:500]
    if business_label:
        column["business_label"] = re.sub(r"\s+", " ", business_label)[:100]
    return column


def _structured_metadata_columns(value: Any) -> List[Dict[str, Any]]:
    parsed = _parse_json_maybe(value)
    candidates: List[Any] = []
    if isinstance(parsed, list):
        candidates = parsed
    elif isinstance(parsed, dict):
        for key in ("columns", "metadata_columns", "column_metadata", "fields"):
            if isinstance(parsed.get(key), list):
                candidates.extend(parsed[key])
        if not candidates:
            candidates = [parsed]
    return [column for column in (_normalize_metadata_column(item) for item in candidates) if column]


def _extract_columns_from_metadata_text(value: Any) -> List[Dict[str, Any]]:
    structured = _structured_metadata_columns(value)
    if structured:
        return structured[:50]

    text = value if isinstance(value, str) else json.dumps(value) if isinstance(value, (dict, list)) else str(value or "")
    columns: List[Dict[str, Any]] = []
    seen: set[str] = set()
    # The NL2SQL metadata tools return a Markdown table with descriptions and,
    # on Oracle 23c+, glossary-like column annotations.
    for raw_line in text.splitlines():
        parts = [part.strip() for part in raw_line.strip().strip("|").split("|")]
        if len(parts) < 2:
            continue
        name = parts[0]
        if not re.fullmatch(r"[A-Z][A-Z0-9_$#]{1,}", name) or name in seen:
            continue
        if name in {"COLUMN", "COLUMN_NAME"}:
            continue
        item: Dict[str, Any] = {"name": name, "type": parts[1]}
        if len(parts) >= 3:
            item["nullable"] = parts[2]
        if len(parts) >= 4 and parts[3].lower() != "(no description)":
            item["comment"] = parts[3].replace("(pipe)", "|")[:500]
        if len(parts) >= 5 and parts[4].lower() not in {"-", "n/a"}:
            item["annotations"] = parts[4][:500]
        label = _extract_business_label(str(item.get("comment") or ""), str(item.get("annotations") or ""))
        if label:
            item["business_label"] = label
        seen.add(name)
        columns.append(item)
        if len(columns) >= 50:
            break
    return columns


def _extract_table_name_from_sql(sql: str) -> Optional[str]:
    table_names = _extract_table_names_from_sql(sql)
    return table_names[0] if table_names else None


def _iso_utc_now() -> str:
    return datetime.utcnow().isoformat() + "Z"
