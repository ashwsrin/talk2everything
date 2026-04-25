from __future__ import annotations

from typing import Any, Iterable, List, Literal, Optional, Sequence, TypedDict
import re
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from nl2sql_mcp_server import determine_subject_area as determine_subject_area_tool


ClarificationType = Literal["subject_area_ambiguous", "missing_timeframe"]


class ClarificationOption(TypedDict):
    value: str
    label: str


class ClarificationPayload(TypedDict, total=False):
    interrupt_type: Literal["clarification"]
    clarification_id: str
    clarification_type: ClarificationType
    question: str
    options: List[ClarificationOption]
    allow_free_text: bool
    status: Literal["pending", "resolved"]
    resolved_subject_area: str
    resolved_timeframe: str
    metric_id: str
    metric_label: str


class MetricRule(TypedDict):
    metric_id: str
    label: str
    aliases: List[str]
    subject_area: str
    requires_timeframe: bool
    allowed_timeframes: List[ClarificationOption]
    default_allowed: bool


_METRIC_RULES: List[MetricRule] = [
    {
        "metric_id": "net_profit",
        "label": "net profit",
        "aliases": ["net profit", "net income", "profit after tax", "pat"],
        "subject_area": "Finance",
        "requires_timeframe": True,
        "allowed_timeframes": [
            {"value": "monthly", "label": "Monthly"},
            {"value": "quarterly", "label": "Quarterly"},
            {"value": "yearly", "label": "Yearly"},
        ],
        "default_allowed": False,
    }
]


_SUBJECT_AREA_ALIASES: dict[str, tuple[str, ...]] = {
    "Finance": ("finance", "financial", "financials", "revenue", "profit", "ebitda", "budget"),
    "Human Resources": ("human resources", "hr", "employee", "headcount", "payroll", "hiring", "recruiting"),
    "Supply Chain Management": ("supply chain", "supplier", "vendor", "warehouse", "inventory", "purchase order"),
}

_MONTH_PATTERN = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\b",
    re.IGNORECASE,
)
_QUARTER_PATTERN = re.compile(r"\b(q[1-4]|quarter\s*[1-4]|this quarter|last quarter|quarterly)\b", re.IGNORECASE)
_YEAR_PATTERN = re.compile(
    r"\b(this year|last year|yearly|annual|annually|fiscal year|fy\s*\d{2,4}|20\d{2})\b",
    re.IGNORECASE,
)
_MONTHLY_PATTERN = re.compile(r"\b(this month|last month|monthly|mtd|month to date)\b", re.IGNORECASE)


def _determine_subject_area(question: str) -> dict[str, Any]:
    resolver = getattr(determine_subject_area_tool, "fn", None)
    if callable(resolver):
        result = resolver(question)
        return result if isinstance(result, dict) else {}
    if callable(determine_subject_area_tool):
        result = determine_subject_area_tool(question)
        return result if isinstance(result, dict) else {}
    return {}


def _message_text(message: BaseMessage) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                text = str(part.get("text") or "").strip()
                if text:
                    parts.append(text)
        return "\n".join(parts).strip()
    return str(content or "").strip()


def _last_user_turn(messages: Sequence[BaseMessage]) -> tuple[Optional[str], int]:
    for idx in range(len(messages) - 1, -1, -1):
        if isinstance(messages[idx], HumanMessage):
            text = _message_text(messages[idx])
            if text:
                return text, idx
    return None, -1


def _recent_history_texts(messages: Sequence[BaseMessage], *, limit: int = 6) -> list[str]:
    texts: list[str] = []
    for message in reversed(messages):
        if not isinstance(message, (HumanMessage, AIMessage)):
            continue
        text = _message_text(message)
        if not text:
            continue
        texts.append(text)
        if len(texts) >= limit:
            break
    return list(reversed(texts))


def _match_metric(question: str) -> Optional[MetricRule]:
    question_lower = (question or "").lower()
    for rule in _METRIC_RULES:
        for alias in rule["aliases"]:
            if alias and alias in question_lower:
                return rule
    return None


def _detect_timeframe(text: str) -> Optional[str]:
    normalized = (text or "").strip()
    if not normalized:
        return None
    if _MONTH_PATTERN.search(normalized) or _MONTHLY_PATTERN.search(normalized):
        return "monthly"
    if _QUARTER_PATTERN.search(normalized):
        return "quarterly"
    if _YEAR_PATTERN.search(normalized):
        return "yearly"
    return None


def _resolve_timeframe_from_history(messages: Sequence[BaseMessage]) -> Optional[str]:
    for text in reversed(_recent_history_texts(messages, limit=4)):
        timeframe = _detect_timeframe(text)
        if timeframe:
            return timeframe
    return None


