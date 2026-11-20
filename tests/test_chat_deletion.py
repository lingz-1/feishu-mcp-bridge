"""Safety checks for chat-confirmed deletion without calling Feishu."""
import unittest
from unittest.mock import Mock, patch

from bridge.chat_deletion import ChatDeletionGate
from bridge.feishu import FeishuError


class ChatDeletionTests(unittest.TestCase):
    def setUp(self):
        self.service = Mock()
        self.service.require_doc.return_value = "doc123"
        self.service._get.return_value = {"node": {
            "space_id": "space123", "obj_type": "docx",
            "obj_token": "doc123", "node_type": "origin",
        }}
        self.service.delete_root_blocks.return_value = {"deleted_count": 1}
        self.gate = ChatDeletionGate(self.service)
        self.args = {
            "document_id": "doc123",
            "block_ids": ["block123"],
            "expected_revision": 5,
        }
        self.binding = {
            "space_id": "space123", "node_token": "node123",
            "document_id": "doc123",
        }
        self.enabled = patch.dict("os.environ", {"FEISHU_MCP_WRITE_ENABLED": "true"})
        self.enabled.start()
        self.addCleanup(self.enabled.stop)

    def preview(self):
        return self.gate.prepare(
            "delete_blocks", self.args, wiki_binding=self.binding,
            owner="client-one:local-owner",
        )["plan_id"]

    def test_unconfirmed_and_foreign_client_are_denied(self):
        plan = self.preview()
        with self.assertRaises(FeishuError):
            self.gate.execute(plan, confirmed=False, owner="client-one:local-owner")
        with self.assertRaises(FeishuError):
            self.gate.execute(plan, confirmed=True, owner="client-two:local-owner")
        self.service.delete_root_blocks.assert_not_called()
        result = self.gate.execute(
            plan, confirmed=True, owner="client-one:local-owner"
        )
        self.assertTrue(result["executed"])
        self.service.delete_root_blocks.assert_called_once_with(**self.args)

    def test_replay_denied(self):
        plan = self.preview()
        self.gate.execute(plan, confirmed=True, owner="client-one:local-owner")
        with self.assertRaises(FeishuError):
            self.gate.execute(plan, confirmed=True, owner="client-one:local-owner")
        self.service.delete_root_blocks.assert_called_once()

    def test_expiry_and_revision_change_denied(self):
        plan = self.preview()
        self.gate._pending[plan]["expires_at"] = 0
        with self.assertRaises(FeishuError):
            self.gate.execute(plan, confirmed=True, owner="client-one:local-owner")
        plan = self.preview()
        self.service._guard_revision.side_effect = FeishuError("revision changed")
        with self.assertRaises(FeishuError):
            self.gate.execute(plan, confirmed=True, owner="client-one:local-owner")
        self.service.delete_root_blocks.assert_not_called()

    def test_write_disabled(self):
        plan = self.preview()
        with patch.dict("os.environ", {"FEISHU_MCP_WRITE_ENABLED": "false"}):
            with self.assertRaises(FeishuError):
                self.gate.execute(plan, confirmed=True, owner="client-one:local-owner")
        self.service.delete_root_blocks.assert_not_called()


if __name__ == "__main__":
    unittest.main()
