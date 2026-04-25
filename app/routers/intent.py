from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services.nl2sql_intent import DEFAULT_TABLE_NAME, get_schema_options, parse_intent


router = APIRouter(prefix="/api/intent", tags=["intent"])


class IntentParseRequest(BaseModel):
    query: str
    table_name: Optional[str] = DEFAULT_TABLE_NAME


class IntentToken(BaseModel):
    type: str
    value: str
    label: str


class IntentParseResponse(BaseModel):
    tokens: List[IntentToken]
    confidence: float


@router.post("/parse", response_model=IntentParseResponse)
async def parse_intent_route(req: IntentParseRequest) -> IntentParseResponse:
    try:
        tokens, confidence = await parse_intent(req.query, req.table_name)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Intent parsing unavailable: {exc}") from exc
    return IntentParseResponse(tokens=[IntentToken(**token) for token in tokens], confidence=confidence)


@router.get("/schema-options/{table_name}")
async def get_schema_options_route(table_name: str) -> Dict[str, Any]:
    try:
        return await get_schema_options(table_name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Schema metadata unavailable: {exc}") from exc