def _resolve_subject_area_from_history(
    history_messages: Sequence[BaseMessage],
    candidate_names: Iterable[str],
) -> Optional[str]:
    candidates = [name for name in candidate_names if isinstance(name, str) and name.strip()]
    if not candidates:
        return None

    combined = "\n".join(_recent_history_texts(history_messages, limit=6)).strip()
    if combined:
        result = _determine_subject_area(combined)
        best_match = result.get("best_match") if isinstance(result, dict) else None
        best_name = (
            str(best_match.get("subject_area_name") or "").strip()
            if isinstance(best_match, dict)
            else ""
        )
        if best_name and not bool(result.get("ambiguous")) and best_name in candidates:
            return best_name

    combined_lower = combined.lower()
    for candidate in candidates:
        aliases = _SUBJECT_AREA_ALIASES.get(candidate, ())
        if any(alias in combined_lower for alias in aliases):
            return candidate
    return None


def _normalize_selected_label(response: dict[str, Any]) -> str:
    free_text = str(response.get("free_text") or "").strip()
    if free_text:
        return free_text
    label = str(response.get("label") or "").strip()
    if label:
        return label
    return str(response.get("value") or "").strip()


def evaluate_clarification_need(messages: Sequence[BaseMessage]) -> Optional[ClarificationPayload]:
    question, question_index = _last_user_turn(messages)
    if not question or question_index < 0:
        return None

    history_messages = messages[:question_index]
    metric = _match_metric(question)
    subject_area_result = _determine_subject_area(question)
    best_match = subject_area_result.get("best_match") if isinstance(subject_area_result, dict) else None
    candidate_rows = subject_area_result.get("candidates") if isinstance(subject_area_result, dict) else []
    candidate_names = [
        str(candidate.get("subject_area_name") or "").strip()
        for candidate in candidate_rows
        if isinstance(candidate, dict) and str(candidate.get("subject_area_name") or "").strip()
    ]

    resolved_subject_area = ""
    if isinstance(best_match, dict):
        candidate_name = str(best_match.get("subject_area_name") or "").strip()
        if candidate_name and not bool(subject_area_result.get("ambiguous")):
            resolved_subject_area = candidate_name

    if not resolved_subject_area and metric:
        metric_subject_area = str(metric.get("subject_area") or "").strip()
        if metric_subject_area and (not candidate_names or metric_subject_area in candidate_names):
            resolved_subject_area = metric_subject_area

    if not resolved_subject_area:
        history_subject_area = _resolve_subject_area_from_history(history_messages, candidate_names)
        if history_subject_area:
            resolved_subject_area = history_subject_area

    if bool(subject_area_result.get("ambiguous")) and not resolved_subject_area and candidate_names:
        options: List[ClarificationOption] = []
        seen: set[str] = set()
        for candidate_name in candidate_names[:3]:
            if candidate_name in seen:
                continue
            seen.add(candidate_name)
            options.append({"value": candidate_name, "label": candidate_name})
        if options:
            return {
                "interrupt_type": "clarification",
                "clarification_id": f"clar_{uuid4().hex}",
                "clarification_type": "subject_area_ambiguous",
                "question": "Which area is this about?",
                "options": options,
                "allow_free_text": False,
                "status": "pending",
            }

    explicit_timeframe = _detect_timeframe(question)
    history_timeframe = _resolve_timeframe_from_history(history_messages)
    resolved_timeframe = explicit_timeframe or history_timeframe or ""

    if metric and metric.get("requires_timeframe") and not resolved_timeframe:
        options = list(metric.get("allowed_timeframes") or [])
        if options:
            return {
                "interrupt_type": "clarification",
                "clarification_id": f"clar_{uuid4().hex}",
                "clarification_type": "missing_timeframe",
                "question": f"Which timeframe do you need the {metric['label']} for?",
                "options": options,
                "allow_free_text": True,
                "status": "pending",
                "metric_id": metric["metric_id"],
                "metric_label": metric["label"],
                "resolved_subject_area": resolved_subject_area or str(metric.get("subject_area") or ""),
            }

    return None


def clarification_messages_for_resume(
    payload: dict[str, Any],
    resume_value: dict[str, Any],
) -> tuple[str, str, dict[str, Any]]:
    response_raw = resume_value.get("clarification_response") if isinstance(resume_value, dict) else None
    response = response_raw if isinstance(response_raw, dict) else {}
    user_text = _normalize_selected_label(response)
    context: dict[str, Any] = {
        "clarification_id": str(payload.get("clarification_id") or "").strip(),
        "clarification_type": str(payload.get("clarification_type") or "").strip(),
        "selected_value": str(response.get("value") or "").strip(),
        "selected_label": user_text,
    }
    if response.get("free_text") is not None:
        context["free_text"] = str(response.get("free_text") or "")
    clarification_type = context.get("clarification_type")
    if clarification_type == "subject_area_ambiguous":
        context["resolved_subject_area"] = str(response.get("value") or user_text).strip()
    if clarification_type == "missing_timeframe":
        context["resolved_timeframe"] = str(response.get("value") or user_text).strip()
    return str(payload.get("question") or "").strip(), user_text, context
