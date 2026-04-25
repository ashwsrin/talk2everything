from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Dict, List

from oci_openai import OciOpenAI, OciUserPrincipalAuth

from app.agent import OPENAI_MODEL_ID, oci_response_to_aimessage
from app.config import settings

logger = logging.getLogger(__name__)

_SUGGEST_SYSTEM_PROMPT = (
    "You generate natural-language follow-up questions for business users after an NL2SQL analysis. "
    "Base every suggestion only on the provided user question, assistant answer, NL2SQL artifacts, and tool outputs. "
    "Keep the suggestions business-friendly, specific, and non-technical. "
    "Prefer descriptive, comparative, trend, ranking, segmentation, and time-period follow-up questions. "
    "Avoid table names, column names, SQL, schema jargon, raw filter syntax, or implementation details. "
    "Do not suggest root-cause, causal, contributing-factor, diagnostic, or prescriptive questions. "
    "Do not ask why something happened, what is causing it, what factors contributed, or how to fix, improve, reduce, optimize, or solve a problem. "
    "Do not suggest strategies, recommendations, actions, remediation steps, or process changes. "
    "Do not invent metrics, entities, time periods, or dimensions that are not supported by the provided context. "
    "Return strict JSON with exactly this key: suggestions (array of 4 to 6 strings)."
)

_DISALLOWED_SUGGESTION_PATTERNS = (
    r"\broot cause\b",
    r"\broot causes\b",
    r"\bcause of\b",
    r"\bcauses of\b",
    r"\bwhat caused\b",
    r"\bwhat causes\b",
    r"\bwhat is causing\b",
    r"\bwhat's causing\b",
    r"\bwhy did\b",
    r"\bwhy does\b",
    r"\bwhy do\b",
    r"\bwhy is\b",
    r"\bwhy are\b",
    r"\bdriver of\b",
    r"\bdrivers of\b",
    r"\bfactor contributing\b",
    r"\bfactors contributing\b",
    r"\bcontributing factor\b",
    r"\bcontributing factors\b",
    r"\bcontributed to\b",
    r"\bcontributing to\b",
    r"\bhow do we fix\b",
    r"\bhow can we fix\b",
    r"\bhow do i fix\b",
    r"\bhow can i fix\b",
    r"\bhow do we improve\b",
    r"\bhow can we improve\b",
    r"\bhow do we reduce\b",
    r"\bhow can we reduce\b",
    r"\bhow do we optimize\b",
    r"\bhow can we optimize\b",
    r"\bwhat strategies\b",
    r"\bwhich strategies\b",
    r"\bwhat should we do\b",
    r"\bwhat actions\b",
    r"\brecommend\b",
    r"\brecommendation\b",
    r"\brecommendations\b",
    r"\bactionable\b",
    r"\bfix problems\b",
)


def _extract_json_object(text: str) -> Dict[str, Any]:
    raw = (text or "").strip()
    candidates: List[str] = []

    fenced = re.findall(r"```json\s*(\{.*?\})\s*```", raw, flags=re.IGNORECASE | re.DOTALL)
    candidates.extend(fenced)
    if raw:
        candidates.append(raw)
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        candidates.append(raw[start:end + 1])

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            continue
    return {}


