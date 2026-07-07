from __future__ import annotations

from typing import Any, Dict, List, Tuple


NO_CHART_PHRASES = (
    "no chart",
    "no visualization",
    "no visualisation",
    "do not chart",
    "don't chart",
    "text only",
    "just the value",
    "only the value",
)

CHART_PHRASES = (
    "chart",
    "graph",
    "plot",
    "visualize",
    "visualise",
    "visualization",
    "visualisation",
    "bar chart",
    "line chart",
    "pie chart",
)


def user_disallowed_visualization(text: str) -> bool:
    normalized = (text or "").lower()
    return any(phrase in normalized for phrase in NO_CHART_PHRASES)


def user_requested_visualization(text: str) -> bool:
    normalized = (text or "").lower()
    return any(phrase in normalized for phrase in CHART_PHRASES)


def _is_number(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        stripped = value.strip().replace(",", "")
        if not stripped:
            return False
        try:
            float(stripped)
            return True
        except ValueError:
            return False
    return False


def _normalize_rows(artifacts: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = artifacts.get("result_rows")
    if isinstance(rows, list):
        return [r for r in rows if isinstance(r, dict)]
    return []


def is_chartable_artifacts(artifacts: Dict[str, Any]) -> Tuple[bool, str]:
    rows = _normalize_rows(artifacts)
    if not rows:
        return False, "No tabular result rows were available."
    if len(rows) == 1 and len(rows[0].keys()) <= 1:
        return False, "The result is a single scalar value."

    keys = [str(k) for k in rows[0].keys()]
    if len(keys) < 2:
        return False, "The result does not have enough fields to plot."

    numeric_fields = []
    dimension_fields = []
    for key in keys:
        values = [row.get(key) for row in rows[:50] if row.get(key) is not None]
        if values and sum(1 for value in values if _is_number(value)) >= max(1, len(values) // 2):
            numeric_fields.append(key)
        else:
            dimension_fields.append(key)

    if numeric_fields and dimension_fields and len(rows) >= 2:
        return True, "The result has rows with at least one measure and one dimension."
    if len(numeric_fields) >= 2 and len(rows) >= 2:
        return True, "The result has multiple numeric fields that can be compared."
    return False, "The result does not contain a chartable measure/dimension structure."


def should_visualize(
    user_question: str,
    artifacts: Dict[str, Any],
    visualization_config: Dict[str, Any],
) -> Tuple[bool, str]:
    if not visualization_config.get("enabled", True):
        return False, "Visualization is disabled for this workflow."
    if visualization_config.get("respect_user_no_chart", True) and user_disallowed_visualization(user_question):
        return False, "The user asked for a text-only answer."

    requested = user_requested_visualization(user_question)
    chartable, reason = is_chartable_artifacts(artifacts)
    if not chartable:
        if requested:
            return False, reason
        return False, reason

    if visualization_config.get("require_explicit_chart_request", False) and not requested:
        return False, "The workflow requires an explicit chart request."
    if requested or visualization_config.get("auto_when_chartable", True):
        return True, reason
    return False, "Automatic visualization is disabled."
