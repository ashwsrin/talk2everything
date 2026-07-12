import unittest

from app.agent import _resolve_supervisor_tool_target


class SupervisorRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tool_to_node = {
            "delegate_to_OIC_Email_Worker": "OIC_Email_Worker",
            "delegate_to_Create_Job_Requisition_RP": "Create_Job_Requisition_RP",
        }

    def test_requisition_email_fields_do_not_override_explicit_a2a_worker(self):
        tool_call = {
            "name": "delegate_to_Create_Job_Requisition_RP",
            "args": {
                "task": (
                    "Create a job requisition. Recruiter Email Id: recruiter@example.com; "
                    "Hiring Manager Email Id: manager@example.com."
                )
            },
        }

        self.assertEqual(
            _resolve_supervisor_tool_target(tool_call, self.tool_to_node),
            "Create_Job_Requisition_RP",
        )

    def test_explicit_email_delegation_still_routes_to_email_worker(self):
        tool_call = {
            "name": "delegate_to_OIC_Email_Worker",
            "args": {"task": "Send an email to manager@example.com."},
        }

        self.assertEqual(
            _resolve_supervisor_tool_target(tool_call, self.tool_to_node),
            "OIC_Email_Worker",
        )

    def test_unknown_delegation_returns_to_supervisor(self):
        self.assertEqual(
            _resolve_supervisor_tool_target(
                {"name": "delegate_to_Missing_Worker", "args": {}},
                self.tool_to_node,
            ),
            "supervisor",
        )


if __name__ == "__main__":
    unittest.main()
