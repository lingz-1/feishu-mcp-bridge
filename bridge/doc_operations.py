"""Feishu Docx + Wiki operations using the authorized USER identity.

One bounded, allowlisted service for reads and writes. Writes are only called
by an explicit local CLI confirmation or a locally approved MCP write plan.
No filesystem file is ever automatically uploaded. Nothing is retry-written.
"""
from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx

from .config import Config
from .feishu import FeishuClient, FeishuError
from .user_oauth import UserTokenManager
from scripts.feishu_smoke import parse_document_url

_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_KINDS = {
    "paragraph": (2, "text"),
    "heading1": (3, "heading1"),
    "heading2": (4, "heading2"),
    "heading3": (5, "heading3"),
    "bullet": (12, "bullet"),
    "ordered": (13, "ordered"),
    "quote": (15, "quote"),
}
_TEXT_FIELDS = {number: name for number, name in _KINDS.values()}
# Feishu Docx CodeLanguage enum, not the message Markdown enum. Keep the
# exposed names intentionally small; unknown labels are rejected, not silently
# rendered as a mismatched language. YAML is official enum 67.
_CODE_LANGUAGES = {
    "plaintext": 1, "text": 1, "txt": 1,
    "bash": 7, "c": 10, "css": 12, "dockerfile": 18,
    "go": 22, "html": 24, "json": 28, "java": 29,
    "javascript": 30, "js": 30, "kotlin": 32,
    "markdown": 39, "md": 39, "python": 49, "py": 49,
    "rust": 53, "sql": 56, "shell": 60, "sh": 60,
    "typescript": 63, "ts": 63, "xml": 66,
    "yaml": 67, "yml": 67,
}
MAX_BLOCKS = 30
MAX_BLOCK_TEXT = 8000
MAX_RAW_READ = 50000


def validate_id(value: str, label: str = "ID") -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise FeishuError(f"Invalid {label} format.")
    return value


