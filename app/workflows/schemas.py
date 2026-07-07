from __future__ import annotations

import re
from typing import Any, Dict, Literal

from pydantic import BaseModel, Field, model_validator


class WorkflowTools(BaseModel):
    connect: str = ""
    generate_sql: str = ""
    execute_sql: str = ""
    visualize: str = ""


class WorkflowForeachConfig(BaseModel):
    source_step_id: str = ""
    source_path: str = "table_name"
    target_arg: str = ""
    max_items: int = Field(default=10, ge=1, le=50)
    static_args: Dict[str, Any] = Field(default_factory=dict)


class WorkflowExecutionConfig(BaseModel):
    mode: Literal["single", "foreach"] = "single"
    foreach: WorkflowForeachConfig = Field(default_factory=WorkflowForeachConfig)


class WorkflowRetryConfig(BaseModel):
    enabled: bool = True
    max_attempts: int = Field(default=2, ge=1, le=5)
    strategy: Literal["llm_repair"] = "llm_repair"
    retry_on: list[Literal["exception", "tool_error_response"]] = Field(
        default_factory=lambda: ["exception", "tool_error_response"]
    )


class WorkflowStep(BaseModel):
    id: str = ""
    label: str = ""
    tool: str = ""
    instruction: str = ""
    run_if_chartable: bool = False
    execution: WorkflowExecutionConfig = Field(default_factory=WorkflowExecutionConfig)
    retry: WorkflowRetryConfig = Field(default_factory=WorkflowRetryConfig)

    @model_validator(mode="after")
    def fill_defaults(self) -> "WorkflowStep":
        clean_tool = (self.tool or "").strip()
        clean_label = (self.label or "").strip()
        if not clean_label:
            clean_label = clean_tool or "Workflow Step"
        clean_id = (self.id or "").strip()
        if not clean_id:
            base = re.sub(r"[^a-zA-Z0-9_]+", "_", clean_label.lower()).strip("_")
            clean_id = base or "step"
        self.tool = clean_tool
        self.label = clean_label
        self.id = clean_id
        return self


class WorkflowVisualizationConfig(BaseModel):
    enabled: bool = True
    auto_when_chartable: bool = True
    respect_user_no_chart: bool = True
    require_explicit_chart_request: bool = False


class WorkflowFinalAnswerConfig(BaseModel):
    include_sql: bool = True
    include_table: bool = True
    include_visualization_note: bool = True


class WorkflowLimits(BaseModel):
    max_tool_calls: int = Field(default=8, ge=1, le=25)
    timeout_seconds: int = Field(default=120, ge=10, le=600)


class WorkflowDefinitionConfig(BaseModel):
    kind: Literal["nl2sql_optional_visualization"]
    version: int = 2
    tools: WorkflowTools = Field(default_factory=WorkflowTools)
    steps: list[WorkflowStep] = Field(default_factory=list)
    visualization: WorkflowVisualizationConfig = Field(default_factory=WorkflowVisualizationConfig)
    final_answer: WorkflowFinalAnswerConfig = Field(default_factory=WorkflowFinalAnswerConfig)
    limits: WorkflowLimits = Field(default_factory=WorkflowLimits)

    @model_validator(mode="before")
    @classmethod
    def convert_legacy_tool_slots(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        if isinstance(data.get("steps"), list):
            return data

        tools = data.get("tools") if isinstance(data.get("tools"), dict) else {}
        legacy_steps: list[dict[str, Any]] = []
        if (tools.get("connect") or "").strip():
            legacy_steps.append({
                "id": "connect",
                "label": "Connect",
                "tool": tools.get("connect") or "",
                "instruction": "Connect to the data source required for the user's analytics question.",
            })
        if (tools.get("generate_sql") or "").strip():
            legacy_steps.append({
                "id": "generate_sql",
                "label": "Generate SQL",
                "tool": tools.get("generate_sql") or "",
                "instruction": "Generate the SQL needed to answer the user's analytics question.",
            })
        if (tools.get("execute_sql") or "").strip():
            legacy_steps.append({
                "id": "execute_sql",
                "label": "Execute SQL",
                "tool": tools.get("execute_sql") or "",
                "instruction": "Execute the generated SQL from the previous step.",
            })
        if (tools.get("visualize") or "").strip():
            legacy_steps.append({
                "id": "generate_visualization",
                "label": "Generate Visualization",
                "tool": tools.get("visualize") or "",
                "instruction": "Generate a visualization specification from the executed SQL result.",
                "run_if_chartable": True,
            })
        data = dict(data)
        data["steps"] = legacy_steps
        return data

    def safe_update(self, data: Dict[str, Any]) -> "WorkflowDefinitionConfig":
        merged = self.model_dump()
        for key in ("tools", "visualization", "final_answer", "limits"):
            if isinstance(data.get(key), dict):
                merged[key].update(data[key])
        if isinstance(data.get("steps"), list):
            merged["steps"] = data["steps"]
        return WorkflowDefinitionConfig.model_validate(merged)
