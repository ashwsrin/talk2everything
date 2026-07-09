from app.answer_trace import build_answer_trace
from app.nl2sql_canvas import build_nl2sql_state_snapshot, merge_nl2sql_artifacts
from app.sql_business_reasoning import (
    build_query_semantics,
    build_sql_business_reasoning,
    describe_query_semantics,
    describe_sql_business_reasoning,
)


SQL = """
SELECT
    ENTITY_NAME,
    TO_CHAR(ACCOUNTING_DATE, 'YYYY-MM') AS MONTH,
    SUM(REVENUE_AMOUNT - EXPENSE_AMOUNT) AS NET_PROFIT
FROM AI_FINANCIAL_RESULTS
WHERE ACCOUNTING_DATE >= DATE '2025-01-01'
  AND ACCOUNTING_DATE < DATE '2026-01-01'
GROUP BY ENTITY_NAME, TO_CHAR(ACCOUNTING_DATE, 'YYYY-MM')
ORDER BY MONTH, ENTITY_NAME
"""

ROWS = [
    {"ENTITY_NAME": "Entity A", "MONTH": "2025-01", "NET_PROFIT": 120.0},
    {"ENTITY_NAME": "Entity B", "MONTH": "2025-01", "NET_PROFIT": 95.0},
]


def test_builds_business_reasoning_without_exposing_sql_identifiers():
    reasoning = build_sql_business_reasoning(
        sql=SQL,
        rows=ROWS,
        value_field="NET_PROFIT",
        entity_field="ENTITY_NAME",
        secondary_dimension_field="MONTH",
        metadata_columns=[{"name": "NET_PROFIT"}, {"name": "ENTITY_NAME"}, {"name": "ACCOUNTING_DATE"}],
        working_tables=[{"table_name": "AI_FINANCIAL_RESULTS", "metadata_loaded": True, "sql_used": True}],
    )

    assert reasoning == {
        "measure": "net profit",
        "aggregation": "sum",
        "dimensions": ["entity", "month"],
        "timeframe": "2025",
        "metadata_validated": True,
        "source_count": 1,
        "join_count": 0,
        "result_row_count": 2,
    }
    description = describe_sql_business_reasoning(reasoning)
    assert description == (
        "Summed net profit by entity and month for 2025. "
        "Used metadata-validated fields when constructing the query. "
        "The query returned 2 result rows."
    )
    assert "AI_FINANCIAL_RESULTS" not in description
    assert "ENTITY_NAME" not in description


def test_answer_trace_uses_metadata_backed_sql_reasoning_for_saved_artifacts():
    artifacts = {
        "sql": SQL,
        "result_rows": ROWS,
        "row_count": 2,
        "value_field": "NET_PROFIT",
        "entity_field": "ENTITY_NAME",
        "dimension_fields": ["ENTITY_NAME", "MONTH"],
        "metadata_columns": [{"name": "NET_PROFIT"}, {"name": "ENTITY_NAME"}, {"name": "ACCOUNTING_DATE"}],
        "working_tables": [{"table_name": "AI_FINANCIAL_RESULTS", "metadata_loaded": True, "sql_used": True}],
        "lineage": [
            {"kind": "schema_search", "tool_name": "NL2SQL_search_schema_objects"},
            {"kind": "metadata", "tool_name": "NL2SQL_get_table_metadata"},
            {"kind": "sql_execution", "tool_name": "NL2SQL_execute_read_only_sql"},
        ],
    }

    trace = build_answer_trace(nl2sql_artifacts=artifacts, mode="mcp")

    assert trace is not None
    assert trace["summary"] == "Calculated net profit by entity and month for 2025 and returned 2 result rows."
    assert trace["steps"][1]["detail"] == "Verified the metadata labels and definitions for net profit, entity, and month before constructing the query."
    assert trace["steps"][2]["detail"].startswith("Summed net profit by entity and month for 2025.")
    serialized = str(trace)
    assert "AI_FINANCIAL_RESULTS" not in serialized
    assert "ENTITY_NAME" not in serialized
    assert "REVENUE_AMOUNT" not in serialized


def test_multiple_sources_are_explained_without_naming_tables():
    reasoning = build_sql_business_reasoning(
        sql="SELECT E.ENTITY_NAME, SUM(F.NET_PROFIT) AS NET_PROFIT FROM FACT_FINANCE F JOIN DIM_ENTITY E ON E.ID = F.ENTITY_ID GROUP BY E.ENTITY_NAME",
        rows=[{"ENTITY_NAME": "Entity A", "NET_PROFIT": 10}],
        value_field="NET_PROFIT",
        entity_field="ENTITY_NAME",
        working_tables=[
            {"table_name": "FACT_FINANCE", "sql_used": True},
            {"table_name": "DIM_ENTITY", "sql_used": True},
        ],
    )

    description = describe_sql_business_reasoning(reasoning)
    assert description is not None
    assert "Combined 2 relevant business data sources." in description
    assert "FACT_FINANCE" not in description
    assert "DIM_ENTITY" not in description


