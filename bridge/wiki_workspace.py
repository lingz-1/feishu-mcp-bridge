"""Space-scoped Feishu Wiki workspace: document discovery without user-supplied IDs.

The only configured resource boundary is FEISHU_ALLOWED_SPACE_IDS. Every
document operation resolves its target by title/path in freshly listed allowed
Wiki spaces and independently rechecks the Wiki node's current membership.
Shortcuts and ambiguous matches are never silently followed.
"""
from __future__ import annotations

import os
import re
import time
from collections import deque
from dataclasses import dataclass
from threading import RLock

from .doc_operations import (
    MAX_BLOCK_TEXT,
    FeishuDocService,
    _TEXT_FIELDS,
    validate_id,
    validate_text,
    validate_title,
)
from .feishu import FeishuError
from .markdown_blocks import markdown_to_blocks


_MAX_NODES = 2500
_MAX_PAGES = 150
_MAX_DEPTH = 24
_MAX_DOC_BLOCKS = 2000
_MAX_SELECT_LEN = 300


@dataclass(frozen=True)
class WikiEntry:
    space_id: str
    node_token: str
    obj_token: str
    obj_type: str
    title: str
    path: str
    parent_node_token: str
    has_child: bool

    def as_public(self) -> dict:
        return {
            "space_id": self.space_id,
            "path": self.path,
            "title": self.title,
            "type": self.obj_type,
            "is_document": self.obj_type == "docx",
        }


