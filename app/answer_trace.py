"""Build business-safe, inspectable summaries of how an answer was produced.

The trace deliberately describes observable execution steps and evidence. It is
not a chain-of-thought transcript and never includes prompts, raw tool output,
SQL text, table names, or tool arguments.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from app.sql_business_reasoning import (
    build_query_semantics,
    build_sql_business_reasoning,
    describe_query_semantics,
)


TRACE_VERSION = 2


def _text(value: Any) -> str:
    return str(value or "").strip()


def _tool_name(call: Any) -> str:
    if not isinstance(call, dict):
        return ""
    return _text(call.get("name") or call.get("tool_name"))


def _join_labels(values: Any) -> str:
    labels = [str(item or "").strip() for item in values] if isinstance(values, list) else []
    labels = [label for label in labels if label]
    if not labels:
        return ""
    if len(labels) == 1:
        return labels[0]
    if len(labels) == 2:
        return f"{labels[0]} and {labels[1]}"
    return f"{', '.join(labels[:-1])}, and {labels[-1]}"


def _semantic_measure(semantics: Any) -> str:
    measure = semantics.get("measure") if isinstance(semantics, dict) else None
    return _text(measure.get("label")) if isinstance(measure, dict) else ""


def _semantic_dimensions(semantics: Any) -> List[str]:
    values = semantics.get("dimensions") if isinstance(semantics, dict) else None
    if not isinstance(values, list):
        return []
    return [
        _text(item.get("label")) for item in values
        if isinstance(item, dict) and item.get("role") == "grouping" and _text(item.get("label"))
    ]


def _semantic_timeframe(semantics: Any) -> str:
    values = semantics.get("filters") if isinstance(semantics, dict) else None
    if not isinstance(values, list):
        return ""
    for item in values:
        if isinstance(item, dict) and item.get("label") == "reporting period":
            return _text(item.get("value"))
    return ""


def _legacy_semantics(reasoning: Any) -> Dict[str, Any]:
    if not isinstance(reasoning, dict):
        return {}
    return {
        "version": 0,
        "kind": "relational_query",
        "measure": {
            "label": reasoning.get("measure"),
            "aggregation": reasoning.get("aggregation") or "select",
        },
        "dimensions": [
            {"label": item, "role": "grouping"}
            for item in reasoning.get("dimensions", []) if item
        ],
        "filters": ([{
            "label": "reporting period",
            "operator": "within",
            "value": reasoning.get("timeframe"),
        }] if reasoning.get("timeframe") else []),
        "grain": f"one result per {_join_labels(reasoning.get('dimensions'))}" if reasoning.get("dimensions") else "one result for the requested scope",
        "joins": [],
        "safeguards": [],
        "validation": {
            "metadata_used": reasoning.get("metadata_validated") is True,
            "source_count": reasoning.get("source_count"),
            "result_row_count": reasoning.get("result_row_count"),
        },
    }


def _friendly_step(tool_name: str, artifacts: Dict[str, Any]) -> tuple[str, Optional[str]]:
    name = tool_name.lower()
    subject = artifacts.get("subject_area") if isinstance(artifacts.get("subject_area"), dict) else {}
    subject_name = _text(subject.get("subject_area_name"))
    row_count = artifacts.get("row_count")
    query_semantics = artifacts.get("query_semantics") if isinstance(artifacts.get("query_semantics"), dict) else {}

    if name.endswith("list_subject_areas") or name.endswith("determine_subject_area"):
        detail = f"Treated this as a {subject_name} question." if subject_name else "Identified the business area relevant to the question."
        return "Understood the request", detail
    if name.endswith("search_schema_objects"):
        area = f" in {subject_name}" if subject_name else ""
        return "Located the relevant business data", f"Matched the question to the available business information{area}."
    if name.endswith("get_table_metadata"):
        measure = _semantic_measure(query_semantics)
        dimension_values = _semantic_dimensions(query_semantics)
        fields = _join_labels([item for item in [measure, *dimension_values] if item])
        if fields:
            return "Checked the business definitions", f"Verified the metadata labels and definitions for {fields} before constructing the query."
        return "Checked the available data fields", "Verified that the information needed for the calculation was available."
    if name.endswith("get_sample_data"):
        return "Validated the available values", "Checked representative values before calculating the result."
    if name.endswith("execute_read_only_sql") or name.endswith("execute_sql"):
        business_detail = describe_query_semantics(query_semantics, fallback_row_count=row_count)
        if business_detail:
            return "Calculated the result", business_detail
        detail = None
        if isinstance(row_count, int):
            detail = f"Calculated the answer and returned {row_count} result row{'s' if row_count != 1 else ''}."
        return "Calculated the result", detail or "Calculated the result from the matched business data."
    if name.endswith("analyze_data_insights") or "analy" in name:
        return "Reviewed the result for insights", "Checked the result for useful patterns, trends, and exceptions."
    if name.endswith("generate_vega_spec") or "visual" in name or "chart" in name:
        return "Prepared the visualization", "Selected a visual presentation suited to the result."
    if "search" in name or "web" in name:
        return "Checked connected sources", "Retrieved relevant information and used it as evidence for the answer."
    if any(token in name for token in ("calculate", "compute", "forecast", "score")):
        return "Applied the requested calculation", "Used the connected capability's result to prepare the answer."
    if any(token in name for token in ("email", "message", "notify", "notification")):
        return "Completed the requested action", "Used the appropriate connected service after validating the request."
    return "Used a connected capability", "Completed a supporting step needed to prepare the answer."


def _public_step_kind(internal_kind: Any) -> str:
    kind = _text(internal_kind).lower()
    if kind == "subject_area":
        return "interpretation"
    if kind in {"schema_search", "metadata", "sample_data"}:
        return "data_validation"
    if kind == "sql_execution":
        return "calculation"
    if kind == "insight_analysis":
        return "analysis"
    if kind == "visualization":
        return "visualization"
    return "supporting_action"


def _append_step(
    steps: List[Dict[str, Any]],
    *,
    title: str,
    detail: Optional[str] = None,
    kind: str = "supporting_action",
    status: str = "completed",
) -> None:
    key = (title.strip().lower(), (detail or "").strip().lower())
    if any((item["title"].lower(), _text(item.get("detail")).lower()) == key for item in steps):
        return
    steps.append(
        {
            "id": f"step-{len(steps) + 1}",
            "kind": kind,
            "title": title,
            "detail": detail,
            "status": status if status in {"running", "completed", "error"} else "completed",
            "visibility": "business",
        }
    )


def _iter_worker_executions(capture: Dict[str, Any]) -> Iterable[Dict[str, Any]]:
    executions = capture.get("worker_executions")
    if not isinstance(executions, list):
        return []
    return [item for item in executions if isinstance(item, dict)]


def build_answer_trace(
    *,
    capture: Optional[Dict[str, Any]] = None,
    tool_calls: Optional[List[Dict[str, Any]]] = None,
    mode: Optional[str] = None,
    run_id: Optional[str] = None,
    status: str = "completed",
    source_label: Optional[str] = None,
    nl2sql_artifacts: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Return a concise public trace, or ``None`` when there is nothing useful to show."""

    capture = capture if isinstance(capture, dict) else {}
    artifacts = nl2sql_artifacts if isinstance(nl2sql_artifacts, dict) else capture.get("nl2sql_artifacts")
    artifacts = dict(artifacts) if isinstance(artifacts, dict) else {}
    if not isinstance(artifacts.get("query_semantics"), dict) and artifacts.get("sql"):
        semantics_kwargs = {
            "sql": str(artifacts.get("sql") or ""),
            "rows": artifacts.get("result_rows"),
            "value_field": _text(artifacts.get("value_field")) or None,
            "entity_field": _text(artifacts.get("entity_field")) or None,
            "dimension_fields": artifacts.get("dimension_fields"),
            "metadata_columns": artifacts.get("metadata_columns"),
            "working_tables": artifacts.get("working_tables"),
        }
        query_semantics = build_query_semantics(**semantics_kwargs)
        sql_reasoning = build_sql_business_reasoning(**semantics_kwargs)
        if query_semantics:
            artifacts["query_semantics"] = query_semantics
        if sql_reasoning:
            artifacts["sql_reasoning"] = sql_reasoning
    if not isinstance(artifacts.get("query_semantics"), dict) and isinstance(artifacts.get("sql_reasoning"), dict):
        artifacts["query_semantics"] = _legacy_semantics(artifacts["sql_reasoning"])
    calls = [item for item in (tool_calls or []) if isinstance(item, dict)]
    if not calls:
        captured_calls = capture.get("agent_center_tool_calls")
        if isinstance(captured_calls, list):
            calls = [item for item in captured_calls if isinstance(item, dict)]

    steps: List[Dict[str, Any]] = []
    lineage = artifacts.get("lineage")
    if isinstance(lineage, list):
        for entry in lineage:
            if not isinstance(entry, dict):
                continue
            tool_name = _text(entry.get("tool_name"))
            if not tool_name:
                continue
            title, detail = _friendly_step(tool_name, artifacts)
            _append_step(steps, title=title, detail=detail, kind=_public_step_kind(entry.get("kind")))

    workers = list(_iter_worker_executions(capture))
    if not steps and workers:
        for worker in workers:
            worker_name = _text(worker.get("worker_name")) or "specialist capability"
            worker_calls = worker.get("tool_calls") if isinstance(worker.get("tool_calls"), list) else []
            detail = f"Completed {len(worker_calls)} supporting action{'s' if len(worker_calls) != 1 else ''}." if worker_calls else "Completed its assigned part of the request."
            _append_step(steps, title=f"Used {worker_name}", detail=detail, kind="specialist")

    if not steps:
        for call in calls:
            name = _tool_name(call)
            if not name:
                continue
            title, detail = _friendly_step(name, artifacts)
            call_status = "error" if _text(call.get("status")).lower() == "error" else "completed"
            _append_step(steps, title=title, detail=detail, status=call_status)

    if source_label and not steps:
        _append_step(
            steps,
            title=f"Consulted {source_label}",
            detail="Used the connected specialist response to prepare this answer.",
            kind="specialist",
        )

    has_model_response = bool(capture.get("full_prompt") or capture.get("raw_response"))
    if not steps and has_model_response:
        _append_step(
            steps,
            title="Reviewed the request and context",
            detail="Used the conversation context and the agent's configured business instructions.",
            kind="interpretation",
        )
        _append_step(
            steps,
            title="Prepared the response",
            detail="Generated the answer without invoking an external data capability.",
            kind="response",
        )

    if not steps:
        return None

    subject = artifacts.get("subject_area") if isinstance(artifacts.get("subject_area"), dict) else {}
    subject_name = _text(subject.get("subject_area_name"))
    row_count = artifacts.get("row_count")
    query_semantics = artifacts.get("query_semantics") if isinstance(artifacts.get("query_semantics"), dict) else {}
    measure = _semantic_measure(query_semantics)
    dimensions = _join_labels(_semantic_dimensions(query_semantics))
    timeframe = _semantic_timeframe(query_semantics)
    if measure:
        summary = f"Calculated {measure}"
        if dimensions:
            summary += f" by {dimensions}"
        if timeframe:
            summary += f" for {timeframe}"
        if isinstance(row_count, int):
            summary += f" and returned {row_count} result row{'s' if row_count != 1 else ''}"
        summary += "."
    elif subject_name and isinstance(row_count, int):
        summary = f"Used {subject_name} data and returned {row_count} result row{'s' if row_count != 1 else ''}."
    elif subject_name:
        summary = f"Used {subject_name} data to prepare the answer."
    elif source_label:
        summary = f"Used {source_label} to prepare the answer."
    elif workers:
        summary = f"Coordinated {len(workers)} specialist step{'s' if len(workers) != 1 else ''} to prepare the answer."
    elif has_model_response and not calls:
        summary = "Answered from the conversation context and configured agent instructions; no external data tools were used."
    else:
        summary = f"Completed {len(steps)} supporting step{'s' if len(steps) != 1 else ''} using connected capabilities."

    assumptions: List[str] = []
    if bool(subject.get("ambiguous")) and subject_name:
        assumptions.append(f"The request was interpreted as a {subject_name} question.")

    caveats: List[str] = []
    if artifacts.get("result_truncated") is True:
        limit = artifacts.get("row_limit")
        caveats.append(
            f"More records exist; the result was capped to the first {limit} rows."
            if isinstance(limit, int)
            else "More records exist; the returned result was capped."
        )
    message = _text(artifacts.get("message"))
    if message and ("no rows" in message.lower() or "no data" in message.lower()):
        caveats.append(message)
    warning = _text(subject.get("warning"))
    if warning:
        caveats.append(warning)

    suggestions = artifacts.get("suggestions")
    safe_suggestions = [
        _text(item) for item in suggestions if _text(item)
    ][:4] if isinstance(suggestions, list) else []

    sources: List[Dict[str, str]] = []
    if subject_name:
        sources.append({"label": f"{subject_name} business data"})
    elif source_label:
        sources.append({"label": source_label})

    answer_kind = (
        "query" if query_semantics
        else "delegated" if source_label
        else "supervised" if workers
        else "tool_assisted" if calls
        else "model_only"
    )
    trace = {
        "version": TRACE_VERSION,
        "answer_kind": answer_kind,
        "run_id": _text(run_id) or None,
        "mode": _text(mode) or None,
        "status": status if status in {"running", "completed", "error"} else "completed",
        "summary": summary,
        "steps": steps,
        "assumptions": assumptions,
        "caveats": caveats,
        "sources": sources,
        "suggestions": safe_suggestions,
    }
    if query_semantics:
        trace["query_semantics"] = query_semantics
    return trace
