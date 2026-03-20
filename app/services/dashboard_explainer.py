from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional

from oci_openai import OciOpenAI, OciUserPrincipalAuth

from app.agent import OPENAI_MODEL_ID, oci_response_to_aimessage
from app.config import settings

logger = logging.getLogger(__name__)

_EXPLAIN_SYSTEM_PROMPT = (
    "You explain analytics dashboard visualizations for business users. "
    "Use only the data provided. Do not invent trends or causes that are not supported by the rows. "
    "Return strict JSON with exactly these keys: "
    "overview (string), insights (array of 3 to 5 short strings), caveats (array of short strings)."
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


def _clean_lines(items: Any, limit: int) -> List[str]:
    if not isinstance(items, list):
        return []
    out: List[str] = []
    for item in items:
        text = " ".join(str(item or "").split()).strip()
        if text:
            out.append(text[:280])
        if len(out) >= limit:
            break
    return out


def _fallback_overview(title: str, viz_type: str, row_count: int, truncated: bool) -> str:
    parts = [f"This visualization summarizes {row_count} row(s)"]
    if title.strip():
        parts.append(f"for {title.strip()}")
    if viz_type.strip():
        parts.append(f"using a {viz_type.replace('_', ' ')} chart")
    message = " ".join(parts) + "."
    if truncated:
        message += " Insights are based on a truncated sample of the displayed data."
    return message


def _generate_visualization_explanation_sync(
    title: str,
    sql_query: str,
    viz_type: str,
    x_field: Optional[str],
    y_field: Optional[str],
    z_field: Optional[str],
    rows: List[Dict[str, Any]],
) -> Dict[str, Any]:
    capped_rows = rows[:150]
    truncated = len(rows) > len(capped_rows)
    rows_json = json.dumps(capped_rows, default=str)

    user_prompt = (
        f"Visualization title: {title.strip() or 'Untitled visualization'}\n"
        f"Visualization type: {(viz_type or '').strip() or 'unknown'}\n"
        f"X field: {(x_field or '').strip() or 'n/a'}\n"
        f"Y field: {(y_field or '').strip() or 'n/a'}\n"
        f"Z field: {(z_field or '').strip() or 'n/a'}\n"
        f"Row count in visualization: {len(rows)}\n"
        f"Data truncated for analysis: {'yes' if truncated else 'no'}\n"
        f"SQL query:\n{(sql_query or '').strip()[:1500]}\n\n"
        f"Rows (JSON):\n{rows_json[:24000]}"
    )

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
            {"role": "system", "content": _EXPLAIN_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        store=False,
        stream=False,
        max_output_tokens=500,
        temperature=0.2,
    )
    ai = oci_response_to_aimessage(response)
    parsed = _extract_json_object(ai.content or "")

    overview = " ".join(str(parsed.get("overview", "")).split()).strip()
    insights = _clean_lines(parsed.get("insights"), 5)
    caveats = _clean_lines(parsed.get("caveats"), 3)

    if not overview:
        overview = _fallback_overview(title, viz_type, len(rows), truncated)
    if truncated and not any("truncat" in item.lower() or "sample" in item.lower() for item in caveats):
        caveats.append("Insights are based on a capped sample of the displayed rows for performance.")

    return {
        "overview": overview,
        "insights": insights,
        "caveats": caveats,
        "row_count": len(rows),
        "sample_size": len(capped_rows),
        "truncated": truncated,
    }


async def generate_visualization_explanation(
    title: str,
    sql_query: str,
    viz_type: str,
    x_field: Optional[str],
    y_field: Optional[str],
    z_field: Optional[str],
    rows: List[Dict[str, Any]],
) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(
            _generate_visualization_explanation_sync,
            title,
            sql_query,
            viz_type,
            x_field,
            y_field,
            z_field,
            rows,
        )
    except Exception:
        logger.exception("Visualization explanation generation failed")
        truncated = len(rows) > 150
        return {
            "overview": _fallback_overview(title, viz_type, len(rows), truncated),
            "insights": [],
            "caveats": ["Automated explanation is temporarily unavailable."],
            "row_count": len(rows),
            "sample_size": min(len(rows), 150),
            "truncated": truncated,
        }