class WikiWorkspace:
    """Resolve title/path to Wiki node, then to underlying Docx on demand.

    A short cache improves normal navigation. Writes *always* bypass the cache,
    and every operation verifies node-token -> space-id / obj-token live.
    """

    def __init__(self, service: FeishuDocService, *, cache_seconds: int = 45):
        self.service = service
        self.cache_seconds = max(0, min(cache_seconds, 120))
        self._cache: list[WikiEntry] | None = None
        self._cache_expiry = 0.0
        self._lock = RLock()

    def _spaces(self) -> tuple[str, ...]:
        spaces = sorted(self.service.config.allowed_space_ids)
        if not spaces:
            raise FeishuError("Configure FEISHU_ALLOWED_SPACE_IDS with your Wiki space ID.")
        for space in spaces:
            validate_id(space, "allowed Wiki space ID")
        return tuple(spaces)

    @staticmethod
    def _page_token(token: str) -> str:
        if not isinstance(token, str) or not token or len(token) > 512 or any(
            ord(c) < 33 or ord(c) > 126 for c in token
        ):
            raise FeishuError("Invalid Wiki pagination token.")
        return token

    def _children(self, space_id: str, parent_token: str):
        next_page = ""
        seen_pages = set()
        count = 0
        while True:
            count += 1
            if count > _MAX_PAGES:
                raise FeishuError("Wiki listing exceeds page limit; no partial document selection.")
            params = {"page_size": 50}
            if parent_token:
                params["parent_node_token"] = parent_token
            if next_page:
                params["page_token"] = self._page_token(next_page)
            data = self.service._get(f"/wiki/v2/spaces/{space_id}/nodes", params)
            items = data.get("items") or []
            if not isinstance(items, list):
                raise FeishuError("Wiki listing returned an invalid nodes collection.")
            for item in items:
                if not isinstance(item, dict):
                    raise FeishuError("Wiki listing returned a malformed node.")
                # The space_id URL is a boundary, but also validate any response
                # metadata to catch shortcuts or unexpected API behavior.
                if item.get("space_id") not in (None, space_id):
                    raise FeishuError("Wiki listing returned a node from a different space.")
                yield item
            if not data.get("has_more", False):
                return
            next_page = data.get("page_token", "")
            if not next_page or next_page in seen_pages:
                raise FeishuError("Wiki pagination did not advance; aborting incomplete index.")
            seen_pages.add(next_page)

    @staticmethod
    def _shortcut(node: dict) -> bool:
        kind = node.get("node_type")
        if kind in ("shortcut", "link"):
            return True
        if kind == "origin":
            # Feishu sometimes returns origin_* identifiers even for original
            # nodes. The explicit node_type controls this distinction.
            return False
        # Missing node_type with an origin pointer is not trusted.
        return bool(node.get("origin_node_token") or node.get("origin_space_id"))

    def _build_index(self) -> list[WikiEntry]:
        records: list[WikiEntry] = []
        seen: set[tuple[str, str]] = set()
        queue = deque((space, "", "", 0) for space in self._spaces())
        while queue:
            space, parent, base_path, depth = queue.popleft()
            if depth > _MAX_DEPTH:
                raise FeishuError("Wiki tree exceeds the supported depth; index is incomplete.")
            for node in self._children(space, parent):
                token = validate_id(node.get("node_token"), "Wiki node token")
                if (space, token) in seen:
                    raise FeishuError("Repeated Wiki node detected; index may contain a cycle.")
                seen.add((space, token))
                if len(seen) > _MAX_NODES:
                    raise FeishuError("Wiki tree exceeds 2500 nodes; no partial document selection.")
                if self._shortcut(node):
                    # Shortcuts may point outside the allowed spaces; exclude
                    # them completely rather than trusting the visible link.
                    continue
                title = node.get("title")
                if not isinstance(title, str) or not title.strip():
                    raise FeishuError("Wiki node title missing; cannot safely build paths.")
                # Use reversible path encoding only for literal separators in
                # Wiki titles, e.g. title "Java/JVM" -> path segment "Java%2FJVM".
                segment = (
                    title.replace("%", "%25")
                    .replace("/", "%2F").replace("\\", "%5C")
                )
                full_path = base_path + "/" + segment if base_path else segment
                obj_type = node.get("obj_type") or ""
                obj_token = node.get("obj_token") or ""
                if obj_type == "docx":
                    validate_id(obj_token, "Wiki document object ID")
                item = WikiEntry(
                    space_id=space,
                    node_token=token,
                    obj_token=obj_token,
                    obj_type=obj_type,
                    title=title,
                    path=full_path,
                    parent_node_token=parent,
                    has_child=bool(node.get("has_child", False)),
                )
                records.append(item)
                if item.has_child:
                    queue.append((space, token, full_path, depth + 1))
        return records

    def catalog(self, *, fresh: bool = False) -> list[WikiEntry]:
        with self._lock:
            if not fresh and self._cache is not None and time.monotonic() < self._cache_expiry:
                return list(self._cache)
            records = self._build_index()
            self._cache = list(records)
            self._cache_expiry = time.monotonic() + self.cache_seconds
            return records

    def invalidate(self):
        with self._lock:
            self._cache = None
            self._cache_expiry = 0

    @staticmethod
    def _selector(selector: str) -> str:
        if not isinstance(selector, str) or not selector.strip() or len(selector) > _MAX_SELECT_LEN:
            raise FeishuError("Document selector must be a title/path of up to 300 characters.")
        if "\x00" in selector or "\\" in selector:
            raise FeishuError("Invalid Wiki document path.")
        return selector.strip().strip("/")

    def _matches(self, selector: str, *, documents_only: bool, fresh: bool, space: str = "") -> WikiEntry:
        needle = self._selector(selector)
        # A multi-space disambiguation result may be written as
        # "<space_id>:<relative Wiki path>" without a separate argument.
        if ":" in needle:
            prefix, suffix = needle.split(":", 1)
            if prefix in self._spaces():
                if space and prefix != space:
                    raise FeishuError("Conflicting Wiki space selectors.")
                space = prefix
                needle = self._selector(suffix)
        entries = self.catalog(fresh=fresh)
        if space:
            self.service.require_space(space)
            entries = [item for item in entries if item.space_id == space]
        if documents_only:
            entries = [item for item in entries if item.obj_type == "docx"]
        casefold = needle.casefold()
        matching = [
            item for item in entries
            if item.path.casefold() == casefold or item.title.casefold() == casefold
        ]
        if not matching:
            candidates = [
                item.as_public() for item in entries
                if casefold in item.title.casefold() or casefold in item.path.casefold()
            ][:8]
            if candidates:
                raise FeishuError(
                    "No exact page name/path. Try one of these complete paths: "
                    + ", ".join(f"{v['space_id']}:{v['path']}" for v in candidates)
                )
            raise FeishuError("Wiki page not found within the configured knowledge spaces.")
        if len(matching) > 1:
            raise FeishuError(
                "Ambiguous Wiki page name; specify the full path (and space_id if necessary): "
                + ", ".join(f"{item.space_id}:{item.path}" for item in matching[:12])
            )
        return matching[0]

    def _verify_node(self, entry: WikiEntry, *, require_docx: bool = True) -> WikiEntry:
        # Revalidation occurs even if the tree index was cached. A page
        # moved outside the allowlisted space cannot be edited by stale ID.
        raw = self.service._get(
            "/wiki/v2/spaces/get_node", {"token": entry.node_token}
        ).get("node") or {}
        if (
            raw.get("space_id") != entry.space_id
            or raw.get("obj_token") != entry.obj_token
            or raw.get("obj_type") != entry.obj_type
            or raw.get("node_token", entry.node_token) != entry.node_token
            or self._shortcut(raw)
        ):
            raise FeishuError("Wiki membership/type changed; refresh listing and retry.")
        if raw.get("title") != entry.title:
            raise FeishuError("Wiki page was renamed; refresh listing before editing.")
        if require_docx and entry.obj_type != "docx":
            raise FeishuError("Only modern Docx pages can be read or edited.")
        self.service.require_space(entry.space_id)
        if entry.obj_type == "docx":
            self.service.verified_wiki_document_ids.add(entry.obj_token)
        return entry

    def resolve(
        self, selector: str, *, space: str = "", fresh: bool = True,
        documents_only: bool = True,
    ) -> WikiEntry:
        entry = self._matches(
            selector, documents_only=documents_only, fresh=fresh, space=space
        )
        return self._verify_node(entry, require_docx=documents_only)

    def tree(self, query: str = "", *, max_results: int = 80) -> dict:
        entries = self.catalog(fresh=False)
        if query:
            q = self._selector(query).casefold()
            entries = [
                item for item in entries
                if q in item.title.casefold() or q in item.path.casefold()
            ]
        result = entries[:max_results]
        return {
            "items": [item.as_public() for item in result],
            "total_matches": len(entries),
            "truncated": len(entries) > len(result),
            "selection_hint": (
                "Use a unique page title or full relative path; "
                "you do NOT need document IDs or URLs."
            ),
        }

    def read(self, selector: str, *, space: str = "") -> dict:
        item = self.resolve(selector, space=space)
        data = self.service.get_raw_text(item.obj_token)
        return {
            **item.as_public(),
            "content": data["content"],
            "truncated": data["truncated"],
        }

    def read_blocks(self, selector: str, *, space: str = "", page_token: str = "") -> dict:
        item = self.resolve(selector, space=space)
        result = self.service.get_blocks(item.obj_token, page_token)
        return {**item.as_public(), **result}

    def _write_enabled(self):
        if os.getenv("FEISHU_MCP_WRITE_ENABLED", "false").strip().lower() != "true":
            raise FeishuError(
                "Wiki writes disabled. Set FEISHU_MCP_WRITE_ENABLED=true "
                "on the locally authenticated bridge, then restart it."
            )

    def _parent(self, parent_path: str, space: str) -> tuple[str, str]:
        if parent_path:
            parent = self.resolve(
                parent_path, space=space, fresh=True, documents_only=False
            )
            # Most Wiki node types (including Docx) may have nested pages.
            return parent.space_id, parent.node_token
        spaces = self._spaces()
        if space:
            self.service.require_space(space)
            return space, ""
        if len(spaces) != 1:
            raise FeishuError(
                "Multiple Wiki spaces configured. Specify a space for a root page."
            )
        return spaces[0], ""

    def create(self, title: str, *, parent_path: str = "", space: str = "",
               markdown: str = "") -> dict:
        self._write_enabled()
        validate_title(title)
        # Parse BEFORE creating any document. Unsupported Markdown should
        # never leave an empty, partially created Wiki page.
        if not isinstance(markdown, str):
            raise FeishuError("Markdown content must be a string.")
        blocks = markdown_to_blocks(markdown) if markdown.strip() else []
        target_space, parent = self._parent(parent_path, space)
        # Creating a page must not silently duplicate another page of the
        # same name under its existing Wiki parent.
        if any(
            item.space_id == target_space
            and item.parent_node_token == parent
            and item.title.casefold() == title.casefold()
            for item in self.catalog(fresh=True)
        ):
            raise FeishuError(
                "A Wiki page with that title already exists under the chosen parent. "
                "Use its title/path to edit instead of creating a duplicate."
            )
        output = self.service.create_wiki_doc(target_space, title, parent)
        self.invalidate()
        result = {
            "created": True,
            "space_id": target_space,
            "title": title,
            "path": (
                parent_path.strip("/") + "/" + title.replace("%", "%25").replace("/", "%2F").replace("\\", "%5C")
                if parent_path else title.replace("%", "%25").replace("/", "%2F").replace("\\", "%5C")
            ),
            "url": f"wiki/{output['node_token']}",
        }
        if blocks:
            try:
                revision = self.service.revision(output["document_id"])
                appended = self.service.append_blocks(
                    output["document_id"], blocks, revision
                )
            except FeishuError as exc:
                # Do not retry creation: the new page already exists.
                raise FeishuError(
                    "Wiki page was created but inserting its content failed. "
                    f"Find the newly created page by title instead of recreating it. {exc}"
                ) from exc
            result["appended_blocks"] = appended["written_count"]
        return result

    def append(self, selector: str, markdown: str, *, space: str = "") -> dict:
        self._write_enabled()
        blocks = markdown_to_blocks(markdown)
        item = self.resolve(selector, space=space)
        version = self.service.revision(item.obj_token)
        result = self.service.append_blocks(item.obj_token, blocks, version)
        return {
            "updated": True,
            "path": item.path,
            "space_id": item.space_id,
            "appended_blocks": result["written_count"],
            "revision_after": result["revision_after"],
        }

    def _text_blocks(self, item: WikiEntry) -> list[dict]:
        items: list[dict] = []
        page = ""
        seen_pages = set()
        while True:
            data = self.service.get_blocks(item.obj_token, page)
            chunk = data.get("items") or []
            if not isinstance(chunk, list):
                raise FeishuError("Document blocks malformed; refusing replacement.")
            items.extend(chunk)
            if len(items) > _MAX_DOC_BLOCKS:
                raise FeishuError("Document has too many blocks for safe text editing.")
            if not data.get("has_more"):
                return items
            next_page = data.get("page_token", "")
            if (
                not isinstance(next_page, str)
                or not next_page
                or len(next_page) > 512
                or next_page in seen_pages
            ):
                raise FeishuError("Document block pagination incomplete; refusing replacement.")
            seen_pages.add(next_page)
            page = next_page

    def _find_text_block(self, item: WikiEntry, old_text: str, *, exact: bool = False):
        if not isinstance(old_text, str) or not old_text or len(old_text) > MAX_BLOCK_TEXT:
            raise FeishuError("Old text must be a nonempty exact sentence/paragraph.")
        matches = []
        for block in self._text_blocks(item):
            if not isinstance(block, dict):
                raise FeishuError("Invalid document block in response.")
            field_name = _TEXT_FIELDS.get(block.get("block_type"))
            if field_name is None:
                continue
            runs = (block.get(field_name) or {}).get("elements") or []
            if not isinstance(runs, list):
                raise FeishuError("Invalid rich text in a document block.")
            contents = [
                (run.get("text_run") or {}).get("content", "")
                for run in runs if isinstance(run, dict)
            ]
            combined = "".join(v for v in contents if isinstance(v, str))
            count = (
                1 if exact and combined == old_text
                else combined.count(old_text) if not exact else 0
            )
            if not count:
                continue
            if (
                len(runs) != 1
                or not isinstance(runs[0], dict)
                or not isinstance(runs[0].get("text_run"), dict)
            ):
                raise FeishuError(
                    "Text occurs in a rich/mixed block; cannot safely overwrite formatting."
                )
            if count > 1:
                raise FeishuError("Text occurs more than once in the block; be more specific.")
            bid = validate_id(block.get("block_id"), "matching block ID")
            matches.append((bid, combined))
        if len(matches) != 1:
            raise FeishuError(
                "Target text not found uniquely in this document; "
                f"matching blocks={len(matches)}. Choose a more specific phrase."
            )
        return matches[0]

    def replace_text(
        self, selector: str, old_text: str, new_text: str, *, space: str = ""
    ) -> dict:
        self._write_enabled()
        validate_text(new_text)
        item = self.resolve(selector, space=space)
        block_id, original = self._find_text_block(item, old_text)
        replacement = original.replace(old_text, new_text, 1)
        validate_text(replacement)
        revision = self.service.revision(item.obj_token)
        result = self.service.replace_plain_block(
            item.obj_token, block_id, original, replacement, revision
        )
        return {
            "updated": result["updated"],
            "path": item.path,
            "space_id": item.space_id,
            "old_text": old_text,
            "new_text": new_text,
            "revision_after": result["revision_after"],
        }

    def rename(self, selector: str, new_title: str, *, space: str = "") -> dict:
        self._write_enabled()
        validate_title(new_title)
        item = self.resolve(selector, space=space)
        result = self.service.rename_wiki_node(
            item.space_id, item.node_token, new_title
        )
        self.invalidate()
        return {
            "renamed": result["renamed"],
            "old_path": item.path,
            "new_title": new_title,
            "space_id": item.space_id,
        }

    def preview_delete_paragraph(
        self, selector: str, exact_text: str, gate, *, space: str = "",
        owner: str
    ) -> dict:
        """Prepare one authenticated, chat-confirmed paragraph deletion."""
        self._write_enabled()
        item = self.resolve(selector, space=space)
        block_id, _ = self._find_text_block(item, exact_text, exact=True)
        revision = self.service.revision(item.obj_token)
        return gate.prepare("delete_blocks", {
            "document_id": item.obj_token,
            "block_ids": [block_id],
            "expected_revision": revision,
        }, wiki_binding={
            "space_id": item.space_id,
            "node_token": item.node_token,
            "document_id": item.obj_token,
        }, owner=owner)
