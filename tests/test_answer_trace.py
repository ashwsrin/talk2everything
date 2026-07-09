from app.answer_trace import build_answer_trace


def test_nl2sql_trace_is_business_safe_and_includes_followups():
    artifacts = {
        "subject_area": {
            "subject_area_name": "Human Resources",
            "ambiguous": True,
            "warning": None,
        },
        "row_count": 13,
        "row_limit": 100,
        "result_truncated": True,
        "suggestions": [
            "Which locations have the most openings?",
            "Break this down by department?",
        ],
        "lineage": [
            {"kind": "subject_area", "tool_name": "nl2sql.determine_subject_area"},
            {"kind": "schema_search", "tool_name": "nl2sql.search_schema_objects"},
            {"kind": "sql_execution", "tool_name": "nl2sql.execute_read_only_sql"},
        ],
    }

    trace = build_answer_trace(nl2sql_artifacts=artifacts, mode="react")

    assert trace is not None
    assert trace["summary"] == "Used Human Resources data and returned 13 result rows."
    assert [step["title"] for step in trace["steps"]] == [
        "Understood the request",
        "Located the relevant business data",
        "Calculated the result",
    ]
    assert trace["assumptions"] == ["The request was interpreted as a Human Resources question."]
    assert trace["caveats"] == ["More records exist; the result was capped to the first 100 rows."]
    assert trace["suggestions"] == artifacts["suggestions"]
    assert "execute_read_only_sql" not in str(trace)
    assert "schema" not in str(trace).lower()


def test_supervisor_trace_aggregates_workers_without_tool_details():
    capture = {
        "worker_executions": [
            {
                "worker_name": "Recruiting Analyst",
                "tool_calls": [
                    {"name": "get_table_metadata"},
                    {"name": "execute_read_only_sql"},
                ],
            }
        ]
    }

    trace = build_answer_trace(capture=capture, mode="supervisor")

    assert trace is not None
    assert trace["answer_kind"] == "supervised"
    assert trace["summary"] == "Coordinated 1 specialist step to prepare the answer."
    assert trace["steps"][0]["title"] == "Used Recruiting Analyst"
    assert trace["steps"][0]["detail"] == "Completed 2 supporting actions."
    assert "get_table_metadata" not in str(trace)


def test_remote_agent_trace_uses_public_source_label():
    trace = build_answer_trace(mode="a2a", source_label="Supply Planning Agent")

    assert trace is not None
    assert trace["answer_kind"] == "delegated"
    assert trace["summary"] == "Used Supply Planning Agent to prepare the answer."
    assert trace["sources"] == [{"label": "Supply Planning Agent"}]


def test_trace_is_omitted_without_observable_supporting_work():
    assert build_answer_trace() is None


def test_react_non_nl2sql_trace_describes_evidence_without_tool_names():
    trace = build_answer_trace(
        capture={"raw_response": {"full_text": "Answer"}},
        tool_calls=[{"name": "web_search", "status": "completed"}],
        mode="react",
    )

    assert trace is not None
    assert trace["answer_kind"] == "tool_assisted"
    assert trace["summary"] == "Completed 1 supporting step using connected capabilities."
    assert trace["steps"] == [{
        "id": "step-1",
        "kind": "supporting_action",
        "title": "Checked connected sources",
        "detail": "Retrieved relevant information and used it as evidence for the answer.",
        "status": "completed",
        "visibility": "business",
    }]
    assert "web_search" not in str(trace)


def test_model_only_answer_has_simple_context_reasoning():
    trace = build_answer_trace(
        capture={"raw_response": {"full_text": "A response generated from the conversation."}},
        mode="react",
    )

    assert trace is not None
    assert trace["answer_kind"] == "model_only"
    assert trace["summary"] == "Answered from the conversation context and configured agent instructions; no external data tools were used."
    assert [step["title"] for step in trace["steps"]] == [
        "Reviewed the request and context",
        "Prepared the response",
    ]


def test_supervisor_query_trace_keeps_query_semantics():
    trace = build_answer_trace(
        capture={
            "worker_executions": [{"worker_name": "Financials Agent", "tool_calls": [{"name": "execute_read_only_sql"}]}],
            "nl2sql_artifacts": {
                "sql": "SELECT ENTITY_NAME, SUM(NET_PROFIT) AS NET_PROFIT FROM FINANCE GROUP BY ENTITY_NAME",
                "result_rows": [{"ENTITY_NAME": "A", "NET_PROFIT": 10}],
                "row_count": 1,
                "value_field": "NET_PROFIT",
                "entity_field": "ENTITY_NAME",
                "dimension_fields": ["ENTITY_NAME"],
                "metadata_columns": [
                    {"name": "NET_PROFIT", "business_label": "Net earnings", "comment": "Profit after expenses."},
                    {"name": "ENTITY_NAME", "business_label": "Legal entity"},
                ],
                "lineage": [{"kind": "sql_execution", "tool_name": "NL2SQL_execute_read_only_sql"}],
            },
        },
        mode="supervisor",
    )

    assert trace is not None
    assert trace["answer_kind"] == "query"
    assert trace["query_semantics"]["measure"]["label"] == "Net earnings"
    assert trace["summary"] == "Calculated Net earnings by Legal entity and returned 1 result row."
    assert "FINANCE" not in str(trace)
