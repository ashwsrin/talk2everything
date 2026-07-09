"""Deterministic visualization finalization for capability-restricted agents."""

from __future__ import annotations

import json
import re
from typing import Any


_NO_VISUALIZATION_RE = re.compile(
    r"\b(?:no|without|do not|don't|dont)\s+(?:a\s+)?(?:chart|graph|visuali[sz]ation)\b",
    re.IGNORECASE,
)
_VISUALIZATION_HEADING_RE = re.compile(r"(?im)^#{1,6}\s+The Visualization\s*$")


def is_vega_lite_spec(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("data"), dict)
        and isinstance(value.get("encoding"), dict)
        and value.get("mark") is not None
    )


def _artifact_rows(artifacts: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("result_rows", "chart_data", "rows", "data"):
        value = artifacts.get(key)
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (TypeError, ValueError):
                continue
        if isinstance(value, list):
            rows = [row for row in value if isinstance(row, dict)]
            if rows:
                return rows
    return []


def _field_lookup(rows: list[dict[str, Any]]) -> dict[str, str]:
    return {str(field).upper(): str(field) for field in rows[0].keys()} if rows else {}


def _numeric_fields(rows: list[dict[str, Any]]) -> list[str]:
    if not rows:
        return []
    result: list[str] = []
    for field in rows[0].keys():
        values = [row.get(field) for row in rows if row.get(field) is not None]
        if values and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values):
            result.append(str(field))
    return result


def _categorical_fields(rows: list[dict[str, Any]]) -> list[str]:
    if not rows:
        return []
    result: list[str] = []
    for field in rows[0].keys():
        values = [row.get(field) for row in rows if row.get(field) is not None]
        if values and any(isinstance(value, str) for value in values):
            result.append(str(field))
    return result


def _preferred_numeric_field(artifacts: dict[str, Any], numeric: list[str]) -> str | None:
    preferred = str(artifacts.get("value_field") or "").strip()
    if preferred in numeric:
        return preferred
    excluded = {"YEAR", "MONTH", "QUARTER", "DAY"}
    candidates = [field for field in numeric if field.upper() not in excluded]
    if not candidates:
        return numeric[0] if numeric else None
    metric_words = ("PROFIT", "REVENUE", "AMOUNT", "TOTAL", "VALUE", "COST", "EBIT", "CASH", "MARGIN", "RATIO")
    return next((field for field in candidates if any(word in field.upper() for word in metric_words)), candidates[0])


def build_fallback_vega_spec(
    artifacts: dict[str, Any],
    *,
    title: str = "Visualization",
) -> dict[str, Any] | None:
    """Build a stable baseline Vega-Lite spec from SQL result artifacts."""
    rows = _artifact_rows(artifacts)
    if not rows:
        return None
    numeric = _numeric_fields(rows)
    categorical = _categorical_fields(rows)
    value_field = _preferred_numeric_field(artifacts, numeric)
    if not value_field:
        return None

    lookup = _field_lookup(rows)
    entity_field = str(artifacts.get("entity_field") or "").strip()
    if entity_field not in rows[0]:
        entity_field = lookup.get("ENTITY_NAME") or lookup.get("ENTITY") or ""
    year_field = lookup.get("YEAR")
    month_field = lookup.get("MONTH")
    category_field = entity_field or (categorical[0] if categorical else "")
    value_title = value_field.replace("_", " ").title()

    base: dict[str, Any] = {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "title": title,
        "data": {"values": rows},
        "width": "container",
    }

    if year_field and month_field:
        base["transform"] = [{
            "calculate": f"datum['{year_field}'] + '-' + (datum['{month_field}'] < 10 ? '0' : '') + datum['{month_field}']",
            "as": "YEAR_MONTH",
        }]
        base["height"] = 400
        base["mark"] = {"type": "line", "point": True, "tooltip": True}
        encoding: dict[str, Any] = {
            "x": {"field": "YEAR_MONTH", "type": "ordinal", "title": "Month", "sort": None},
            "y": {"field": value_field, "type": "quantitative", "title": value_title},
            "tooltip": [
                {"field": year_field, "type": "ordinal", "title": "Year"},
                {"field": month_field, "type": "ordinal", "title": "Month"},
                {"field": value_field, "type": "quantitative", "title": value_title, "format": ",.2f"},
            ],
        }
        if category_field:
            encoding["color"] = {"field": category_field, "type": "nominal"}
            encoding["tooltip"].insert(0, {"field": category_field, "type": "nominal"})
        base["encoding"] = encoding
        return base

    if category_field:
        base["height"] = {"step": 24}
        base["mark"] = {"type": "bar", "tooltip": True}
        base["encoding"] = {
            "y": {
                "field": category_field,
                "type": "nominal",
                "sort": {"field": value_field, "op": "sum", "order": "descending"},
                "title": category_field.replace("_", " ").title(),
            },
            "x": {"field": value_field, "type": "quantitative", "title": value_title},
            "tooltip": [
                {"field": category_field, "type": "nominal"},
                {"field": value_field, "type": "quantitative", "title": value_title, "format": ",.2f"},
            ],
        }
        return base

    if len(numeric) >= 2:
        x_field = numeric[0]
        y_field = value_field if value_field != x_field else numeric[1]
        base["height"] = 400
        base["mark"] = {"type": "point", "tooltip": True}
        base["encoding"] = {
            "x": {"field": x_field, "type": "quantitative"},
            "y": {"field": y_field, "type": "quantitative"},
            "tooltip": [{"field": x_field}, {"field": y_field}],
        }
        return base
    return None


def finalize_agent_visualization(
    text: str,
    artifacts: dict[str, Any] | None,
    *,
    user_question: str,
    enabled: bool,
    title: str = "Visualization",
) -> tuple[str, bool]:
    """Ensure chartable agent results carry a persisted Vega-Lite spec."""
    if not enabled or not isinstance(artifacts, dict) or _NO_VISUALIZATION_RE.search(user_question or ""):
        return text, False
    spec = artifacts.get("vega_spec")
    if not is_vega_lite_spec(spec):
        spec = build_fallback_vega_spec(artifacts, title=title)
    if not is_vega_lite_spec(spec):
        if "Visualization generated below" in text:
            text = text.replace("_Visualization generated below._", "No visualization was generated for this response.")
        return text, False
    artifacts["vega_spec"] = spec
    if not _VISUALIZATION_HEADING_RE.search(text):
        text = f"{text.rstrip()}\n\n## The Visualization\n\n_Visualization generated below._"
    return text, True
