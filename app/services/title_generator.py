from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Optional

from langchain_core.prompts import ChatPromptTemplate
from langchain_oci import ChatOCIGenAI
from oci_openai import OciOpenAI, OciUserPrincipalAuth
from sqlalchemy import select

from app.config import settings
from app.database import AsyncSessionLocal, Conversation
from app.agent import OPENAI_MODEL_ID, oci_response_to_aimessage

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = (
    "You are a helpful assistant. Generate a concise, professional title (3-5 words max) "
    "for a data analysis conversation based on the user's initial query. Do not use quotes. "
    "Do not be chatty. Output ONLY the title."
)

_VIZ_TITLE_SYSTEM_PROMPT = (
    "You generate concise chart titles for analytics dashboards. "
    "Return a professional title in 3-8 words, no quotes, no punctuation at the end. "
    "Avoid copying the full user question verbatim."
)


def _clean_title(raw: str) -> str:
    s = (raw or "").strip()
    # Remove surrounding quotes/backticks if the model includes them.
    s = re.sub(r"^[\"'`]+|[\"'`]+$", "", s).strip()
    # Collapse whitespace
    s = re.sub(r"\s+", " ", s).strip()
    # Safety cap
    if len(s) > 100:
        s = s[:100].rstrip()
    return s


def _build_title_llm() -> Optional[ChatOCIGenAI]:
    """
    Build a non-streaming ChatOCIGenAI client for background title generation.

    Auth uses standard OCI config/profile. Model ID is read from env:
    - OCI_GENAI_MODEL_ID (preferred)
    """
    # Ensure auth env vars are present (same pattern as app/agent.py).
    os.environ["OCI_CONFIG_FILE"] = settings.oci_config_file
    os.environ["OCI_CONFIG_PROFILE"] = settings.oci_profile

    model_id = (os.environ.get("OCI_GENAI_MODEL_ID") or "").strip()
    if not model_id:
        return None

    return ChatOCIGenAI(
        model_id=model_id,
        compartment_id=settings.compartment_id,
        model_kwargs={"temperature": 0.3},
        is_stream=False,
    )


def _generate_title_sync(user_message: str) -> str:
    llm = _build_title_llm()
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", _SYSTEM_PROMPT),
            ("human", "{user_message}"),
        ]
    )
    if llm is not None:
        chain = prompt | llm
        res = chain.invoke({"user_message": user_message})
        content = getattr(res, "content", None)
        return _clean_title(content if isinstance(content, str) else str(content or ""))

    # Fallback: use OCI OpenAI Responses API (same auth/config as app/agent.py)
    try:
        client = OciOpenAI(
            region=settings.region,
            auth=OciUserPrincipalAuth(
                config_file=settings.oci_config_file, profile_name=settings.oci_profile
            ),
            compartment_id=settings.compartment_id,
        )
        input_list = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ]
        resp = client.responses.create(
            model=OPENAI_MODEL_ID,
            input=input_list,
            store=False,
            stream=False,
            max_output_tokens=32,
            temperature=0.3,
        )
        ai = oci_response_to_aimessage(resp)
        return _clean_title(ai.content or "")
    except Exception:
        return ""


def _fallback_viz_title(viz_type: str | None, x_field: str | None, y_field: str | None) -> str:
    metric = (y_field or "Metric").replace("_", " ").strip().title()
    dimension = (x_field or "Category").replace("_", " ").strip().title()
    if (viz_type or "").lower() == "line":
        return f"{metric} Trend by {dimension}"
    if (viz_type or "").lower() == "point":
        return f"{metric} Distribution by {dimension}"
    if (viz_type or "").lower() == "pie":
        return f"{metric} Share by {dimension}"
    return f"{metric} by {dimension}"


def _generate_viz_title_sync(
    user_question: str | None,
    sql_query: str | None,
    viz_type: str | None,
    x_field: str | None,
    y_field: str | None,
) -> str:
    context = (
        f"User question: {(user_question or '').strip()}\n"
        f"Visualization type: {(viz_type or '').strip()}\n"
        f"X field: {(x_field or '').strip()}\n"
        f"Y field: {(y_field or '').strip()}\n"
        f"SQL: {(sql_query or '').strip()[:900]}"
    ).strip()
    if not context:
        return _fallback_viz_title(viz_type, x_field, y_field)

    llm = _build_title_llm()
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", _VIZ_TITLE_SYSTEM_PROMPT),
            ("human", "{context}"),
        ]
    )

    if llm is not None:
        try:
            chain = prompt | llm
            res = chain.invoke({"context": context})
            content = getattr(res, "content", None)
            title = _clean_title(content if isinstance(content, str) else str(content or ""))
            return title or _fallback_viz_title(viz_type, x_field, y_field)
        except Exception:
            pass

    try:
        client = OciOpenAI(
            region=settings.region,
            auth=OciUserPrincipalAuth(
                config_file=settings.oci_config_file, profile_name=settings.oci_profile
            ),
            compartment_id=settings.compartment_id,
        )
        input_list = [
            {"role": "system", "content": _VIZ_TITLE_SYSTEM_PROMPT},
            {"role": "user", "content": context},
        ]
        resp = client.responses.create(
            model=OPENAI_MODEL_ID,
            input=input_list,
            store=False,
            stream=False,
            max_output_tokens=32,
            temperature=0.2,
        )
        ai = oci_response_to_aimessage(resp)
        title = _clean_title(ai.content or "")
        return title or _fallback_viz_title(viz_type, x_field, y_field)
    except Exception:
        return _fallback_viz_title(viz_type, x_field, y_field)


async def generate_and_save_conversation_title(conversation_id: int, user_message: str) -> None:
    """
    Background task: generate a short title from the first user message and update DB.

    Creates its own DB session (do not pass request session).
    Runs LLM invocation in a thread to avoid blocking the event loop.
    """
    msg = (user_message or "").strip()
    if not msg:
        return
    try:
        title = await asyncio.to_thread(_generate_title_sync, msg)
        title = _clean_title(title)
        if not title:
            return

        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Conversation).where(Conversation.id == conversation_id))
            conversation = result.scalar_one_or_none()
            if conversation is None:
                logger.warning("Conversation not found for title update: id=%s", conversation_id)
                return
            conversation.title = title
            await db.commit()
        logger.info("Title updated to: %s", title)
    except Exception:
        logger.exception("Title generation failed for conversation_id=%s", conversation_id)


async def generate_visualization_title(
    user_question: str | None,
    sql_query: str | None,
    viz_type: str | None,
    x_field: str | None,
    y_field: str | None,
) -> str:
    try:
        title = await asyncio.to_thread(
            _generate_viz_title_sync,
            user_question,
            sql_query,
            viz_type,
            x_field,
            y_field,
        )
        title = _clean_title(title)
        if title:
            return title
    except Exception:
        logger.exception("Visualization title generation failed")
    return _fallback_viz_title(viz_type, x_field, y_field)