def test_nl2sql_artifacts_persist_metadata_backed_reasoning():
    existing = {
        "metadata_columns": [
            {"name": "ENTITY_NAME"},
            {"name": "ACCOUNTING_DATE"},
            {"name": "NET_PROFIT"},
        ],
        "working_tables": [
            {
                "table_name": "AI_FINANCIAL_RESULTS",
                "metadata_loaded": True,
                "sample_checked": False,
                "sql_used": False,
            }
        ],
    }
    snapshot = build_nl2sql_state_snapshot(
        "NL2SQL_execute_read_only_sql",
        {"sql_query": SQL},
        {"rows": ROWS, "row_limit": 100, "truncated": False},
    )

    merged = merge_nl2sql_artifacts(
        existing,
        tool_name="NL2SQL_execute_read_only_sql",
        args={"sql_query": SQL},
        snapshot=snapshot,
    )

    assert merged["sql_reasoning"]["measure"] == "net profit"
    assert merged["sql_reasoning"]["dimensions"] == ["entity", "month"]
    assert merged["sql_reasoning"]["timeframe"] == "2025"
    assert merged["sql_reasoning"]["metadata_validated"] is True
    assert merged["query_semantics"]["version"] == 1
    assert merged["query_semantics"]["validation"]["metadata_used"] is True


def test_query_semantics_prefers_business_labels_comments_and_formula():
    semantics = build_query_semantics(
        sql=SQL,
        rows=ROWS,
        value_field="NET_PROFIT",
        entity_field="ENTITY_NAME",
        dimension_fields=["ENTITY_NAME", "ENTITY_CODE", "MONTH"],
        metadata_columns=[
            {"name": "NET_PROFIT", "business_label": "Net earnings", "comment": "Revenue less operating expenses."},
            {"name": "REVENUE_AMOUNT", "business_label": "Recognized revenue"},
            {"name": "EXPENSE_AMOUNT", "business_label": "Operating expenses"},
            {"name": "ENTITY_NAME", "business_label": "Legal entity", "comment": "Registered reporting entity."},
            {"name": "ENTITY_CODE", "business_label": "Entity code", "comment": "Stable identifier."},
            {"name": "MONTH", "business_label": "Reporting month"},
        ],
    )

    assert semantics is not None
    assert semantics["measure"] == {
        "label": "Net earnings",
        "definition": "Revenue less operating expenses.",
        "aggregation": "sum",
        "formula": "Sum of Recognized revenue minus Operating expenses",
    }
    assert semantics["grain"] == "one result per Legal entity and Reporting month"
    assert [item for item in semantics["dimensions"] if item["role"] == "grouping"] == [
        {"label": "Legal entity", "definition": "Registered reporting entity.", "role": "grouping"},
        {"label": "Reporting month", "role": "grouping"},
    ]
    assert any(item["label"] == "Entity code" and item["role"] != "grouping" for item in semantics["dimensions"])
    assert semantics["filters"] == [{"label": "reporting period", "operator": "within", "value": "2025"}]
    assert "Business formula: Sum of Recognized revenue minus Operating expenses." in describe_query_semantics(semantics)


def test_query_semantics_describes_ratio_safeguard_without_raw_sql():
    semantics = build_query_semantics(
        sql="SELECT ENTITY_NAME, QUICK_ASSETS / NULLIF(CURRENT_LIABILITIES, 0) AS QUICK_RATIO FROM FINANCE_DATA",
        rows=[{"ENTITY_NAME": "A", "QUICK_RATIO": 1.2}],
        value_field="QUICK_RATIO",
        entity_field="ENTITY_NAME",
        metadata_columns=[
            {"name": "QUICK_RATIO", "business_label": "Quick ratio", "comment": "Ability to cover current liabilities with quick assets."},
            {"name": "QUICK_ASSETS", "business_label": "Quick assets"},
            {"name": "CURRENT_LIABILITIES", "business_label": "Current liabilities"},
            {"name": "ENTITY_NAME", "business_label": "Legal entity"},
        ],
    )

    assert semantics is not None
    assert semantics["measure"]["formula"] == "Quick assets divided by Current liabilities"
    assert semantics["safeguards"] == ["Protected ratio calculations from division by zero."]
    assert "FINANCE_DATA" not in str(semantics)


def test_metadata_markdown_preserves_comments_and_glossary_annotations():
    metadata = """
**Column Metadata:**
```
Column Name | Data Type | Nullable | Description | Annotations
------------|-----------|----------|-------------|------------
NET_PROFIT | NUMBER | Yes | Revenue less operating expenses | BUSINESS_LABEL=Net earnings
ENTITY_NAME | VARCHAR2(100) | No | Registered reporting entity | -
```
"""
    snapshot = build_nl2sql_state_snapshot(
        "NL2SQL_get_table_metadata",
        {"table_names": "FINANCE_DATA"},
        metadata,
    )

    assert snapshot is not None
    assert snapshot["metadata_columns"] == [
        {
            "name": "NET_PROFIT",
            "type": "NUMBER",
            "nullable": "Yes",
            "comment": "Revenue less operating expenses",
            "annotations": "BUSINESS_LABEL=Net earnings",
            "business_label": "Net earnings",
        },
        {
            "name": "ENTITY_NAME",
            "type": "VARCHAR2(100)",
            "nullable": "No",
            "comment": "Registered reporting entity",
        },
    ]


def test_structured_metadata_accepts_business_glossary_annotation_maps():
    snapshot = build_nl2sql_state_snapshot(
        "NL2SQL_get_table_metadata",
        {"table_names": "FINANCE_DATA"},
        {
            "columns": [{
                "column_name": "QUICK_RATIO",
                "data_type": "NUMBER",
                "description": "Ability to cover current liabilities with quick assets.",
                "annotations": {"BUSINESS_LABEL": "Liquidity coverage"},
            }]
        },
    )

    assert snapshot is not None
    assert snapshot["metadata_columns"] == [{
        "name": "QUICK_RATIO",
        "type": "NUMBER",
        "comment": "Ability to cover current liabilities with quick assets.",
        "annotations": {"BUSINESS_LABEL": "Liquidity coverage"},
        "business_label": "Liquidity coverage",
    }]