def validate_title(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise FeishuError("Title must be 1-160 characters.")
    if any(ord(ch) < 32 for ch in value):
        raise FeishuError("Title contains invalid control characters.")
    return value.strip()


def validate_text(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_BLOCK_TEXT:
        raise FeishuError("Text must contain 1-8000 characters.")
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in value):
        raise FeishuError("Text contains invalid control characters.")
    return value


def code_language(value: str) -> int:
    if not isinstance(value, str) or value.lower() not in _CODE_LANGUAGES:
        raise FeishuError("Unsupported fenced code language; use yaml, json, python, bash, etc.")
    return _CODE_LANGUAGES[value.lower()]


def block_content(kind: str, text: str, *, language: str | None = None) -> dict:
    if kind == "code":
        # Native Docx Code block. Text includes exact spaces and newlines.
        # Keep the language label explicit so a parser error cannot create a
        # highlighted block with incorrect syntax.
        number = code_language(language)
        return {
            "block_type": 14,
            "code": {
                "elements": [{"text_run": {"content": validate_text(text)}}],
                "style": {"language": number, "wrap": True},
            },
        }
    if language is not None:
        raise FeishuError("Only a code block may specify language.")
    if kind not in _KINDS:
        raise FeishuError("Unsupported block kind. Use paragraph, heading1-3, bullet, ordered, quote or code.")
    number, field_name = _KINDS[kind]
    return {
        "block_type": number,
        field_name: {
            "elements": [{"text_run": {"content": validate_text(text)}}],
        },
    }


def block_spec_content(item: dict) -> dict:
    """Validate a single safe block spec before issuing any Feishu write."""
    if not isinstance(item, dict):
        raise FeishuError("Each block must be a dictionary.")
    kind = item.get("kind")
    expected = {"kind", "text", "language"} if kind == "code" else {"kind", "text"}
    if set(item) != expected:
        raise FeishuError("Each block needs kind and text; code also needs language.")
    return block_content(kind, item["text"], language=item.get("language"))


def safe_http_error(status: int, payload: Any) -> FeishuError:
    code = payload.get("code") if isinstance(payload, dict) else None
    safe_code = code if type(code) is int else "unavailable"
    return FeishuError(
        f"Feishu API rejected the operation: HTTP {status}, code={safe_code}. "
        "Check user scopes, resource permissions or document revision."
    )


@dataclass
class FeishuDocService:
    config: Config
    manager: UserTokenManager
    client: FeishuClient
    allowed_folder_tokens: frozenset[str] = field(default_factory=frozenset)
    created_document_ids: set[str] = field(default_factory=set)
    verified_wiki_document_ids: set[str] = field(default_factory=set)

    def __post_init__(self):
        if not self.allowed_folder_tokens:
            self.allowed_folder_tokens = frozenset(
                v.strip() for v in os.getenv("FEISHU_ALLOWED_FOLDER_TOKENS", "").split(",")
                if v.strip()
            )

    def close(self):
        self.manager.close()
        self.client.close()

    def token(self) -> str:
        self.client._verify_enabled()
        return self.manager.get_access_token()

    def require_doc(self, doc_id: str) -> str:
        validate_id(doc_id, "document ID")
        if (
            doc_id not in self.config.allowed_document_ids
            and doc_id not in self.created_document_ids
            and doc_id not in self.verified_wiki_document_ids
        ):
            raise FeishuError("Document ID is not in FEISHU_ALLOWED_DOCUMENT_IDS.")
        return doc_id

    def require_space(self, space_id: str):
        validate_id(space_id, "Wiki space ID")
        self.client.require_space(space_id)

    def _get(self, path: str, params: dict | None = None) -> dict:
        return self.client.get(path, params=params, user_access_token=self.token())

    def _write(
        self, method: str, path: str, *,
        json_body: dict,
        params: dict | None = None,
    ) -> dict:
        if method not in ("POST", "PATCH", "DELETE"):
            raise FeishuError("Unsupported write method.")
        # The path is constructed only from strict validated identifiers.
        token = self.token()
        try:
            resp = self.client.http.request(
                method,
                self.client.API_URL + path,
                headers={"Authorization": "Bearer " + token},
                params=params,
                json=json_body,
                timeout=20,
            )
        except httpx.RequestError as exc:
            raise FeishuError(
                "Write outcome unknown after transport error. Inspect destination "
                "before trying again; no automatic retries."
            ) from exc
        try:
            payload = resp.json()
        except ValueError as exc:
            raise FeishuError(
                "Write outcome uncertain (invalid response). Inspect destination "
                "before any retry."
            ) from exc
        if not isinstance(payload, dict) or resp.status_code < 200 or resp.status_code >= 300 or payload.get("code") != 0:
            raise safe_http_error(resp.status_code, payload)
        return payload.get("data") or {}

    def list_spaces(self, page_token: str = "") -> dict:
        if not self.config.allowed_space_ids:
            raise FeishuError("No allowed Wiki spaces configured.")
        params = {"page_size": 50}
        if page_token:
            params["page_token"] = validate_id(page_token, "page token")
        data = self._get("/wiki/v2/spaces", params)
        return {
            "items": [
                {
                    "space_id": x.get("space_id"),
                    "name": x.get("name"),
                    "description": x.get("description"),
                }
                for x in data.get("items", [])
                if x.get("space_id") in self.config.allowed_space_ids
            ],
            "has_more": bool(data.get("has_more")),
            "page_token": data.get("page_token", ""),
        }

    def list_nodes(self, space_id: str, parent_node_token: str = "", page_token: str = "") -> dict:
        self.require_space(space_id)
        params = {"page_size": 50}
        if parent_node_token:
            # Ensure this parent really belongs to the allowed Wiki space.
            self._check_parent(space_id, parent_node_token)
            params["parent_node_token"] = parent_node_token
        if page_token:
            params["page_token"] = validate_id(page_token, "page token")
        data = self._get(f"/wiki/v2/spaces/{space_id}/nodes", params)
        fields = ("title", "node_token", "obj_token", "obj_type", "has_child", "parent_node_token")
        return {
            "items": [{k: node.get(k) for k in fields} for node in data.get("items", [])],
            "has_more": bool(data.get("has_more")),
            "page_token": data.get("page_token", ""),
        }

    def _node(self, node_token: str) -> dict:
        validate_id(node_token, "Wiki node token")
        node = self._get("/wiki/v2/spaces/get_node", {"token": node_token}).get("node") or {}
        space_id = node.get("space_id")
        if not isinstance(space_id, str):
            raise FeishuError("Cannot verify Wiki node's space.")
        self.require_space(space_id)
        return node

    def _check_parent(self, space_id: str, parent_node_token: str):
        if self._node(parent_node_token).get("space_id") != space_id:
            raise FeishuError("Requested Wiki parent is not in the allowed space.")

    def resolve_wiki_doc(self, node_token: str) -> dict:
        node = self._node(node_token)
        if node.get("obj_type") != "docx":
            raise FeishuError("Wiki node is not a modern Docx.")
        doc_id = validate_id(node.get("obj_token"), "Wiki Docx object ID")
        # An allowed Wiki space authorizes its verified underlying Docx objects.
        # No arbitrary doc ID is added without a successful node-space check.
        self.verified_wiki_document_ids.add(doc_id)
        return {
            "document_id": doc_id,
            "space_id": node["space_id"],
            "node_token": node_token,
            "title": node.get("title", ""),
        }

    def get_meta(self, document_id: str) -> dict:
        self.require_doc(document_id)
        data = self._get(f"/docx/v1/documents/{document_id}")
        info = data.get("document")
        if not isinstance(info, dict):
            raise FeishuError("Missing document metadata in response.")
        return {
            "document_id": info.get("document_id"),
            "title": info.get("title", ""),
            "revision_id": info.get("revision_id"),
        }

    def revision(self, document_id: str) -> int:
        version = self.get_meta(document_id)["revision_id"]
        if type(version) is not int or version < 0:
            raise FeishuError("Cannot determine document revision; write denied.")
        return version

    def get_blocks(self, document_id: str, page_token: str = "") -> dict:
        self.require_doc(document_id)
        params = {"page_size": 100}
        if page_token:
            params["page_token"] = validate_id(page_token, "page token")
        data = self._get(f"/docx/v1/documents/{document_id}/blocks", params)
        return {
            "items": data.get("items") or [],
            "has_more": bool(data.get("has_more")),
            "page_token": data.get("page_token", ""),
        }

    def get_raw_text(self, document_id: str) -> dict:
        self.require_doc(document_id)
        data = self._get(f"/docx/v1/documents/{document_id}/raw_content")
        content = data.get("content", "")
        if not isinstance(content, str):
            raise FeishuError("Missing raw document content.")
        return {"content": content[:MAX_RAW_READ], "truncated": len(content) > MAX_RAW_READ}

    def get_block(self, document_id: str, block_id: str) -> dict:
        self.require_doc(document_id)
        validate_id(block_id, "block ID")
        data = self._get(f"/docx/v1/documents/{document_id}/blocks/{block_id}")
        block = data.get("block")
        if not isinstance(block, dict):
            raise FeishuError("Block data not returned.")
        return block

    def _guard_revision(self, document_id: str, expected_revision: int):
        if type(expected_revision) is not int or expected_revision < 0:
            raise FeishuError("expected_revision must be the exact nonnegative document revision.")
        current = self.revision(document_id)
        if current != expected_revision:
            raise FeishuError(
                f"Document changed since preview (expected revision={expected_revision}, "
                f"current={current}). Re-read and preview again."
            )

    def create_doc(self, folder_token: str, title: str) -> dict:
        validate_id(folder_token, "folder token")
        if folder_token not in self.allowed_folder_tokens:
            raise FeishuError("Folder not in FEISHU_ALLOWED_FOLDER_TOKENS.")
        body = {"folder_token": folder_token, "title": validate_title(title)}
        result = self._write("POST", "/docx/v1/documents", json_body=body)
        doc = result.get("document") or {}
        doc_id = validate_id(doc.get("document_id"), "new Docx ID")
        self.created_document_ids.add(doc_id)
        return {"document_id": doc_id, "title": doc.get("title", title), "created": True}

    def create_wiki_doc(self, space_id: str, title: str, parent_node_token: str = "") -> dict:
        self.require_space(space_id)
        body = {"obj_type": "docx", "node_type": "origin", "title": validate_title(title)}
        if parent_node_token:
            self._check_parent(space_id, parent_node_token)
            body["parent_node_token"] = parent_node_token
        result = self._write(
            "POST", f"/wiki/v2/spaces/{space_id}/nodes", json_body=body
        )
        node = result.get("node") or {}
        node_token = validate_id(node.get("node_token"), "new Wiki node")
        doc_id = validate_id(node.get("obj_token"), "new Docx ID")
        if node.get("space_id") not in (None, space_id):
            raise FeishuError("Created Wiki node returned an unexpected space.")
        self.created_document_ids.add(doc_id)
        return {
            "space_id": space_id,
            "node_token": node_token,
            "document_id": doc_id,
            "title": node.get("title", title),
            "created": True,
        }

    def append_blocks(self, document_id: str, blocks: list[dict], expected_revision: int) -> dict:
        self.require_doc(document_id)
        if not isinstance(blocks, list) or not 1 <= len(blocks) <= MAX_BLOCKS:
            raise FeishuError(f"Append accepts 1-{MAX_BLOCKS} blocks per operation.")
        body_blocks = []
        for block in blocks:
            body_blocks.append(block_spec_content(block))
        self._guard_revision(document_id, expected_revision)
        result = self._write(
            "POST",
            f"/docx/v1/documents/{document_id}/blocks/{document_id}/children",
            json_body={"index": -1, "children": body_blocks},
            params={
                "document_revision_id": expected_revision,
                "client_token": str(uuid.uuid4()),
            },
        )
        children = result.get("children") or []
        ids = [b.get("block_id") for b in children]
        if len(ids) != len(blocks) or not all(isinstance(x, str) and _ID.fullmatch(x) for x in ids):
            raise FeishuError(
                "Write response missing blocks: outcome uncertain; inspect doc before retry."
            )
        return {
            "written_count": len(ids),
            "block_ids": ids,
            "revision_before": expected_revision,
            "revision_after": result.get("document_revision_id"),
        }

    def replace_plain_block(
        self,
        document_id: str,
        block_id: str,
        expected_old_text: str,
        new_text: str,
        expected_revision: int,
    ) -> dict:
        self.require_doc(document_id)
        validate_id(block_id, "block ID")
        validate_text(new_text)
        self._guard_revision(document_id, expected_revision)
        block = self.get_block(document_id, block_id)
        field_name = _TEXT_FIELDS.get(block.get("block_type"))
        if field_name is None:
            raise FeishuError("Only simple text/heading/list/quote blocks can be replaced.")
        text_obj = block.get(field_name) or {}
        elements = text_obj.get("elements") or []
        if (
            len(elements) != 1
            or not isinstance(elements[0], dict)
            or "text_run" not in elements[0]
            or not isinstance(elements[0]["text_run"], dict)
        ):
            raise FeishuError(
                "Block has mixed rich text or unsupported elements; refusing lossy replacement."
            )
        run = elements[0]["text_run"]
        if run.get("content") != expected_old_text:
            raise FeishuError("Original block text differs from expected_old_text; no write.")
        if any(key not in ("content", "text_element_style") for key in run):
            raise FeishuError("Block contains extra text-run fields; refusing lossy replacement.")
        updated_run = {"content": new_text}
        if "text_element_style" in run:
            updated_run["text_element_style"] = run["text_element_style"]
        result = self._write(
            "PATCH",
            f"/docx/v1/documents/{document_id}/blocks/{block_id}",
            json_body={
                "update_text_elements": {"elements": [{"text_run": updated_run}]}
            },
            params={
                "document_revision_id": expected_revision,
                "client_token": str(uuid.uuid4()),
            },
        )
        return {
            "block_id": block_id,
            "updated": True,
            "revision_before": expected_revision,
            "revision_after": result.get("document_revision_id"),
        }

    def delete_root_blocks(
        self,
        document_id: str,
        block_ids: list[str],
        expected_revision: int,
    ) -> dict:
        self.require_doc(document_id)
        if not isinstance(block_ids, list) or not 1 <= len(block_ids) <= 10:
            raise FeishuError("Deletion accepts 1-10 consecutive top-level blocks.")
        if len(set(block_ids)) != len(block_ids):
            raise FeishuError("Duplicate block ID in deletion request.")
        for block_id in block_ids:
            validate_id(block_id, "block ID")
        self._guard_revision(document_id, expected_revision)
        root = self.get_block(document_id, document_id)
        children = root.get("children") or []
        if not isinstance(children, list):
            raise FeishuError("Root block's children list is missing.")
        start = next((i for i, item in enumerate(children) if item == block_ids[0]), -1)
        if start < 0 or children[start : start + len(block_ids)] != block_ids:
            raise FeishuError(
                "Block IDs must match an exact consecutive top-level range."
            )
        result = self._write(
            "DELETE",
            f"/docx/v1/documents/{document_id}/blocks/{document_id}/children/batch_delete",
            json_body={
                "start_index": start,
                "end_index": start + len(block_ids),
            },
            params={
                "document_revision_id": expected_revision,
                "client_token": str(uuid.uuid4()),
            },
        )
        return {
            "deleted_count": len(block_ids),
            "revision_before": expected_revision,
            "revision_after": result.get("document_revision_id"),
        }


    def batch_replace_plain_blocks(
        self, document_id: str, changes: list[dict], expected_revision: int
    ) -> dict:
        """Replace up to 20 *simple* text blocks in one revision-guarded request.

        Each replacement must give the original text as an optimistic content
        check; rich/multi-element blocks are deliberately rejected.
        """
        self.require_doc(document_id)
        if not isinstance(changes, list) or not 1 <= len(changes) <= 20:
            raise FeishuError("Batch replace accepts 1-20 simple text blocks.")
        ids = [item.get("block_id") for item in changes if isinstance(item, dict)]
        if len(ids) != len(changes) or len(set(ids)) != len(ids):
            raise FeishuError("Every change needs a unique block_id.")
        requests = []
        self._guard_revision(document_id, expected_revision)
        for item in changes:
            if set(item) != {"block_id", "expected_old_text", "new_text"}:
                raise FeishuError("Each change needs block_id, expected_old_text, new_text.")
            block_id = validate_id(item["block_id"], "block ID")
            validate_text(item["new_text"])
            block = self.get_block(document_id, block_id)
            field_name = _TEXT_FIELDS.get(block.get("block_type"))
            if not field_name:
                raise FeishuError("Cannot batch-replace non-text block.")
            elements = (block.get(field_name) or {}).get("elements") or []
            if len(elements) != 1 or not isinstance(elements[0], dict) or not isinstance(elements[0].get("text_run"), dict):
                raise FeishuError("Cannot batch-replace a mixed/rich text block.")
            original_run = elements[0]["text_run"]
            if (
                original_run.get("content") != item["expected_old_text"]
                or any(x not in ("content", "text_element_style") for x in original_run)
            ):
                raise FeishuError("Batch replace expected text mismatch or unsupported style.")
            replacement = {"content": item["new_text"]}
            if "text_element_style" in original_run:
                replacement["text_element_style"] = original_run["text_element_style"]
            requests.append({
                "block_id": block_id,
                "update_text_elements": {"elements": [{"text_run": replacement}]},
            })
        result = self._write(
            "PATCH",
            f"/docx/v1/documents/{document_id}/blocks/batch_update",
            json_body={"requests": requests},
            params={
                "document_revision_id": expected_revision,
                "client_token": str(uuid.uuid4()),
            },
        )
        return {
            "updated_count": len(requests),
            "revision_before": expected_revision,
            "revision_after": result.get("document_revision_id"),
        }

    def rename_wiki_node(self, space_id: str, node_token: str, title: str) -> dict:
        self.require_space(space_id)
        self._check_parent(space_id, node_token)
        self._write(
            "POST",
            f"/wiki/v2/spaces/{space_id}/nodes/{node_token}/update_title",
            json_body={"title": validate_title(title)},
        )
        return {"renamed": True, "node_token": node_token, "title": title}

    def read_wiki_blocks(self, node_token: str, page_token: str = "") -> dict:
        resolved = self.resolve_wiki_doc(node_token)
        params = {"page_size": 100}
        if page_token:
            params["page_token"] = validate_id(page_token, "page token")
        doc_id = resolved["document_id"]
        data = self._get(f"/docx/v1/documents/{doc_id}/blocks", params)
        return {
            **resolved,
            "items": data.get("items") or [],
            "has_more": bool(data.get("has_more")),
            "page_token": data.get("page_token", ""),
        }

    def read_wiki_text(self, node_token: str) -> dict:
        resolved = self.resolve_wiki_doc(node_token)
        doc_id = resolved["document_id"]
        data = self._get(f"/docx/v1/documents/{doc_id}/raw_content")
        content = data.get("content", "")
        if not isinstance(content, str):
            raise FeishuError("Wiki Docx returned no raw text.")
        return {
            **resolved,
            "content": content[:MAX_RAW_READ],
            "truncated": len(content) > MAX_RAW_READ,
        }

    def search_wiki(self, query: str, page_token: str = "") -> dict:
        if not self.config.allowed_space_ids:
            raise FeishuError("No Wiki spaces approved for search.")
        if not isinstance(query, str) or not 2 <= len(query.strip()) <= 120:
            raise FeishuError("Wiki search query must be 2-120 characters.")
        params = {"page_size": 50}
        if page_token:
            params["page_token"] = validate_id(page_token, "page token")
        data = self._write(
            "POST", "/wiki/v1/nodes/search",
            json_body={"query": query.strip()},
            params=params,
        )
        return {
            "items": [
                {
                    k: item.get(k) for k in (
                        "node_id", "space_id", "obj_token", "obj_type", "title", "url"
                    )
                }
                for item in data.get("res_units", data.get("items", []))
                if item.get("space_id") in self.config.allowed_space_ids
            ],
            "has_more": bool(data.get("has_more")),
            "page_token": data.get("page_token", ""),
        }


def make_service(config: Config) -> FeishuDocService:
    from .user_oauth import OAuthConfig
    return FeishuDocService(
        config=config,
        manager=UserTokenManager(OAuthConfig.from_env()),
        client=FeishuClient(config),
    )