def _truncate_text(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split()).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def _compact_artifacts(artifacts: Dict[str, Any]) -> Dict[str, Any]:
    subject_area = artifacts.get("subject_area") if isinstance(artifacts.get("subject_area"), dict) else None
    analysis_insights = artifacts.get("analysis_insights") if isinstance(artifacts.get("analysis_insights"), dict) else None

    compact: Dict[str, Any] = {
        "table_name": _truncate_text(artifacts.get("table_name"), 120),
        "row_count": artifacts.get("row_count"),
        "sql": _truncate_text(artifacts.get("sql"), 1800),
        "working_tables": artifacts.get("working_tables")[:4] if isinstance(artifacts.get("working_tables"), list) else [],
        "table_candidates": artifacts.get("table_candidates")[:4] if isinstance(artifacts.get("table_candidates"), list) else [],
        "metrics": artifacts.get("metrics")[:5] if isinstance(artifacts.get("metrics"), list) else [],
        "anomalies": artifacts.get("anomalies")[:4] if isinstance(artifacts.get("anomalies"), list) else [],
        "sample_previews": artifacts.get("sample_previews")[:2] if isinstance(artifacts.get("sample_previews"), list) else [],
        "lineage": artifacts.get("lineage")[:8] if isinstance(artifacts.get("lineage"), list) else [],
    }

    if subject_area:
        compact["subject_area"] = {
            "subject_area_name": subject_area.get("subject_area_name"),
            "reasoning": _truncate_text(subject_area.get("reasoning"), 500),
            "matched_signals": subject_area.get("matched_signals")[:6] if isinstance(subject_area.get("matched_signals"), list) else [],
            "mapped_tables": subject_area.get("mapped_tables")[:4] if isinstance(subject_area.get("mapped_tables"), list) else [],
        }

    if analysis_insights:
        compact["analysis_insights"] = {
            "overview": analysis_insights.get("overview")[:3] if isinstance(analysis_insights.get("overview"), list) else [],
            "statistics": analysis_insights.get("statistics")[:3] if isinstance(analysis_insights.get("statistics"), list) else [],
            "trends": analysis_insights.get("trends")[:3] if isinstance(analysis_insights.get("trends"), list) else [],
            "correlations": analysis_insights.get("correlations")[:3] if isinstance(analysis_insights.get("correlations"), list) else [],
            "anomalies": analysis_insights.get("anomalies")[:3] if isinstance(analysis_insights.get("anomalies"), list) else [],
        }

    return compact


def _compact_tool_calls(tool_calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    compact: List[Dict[str, Any]] = []
    for call in tool_calls[:8]:
        if not isinstance(call, dict):
            continue
        compact.append(
            {
                "name": _truncate_text(call.get("name"), 120),
                "args": call.get("args") if isinstance(call.get("args"), dict) else {},
                "output_excerpt": _truncate_text(call.get("output"), 2500),
            }
        )
    return compact


def _clean_suggestions(items: Any, limit: int = 6) -> List[str]:
    if not isinstance(items, list):
        return []

    out: List[str] = []
    seen = set()
    for item in items:
        text = _truncate_text(item, 220)
        text = re.sub(r"^[\"'`]+|[\"'`]+$", "", text).strip()
        if not text:
            continue
        if not text.endswith("?"):
            text = text.rstrip(".! ") + "?"
        lowered = text.lower()
        if any(re.search(pattern, lowered) for pattern in _DISALLOWED_SUGGESTION_PATTERNS):
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= limit:
            break
    return out


def _generate_nl2sql_suggestions_sync(
    user_question: str,
    assistant_answer: str,
    artifacts: Dict[str, Any],
    tool_calls: List[Dict[str, Any]],
) -> List[str]:
    compact_payload = {
        "user_question": _truncate_text(user_question, 1200),
        "assistant_answer": _truncate_text(assistant_answer, 3000),
        "artifacts": _compact_artifacts(artifacts),
        "tool_calls": _compact_tool_calls(tool_calls),
    }
    payload_json = json.dumps(compact_payload, default=str)

    client = OciOpenAI(
        region=settings.region,
        auth=OciUserPrincipalAuth(
            config_file=settings.oci_config_file,
            profile_name=settings.oci_profile,
        ),
        compartment_id=settings.compartment_id,
    )

    response = client.responses.create(
        model=OPENAI_MODEL_ID,
        input=[
            {"role": "system", "content": _SUGGEST_SYSTEM_PROMPT},
            {"role": "user", "content": payload_json},
        ],
        store=False,
        stream=False,
        max_output_tokens=400,
        temperature=0.2,
    )
    ai = oci_response_to_aimessage(response)
    parsed = _extract_json_object(ai.content or "")
    return _clean_suggestions(parsed.get("suggestions"))


async def generate_nl2sql_suggestions(
    user_question: str,
    assistant_answer: str,
    artifacts: Dict[str, Any],
    tool_calls: List[Dict[str, Any]],
) -> List[str]:
    if not isinstance(artifacts, dict) or not artifacts:
        return []
    if not str(user_question or "").strip():
        return []
    try:
        return await asyncio.to_thread(
            _generate_nl2sql_suggestions_sync,
            user_question,
            assistant_answer,
            artifacts,
            tool_calls,
        )
    except Exception:
        logger.exception("NL2SQL suggestion generation failed")
        return []
