"""Preview + one-time LOCAL operator approval for MCP write operations.

No MCP tool or external HTTP request can create an approval marker.
A write plan is immutable on disk and bound to one operation, TTL and hash.
No access tokens are stored here. These files are gitignored local secrets.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path

from .doc_operations import FeishuDocService, validate_id, validate_title, validate_text
from .feishu import FeishuError

_PLAN_ID = re.compile(r"^[a-zA-Z0-9_-]{24,80}$")
_TTL = 900
_ACTIONS = frozenset({
    "append_blocks", "replace_block", "batch_replace", "delete_blocks",
    "create_doc", "create_wiki_doc", "rename_wiki_node",
})


class WritePlanGate:
    def __init__(self, service: FeishuDocService, directory: Path | None = None):
        self.service = service
        self.directory = directory or (
            Path(__file__).resolve().parent.parent / ".secrets" / "write_plans"
        )

    def _require_writes(self):
        if os.getenv("FEISHU_MCP_WRITE_ENABLED", "false").lower() != "true":
            raise FeishuError("MCP write tools disabled. Set FEISHU_MCP_WRITE_ENABLED=true locally.")

    def _file(self, plan_id: str, suffix: str) -> Path:
        if not isinstance(plan_id, str) or not _PLAN_ID.fullmatch(plan_id):
            raise FeishuError("Invalid write plan ID.")
        return self.directory / (plan_id + suffix)

    @staticmethod
    def _digest(record: dict) -> str:
        return hashlib.sha256(
            json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()

    def _validate(self, action: str, args: dict, *, check_revision: bool):
        s = self.service
        if action not in _ACTIONS or not isinstance(args, dict):
            raise FeishuError("Unsupported planned write action.")
        if action in ("append_blocks", "replace_block", "batch_replace", "delete_blocks"):
            doc_id = s.require_doc(args["document_id"])
            if check_revision:
                s._guard_revision(doc_id, args["expected_revision"])
            if action == "append_blocks":
                blocks = args["blocks"]
                if not isinstance(blocks, list) or not 1 <= len(blocks) <= 30:
                    raise FeishuError("Only 1-30 blocks per append plan.")
                from .doc_operations import block_content
                for item in blocks:
                    if not isinstance(item, dict) or set(item) != {"kind", "text"}:
                        raise FeishuError("Invalid block structure.")
                    block_content(item["kind"], item["text"])
            elif action == "replace_block":
                validate_id(args["block_id"], "block ID")
                validate_text(args["new_text"])
                if not isinstance(args["expected_old_text"], str):
                    raise FeishuError("Expected old text required.")
            elif action == "batch_replace":
                changes = args["changes"]
                if not isinstance(changes, list) or not 1 <= len(changes) <= 20:
                    raise FeishuError("Only 1-20 changes per plan.")
                for item in changes:
                    validate_id(item["block_id"], "block ID")
                    validate_text(item["new_text"])
            elif action == "delete_blocks":
                block_ids = args["block_ids"]
                if not isinstance(block_ids, list) or not 1 <= len(block_ids) <= 10:
                    raise FeishuError("Only 1-10 top-level blocks per deletion.")
                for bid in block_ids:
                    validate_id(bid, "block ID")
        elif action == "create_doc":
            validate_id(args["folder_token"], "folder token")
            if args["folder_token"] not in s.allowed_folder_tokens:
                raise FeishuError("Folder not allowlisted.")
            validate_title(args["title"])
        elif action == "create_wiki_doc":
            s.require_space(args["space_id"])
            validate_title(args["title"])
            if args.get("parent_node_token"):
                if check_revision:
                    s._check_parent(args["space_id"], args["parent_node_token"])
                validate_id(args["parent_node_token"], "parent Wiki node")
        elif action == "rename_wiki_node":
            s.require_space(args["space_id"])
            validate_id(args["node_token"], "Wiki node")
            validate_title(args["title"])
            if check_revision:
                s._check_parent(args["space_id"], args["node_token"])

    def _validate_wiki_boundary(self, args: dict, binding: dict | None):
        if binding is None:
            return
        if not isinstance(binding, dict) or set(binding) != {
            "space_id", "node_token", "document_id"
        }:
            raise FeishuError("Invalid Wiki write boundary metadata.")
        space = validate_id(binding["space_id"], "Wiki space ID")
        node_token = validate_id(binding["node_token"], "Wiki node token")
        document = validate_id(binding["document_id"], "Wiki document ID")
        if document != args.get("document_id"):
            raise FeishuError("Wiki write plan target does not match its document.")
        self.service.require_space(space)
        raw = self.service._get(
            "/wiki/v2/spaces/get_node", {"token": node_token}
        ).get("node") or {}
        if (
            raw.get("space_id") != space
            or raw.get("obj_type") != "docx"
            or raw.get("obj_token") != document
            or raw.get("node_type") in ("shortcut", "link")
            or (
                raw.get("node_type") != "origin"
                and (raw.get("origin_space_id") or raw.get("origin_node_token"))
            )
        ):
            raise FeishuError(
                "Wiki page moved or changed identity since approval; deletion denied."
            )

    def prepare(self, action: str, args: dict, *, wiki_binding: dict | None = None) -> dict:
        self._require_writes()
        self._validate(action, args, check_revision=True)
        self._validate_wiki_boundary(args, wiki_binding)
        if len(json.dumps(args, ensure_ascii=False)) > 200000:
            raise FeishuError("Write plan too large.")
        self.directory.mkdir(parents=True, exist_ok=True)
        plan_id = secrets.token_urlsafe(24)
        now = time.time()
        payload = {
            "v": 1,
            "plan_id": plan_id,
            "action": action,
            "args": args,
            "wiki_binding": wiki_binding,
            "created_at": now,
            "expires_at": now + _TTL,
        }
        digest = self._digest(payload)
        file = self._file(plan_id, ".pending")
        fd = os.open(str(file), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as target:
            json.dump({"payload": payload, "digest": digest}, target, ensure_ascii=False)
        return {
            "status": "awaiting_local_approval",
            "plan_id": plan_id,
            "action": action,
            "preview": args,
            "expires_in_seconds": _TTL,
            "approval_command": "python -m scripts.approve_write",
            "message": "Review plan on your own computer; no write performed.",
        }

    def execute(self, plan_id: str) -> dict:
        self._require_writes()
        file = self._file(plan_id, ".pending")
        marker = self._file(plan_id, ".approved")
        if not file.is_file() or not marker.is_file():
            raise FeishuError("Write plan missing or not approved locally.")
        try:
            obj = json.loads(file.read_text(encoding="utf-8"))
            payload = obj["payload"]
            digest = obj["digest"]
            if (
                payload.get("v") != 1 or payload.get("plan_id") != plan_id
                or payload["expires_at"] <= time.time()
                or digest != self._digest(payload)
                or marker.read_text(encoding="ascii").strip() != digest
            ):
                raise FeishuError("Write plan expired, corrupted or not approved.")
            # Consume the local approval atomically *before* the first mutation,
            # so replay or concurrent calls cannot duplicate writes.
            used = self._file(plan_id, ".consumed")
            os.replace(marker, used)
            used.unlink(missing_ok=True)
            file.unlink(missing_ok=True)
            action = payload["action"]
            args = payload["args"]
            self._validate_wiki_boundary(args, payload.get("wiki_binding"))
            self._validate(action, args, check_revision=True)
            methods = {
                "append_blocks": "append_blocks",
                "replace_block": "replace_plain_block",
                "batch_replace": "batch_replace_plain_blocks",
                "delete_blocks": "delete_root_blocks",
                "create_doc": "create_doc",
                "create_wiki_doc": "create_wiki_doc",
                "rename_wiki_node": "rename_wiki_node",
            }
            return {
                "executed": True,
                "action": action,
                "result": getattr(self.service, methods[action])(**args),
            }
        except FeishuError:
            raise
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise FeishuError("Local write approval could not be validated; no new write authorized.") from exc
