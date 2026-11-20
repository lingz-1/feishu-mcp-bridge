"""Single-use, authenticated chat-confirmed Wiki paragraph deletion.

Chat confirmation is a client-mediated approval, NOT an independent
human-presence proof. OAuth, write scope, Wiki allowlist and revision guards
remain mandatory. Pending plans are ephemeral and die on server restart.
"""
from __future__ import annotations

import secrets
import time
from threading import Lock

from .feishu import FeishuError
from .write_gate import WritePlanGate

_TTL = 900


class ChatDeletionGate:
    def __init__(self, service):
        self.service = service
        self.validator = WritePlanGate(service)
        self._pending = {}
        self._lock = Lock()

    def prepare(self, action, args, *, wiki_binding=None, owner):
        if action != "delete_blocks":
            raise FeishuError("Chat deletion is limited to delete_blocks.")
        if not owner:
            raise FeishuError("Authenticated client identity is required.")
        self.validator._require_writes()
        self.validator._validate(action, args, check_revision=True)
        self.validator._validate_wiki_boundary(args, wiki_binding)
        plan_id = secrets.token_urlsafe(32)
        now = time.time()
        record = {
            "owner": owner,
            "args": args,
            "wiki_binding": wiki_binding,
            "expires_at": now + _TTL,
        }
        with self._lock:
            self._pending = {
                key: value for key, value in self._pending.items()
                if value["expires_at"] > now
            }
            self._pending[plan_id] = record
        return {
            "status": "awaiting_chat_confirmation",
            "plan_id": plan_id,
            "action": action,
            "preview": args,
            "expires_in_seconds": _TTL,
            "confirmation_instruction": (
                "Show the page and exact paragraph to the user. "
                "Only call wiki_execute_confirmed_deletion after the user "
                "explicitly confirms this specific deletion in ChatGPT. "
                "Never infer approval from the original delete request."
            ),
            "message": "No deletion has occurred; no local CMD approval required.",
        }

    def execute(self, plan_id, *, confirmed, owner):
        if not isinstance(plan_id, str) or not plan_id:
            raise FeishuError("A valid deletion plan ID is required.")
        if confirmed is not True:
            raise FeishuError("Explicit chat confirmation is required.")
        if not owner:
            raise FeishuError("Authenticated client identity is required.")
        self.validator._require_writes()
        # Consume before any network write: duplicate or concurrent calls fail.
        with self._lock:
            record = self._pending.get(plan_id)
            if record is None or record["owner"] != owner:
                raise FeishuError("Unknown deletion plan for this authenticated client.")
            if record["expires_at"] <= time.time():
                self._pending.pop(plan_id, None)
                raise FeishuError("Deletion plan expired; preview again.")
            self._pending.pop(plan_id)
        args = record["args"]
        self.validator._validate_wiki_boundary(args, record["wiki_binding"])
        self.validator._validate("delete_blocks", args, check_revision=True)
        return {
            "executed": True,
            "action": "delete_blocks",
            "result": self.service.delete_root_blocks(**args),
        }
