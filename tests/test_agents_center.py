import unittest
from types import SimpleNamespace

from pydantic import ValidationError

from app.agent import _agent_center_tool_result_succeeded, _apply_agent_center_bindings, _agent_center_bindings_var, _set_bound_parameter
from app.routers.agents_center import AgentDraftInput, _agent_execution_metadata, _safe_a2a_config, _strict_system_prompt
from app.services.agent_visualization import finalize_agent_visualization, is_vega_lite_spec


class AgentBindingTests(unittest.TestCase):
    def test_sets_nested_and_array_paths(self):
        payload = {}
        _set_bound_parameter(payload, "$.filters.organizationId", 42)
        _set_bound_parameter(payload, "$.filters.values[0].name", "North")
        self.assertEqual(payload["filters"]["organizationId"], 42)
        self.assertEqual(payload["filters"]["values"][0]["name"], "North")

    def test_trusted_binding_overrides_model_value(self):
        token = _agent_center_bindings_var.set({"Server_tool": {"$.businessUnit": "US"}})
        try:
            result = _apply_agent_center_bindings("Server_tool", {"businessUnit": "ATTACKER", "query": "leave"})
        finally:
            _agent_center_bindings_var.reset(token)
        self.assertEqual(result, {"businessUnit": "US", "query": "leave"})

    def test_error_payload_is_not_capability_evidence(self):
        self.assertFalse(_agent_center_tool_result_succeeded('{"error":"not authorized"}'))
        self.assertFalse(_agent_center_tool_result_succeeded("Error: unavailable"))
        self.assertTrue(_agent_center_tool_result_succeeded('{"rows":[{"value":1}]}'))


class AgentConfigurationTests(unittest.TestCase):
    def test_slug_rejects_spaces(self):
        with self.assertRaises(ValidationError):
            AgentDraftInput(
                slug="HR Agent",
                name="HR Agent",
                scope_instructions="HR leave information",
            )

    def test_a2a_secrets_are_masked(self):
        safe = _safe_a2a_config({"a2a_auth_token": "token", "a2a_password": "password", "a2a_catalog_url": "https://example.test"})
        self.assertEqual(safe["a2a_auth_token"], "********")
        self.assertEqual(safe["a2a_password"], "********")
        self.assertEqual(safe["a2a_catalog_url"], "https://example.test")

    def test_strict_prompt_requires_tool_evidence(self):
        prompt = _strict_system_prompt(
            SimpleNamespace(name="Leave Agent"),
            SimpleNamespace(
                scope_instructions="Only answer leave balance questions.",
                system_prompt="Use the HR tool.",
                refusal_message="Not in scope.",
            ),
        )
        self.assertIn("successfully invoke at least one assigned tool", prompt)
        self.assertIn("Do not answer from general knowledge", prompt)

    def test_execution_metadata_includes_prompts_and_tool_calls(self):
        metadata = _agent_execution_metadata(
            agent=SimpleNamespace(id=21),
            revision=SimpleNamespace(id=21, model_id="openai.gpt-4.1"),
            thread_id="agent_center_556_2149",
            scope_decision={"decision": "allow"},
            prompt_messages=[{"role": "system", "content": "Finance only"}],
            capture={
                "agent_center_tool_calls": [{"name": "NL2SQL_search_schema_objects", "args": {"subject_area_name": "Finance"}, "output": "[]"}],
                "full_prompt": {"model": "openai.gpt-4.1"},
            },
            successful_tools=["NL2SQL_search_schema_objects"],
        )
        self.assertEqual(metadata["prompt_messages"][0]["role"], "system")
        self.assertEqual(metadata["tool_calls"][0]["sequence"], 1)
        self.assertEqual(metadata["tool_calls"][0]["args"]["subject_area_name"], "Finance")
        self.assertIn("full_prompt", metadata)


class AgentVisualizationTests(unittest.TestCase):
    def test_builds_deterministic_entity_bar_chart(self):
        artifacts = {
            "result_rows": [
                {"ENTITY_NAME": "Global Manufacturing", "NET_PROFIT_FY25": 492455871.36},
                {"ENTITY_NAME": "Dynamic Mechanical", "NET_PROFIT_FY25": -30892.26},
            ],
            "entity_field": "ENTITY_NAME",
            "value_field": "NET_PROFIT_FY25",
        }
        text, generated = finalize_agent_visualization(
            "### The Result\nData",
            artifacts,
            user_question="net profit by entity",
            enabled=True,
            title="Net Profit by Entity",
        )
        self.assertTrue(generated)
        self.assertTrue(is_vega_lite_spec(artifacts.get("vega_spec")))
        self.assertIn("The Visualization", text)
        self.assertEqual(artifacts["vega_spec"]["encoding"]["y"]["field"], "ENTITY_NAME")

    def test_respects_explicit_no_chart(self):
        artifacts = {"result_rows": [{"ENTITY_NAME": "A", "VALUE": 1}]}
        text, generated = finalize_agent_visualization(
            "Answer",
            artifacts,
            user_question="show the values without a chart",
            enabled=True,
        )
        self.assertFalse(generated)
        self.assertNotIn("vega_spec", artifacts)
        self.assertEqual(text, "Answer")


if __name__ == "__main__":
    unittest.main()
