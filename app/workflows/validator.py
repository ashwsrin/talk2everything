from __future__ import annotations

from typing import Any, Dict, List

from app.workflows.schemas import WorkflowDefinitionConfig


def validate_workflow_config(
    config: WorkflowDefinitionConfig,
    available_tool_names: set[str],
) -> Dict[str, Any]:
    errors: List[str] = []
    warnings: List[str] = []
    configured_steps = [step for step in config.steps if (step.tool or "").strip()]
    if not configured_steps:
        errors.append("Workflow must include at least one step with a selected tool.")

    seen_ids: set[str] = set()
    for index, step in enumerate(config.steps, start=1):
        step_id = (step.id or "").strip()
        if not step_id:
            errors.append(f"Step {index} is missing an id.")
        elif step_id in seen_ids:
            errors.append(f"Step id '{step_id}' is duplicated.")
        tool_name = (step.tool or "").strip()
        if not tool_name:
            warnings.append(f"Step '{step.label or step.id or index}' has no selected tool and will be skipped.")
        elif tool_name not in available_tool_names:
            errors.append(f"Step '{step.label or step.id}' references unavailable tool '{tool_name}'.")
        if getattr(step.execution, "mode", "single") == "foreach":
            foreach = step.execution.foreach
            source_step_id = (foreach.source_step_id or "").strip()
            target_arg = (foreach.target_arg or "").strip()
            if not source_step_id:
                errors.append(f"Step '{step.label or step.id}' is foreach but has no source step.")
            elif source_step_id not in seen_ids:
                errors.append(f"Step '{step.label or step.id}' references source step '{source_step_id}' before it has run.")
            if not target_arg:
                errors.append(f"Step '{step.label or step.id}' is foreach but has no target tool argument.")
            if foreach.max_items < 1:
                errors.append(f"Step '{step.label or step.id}' foreach max items must be at least 1.")
        retry = getattr(step, "retry", None)
        if retry is not None and retry.enabled and retry.max_attempts < 1:
            errors.append(f"Step '{step.label or step.id}' retry max attempts must be at least 1.")
        if step_id:
            seen_ids.add(step_id)

    if config.visualization.enabled:
        viz_steps = [step for step in configured_steps if step.run_if_chartable]
        if not viz_steps:
            warnings.append("Visualization is enabled, but no step is marked to run only when chartable.")

    if not config.final_answer.include_table and not config.final_answer.include_sql:
        warnings.append("Final answer is configured to omit both SQL and table output.")

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
    }
