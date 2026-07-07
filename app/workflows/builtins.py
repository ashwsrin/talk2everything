from __future__ import annotations

import json

NL2SQL_OPTIONAL_VISUALIZATION = {
    "kind": "nl2sql_optional_visualization",
    "version": 2,
    "tools": {
        "connect": "",
        "generate_sql": "",
        "execute_sql": "",
        "visualize": "",
    },
    "steps": [
        {
            "id": "determine_subject_area",
            "label": "Determine Subject Area",
            "tool": "",
            "instruction": "Determine the best subject area for the user's analytics question.",
        },
        {
            "id": "generate_sql",
            "label": "Generate SQL",
            "tool": "",
            "instruction": "Generate the SQL needed to answer the user's analytics question.",
        },
        {
            "id": "execute_sql",
            "label": "Execute SQL",
            "tool": "",
            "instruction": "Execute the generated SQL from the previous step.",
        },
        {
            "id": "generate_visualization",
            "label": "Generate Visualization",
            "tool": "",
            "instruction": "Generate a visualization specification from the executed SQL result.",
            "run_if_chartable": True,
        },
    ],
    "visualization": {
        "enabled": True,
        "auto_when_chartable": True,
        "respect_user_no_chart": True,
        "require_explicit_chart_request": False,
    },
    "final_answer": {
        "include_sql": True,
        "include_table": True,
        "include_visualization_note": True,
    },
    "limits": {
        "max_tool_calls": 8,
        "timeout_seconds": 120,
    },
}

BUILTIN_WORKFLOWS = [
    {
        "slug": "nl2sql_optional_visualization",
        "name": "NL2SQL with Optional Visualization",
        "description": "Deterministic analytics workflow that runs NL2SQL, executes the query, and generates a chart only when the result is chartable.",
        "definition_json": json.dumps(NL2SQL_OPTIONAL_VISUALIZATION),
    }
]
