import os
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch


# This module is intended to run in its own process. Configure persistence before
# importing the application so integration tests never touch the developer's ADB.
if "app.database" in sys.modules:
    raise unittest.SkipTest("Agents Center API integration tests must run in an isolated process")
_fd, _db_path = tempfile.mkstemp(prefix="t2e-agents-center-", suffix=".db")
os.close(_fd)
os.unlink(_db_path)
os.environ["ORACLE_DB_DSN"] = ""
os.environ["ORACLE_DB_USER"] = ""
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_db_path}"

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


class AgentsCenterApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_context = TestClient(app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client_context.__exit__(None, None, None)
        if os.path.exists(_db_path):
            os.unlink(_db_path)

    def test_publish_conversation_and_revision_read_only(self):
        draft = {
            "slug": "remote-helpdesk",
            "name": "Remote Helpdesk",
            "description": "Answers supported helpdesk requests.",
            "runtime_type": "a2a",
            "scope_instructions": "Only handle supported helpdesk ticket questions.",
            "allowed_examples": ["What is the status of ticket 42?"],
            "denied_examples": ["Write a poem"],
            "refusal_message": "This helpdesk agent cannot answer that request.",
            "tools": [],
            "a2a": {"a2a_discovery_url": "https://example.test/.well-known/agent.json"},
        }
        created = self.client.post("/api/admin/agents", json=draft)
        self.assertEqual(created.status_code, 201, created.text)
        agent_id = created.json()["id"]

        validation = self.client.post(f"/api/admin/agents/{agent_id}/validate")
        self.assertEqual(validation.status_code, 200, validation.text)
        self.assertTrue(validation.json()["valid"])

        published = self.client.post(f"/api/admin/agents/{agent_id}/publish")
        self.assertEqual(published.status_code, 200, published.text)
        self.assertEqual(published.json()["revision_number"], 1)

        catalog = self.client.get("/api/agents")
        self.assertEqual([item["slug"] for item in catalog.json()], ["remote-helpdesk"])

        conversation = self.client.post(f"/api/agents/{agent_id}/conversations")
        self.assertEqual(conversation.status_code, 201, conversation.text)
        self.assertEqual(conversation.json()["title"], "New Conversation")
        conversation_id = conversation.json()["id"]

        standard = self.client.post("/api/conversations", json={"title": "Standard chat", "user_name": "User"})
        self.assertEqual(standard.status_code, 200, standard.text)
        standard_id = standard.json()["id"]

        agent_filters = self.client.get("/api/conversation-agents")
        self.assertEqual(agent_filters.status_code, 200, agent_filters.text)
        self.assertEqual(agent_filters.json(), [{
            "id": agent_id,
            "name": "Remote Helpdesk",
            "status": "published",
            "conversation_count": 1,
        }])

        agent_history = self.client.get(f"/api/conversations?agent_id={agent_id}")
        self.assertEqual(agent_history.status_code, 200, agent_history.text)
        self.assertEqual([item["id"] for item in agent_history.json()], [conversation_id])
        self.assertEqual(agent_history.json()[0]["agent_name"], "Remote Helpdesk")

        standard_history = self.client.get("/api/conversations?conversation_kind=standard")
        self.assertEqual(standard_history.status_code, 200, standard_history.text)
        self.assertEqual([item["id"] for item in standard_history.json()], [standard_id])
        invalid_filter = self.client.get(f"/api/conversations?agent_id={agent_id}&conversation_kind=standard")
        self.assertEqual(invalid_filter.status_code, 400, invalid_filter.text)

        context = self.client.get(f"/api/conversations/{conversation_id}/agent-context")
        self.assertFalse(context.json()["read_only"])
        attachment_attempt = self.client.post("/api/agent-chat", json={
            "conversation_id": conversation_id,
            "messages": [{"role": "user", "content": "Ticket 42", "files": [{"data_url": "data:text/plain;base64,QQ=="}]}],
        })
        self.assertEqual(attachment_attempt.status_code, 400)

        first_question = "What is the status of ticket 42?"
        with (
            patch(
                "app.routers.agents_center.classify_agent_center_scope",
                return_value={"decision": "allow", "reason": "Supported helpdesk request"},
            ),
            patch(
                "app.routers.agents_center.run_agent_center_a2a",
                return_value=("Ticket 42 is open.", {"remote": True}),
            ),
            patch(
                "app.routers.agents_center.generate_and_save_conversation_title",
                new_callable=AsyncMock,
            ) as generate_title,
        ):
            first_response = self.client.post("/api/agent-chat", json={
                "conversation_id": conversation_id,
                "messages": [{"role": "user", "content": first_question}],
            })
            self.assertEqual(first_response.status_code, 200, first_response.text)
            self.assertEqual(first_response.text, "Ticket 42 is open.")
            generate_title.assert_awaited_once_with(conversation_id, first_question)

        saved = self.client.put(f"/api/admin/agents/{agent_id}/draft", json={**draft, "description": "Updated helpdesk agent."})
        self.assertEqual(saved.status_code, 200, saved.text)
        second = self.client.post(f"/api/admin/agents/{agent_id}/publish")
        self.assertEqual(second.json()["revision_number"], 2)
        self.assertEqual(second.json()["read_only_conversations"], 1)

        stale_context = self.client.get(f"/api/conversations/{conversation_id}/agent-context")
        self.assertTrue(stale_context.json()["read_only"])
        self.assertEqual(stale_context.json()["read_only_reason"], "outdated")
        stale_send = self.client.post("/api/agent-chat", json={
            "conversation_id": conversation_id,
            "messages": [{"role": "user", "content": "What is the status of ticket 42?"}],
        })
        self.assertEqual(stale_send.status_code, 409)


if __name__ == "__main__":
    unittest.main()
