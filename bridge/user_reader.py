"""Read-only Feishu operations via the locally authorized enterprise user.

Every operation checks explicit document/space allowlists. Access tokens are
loaded from the local encrypted vault and NEVER included in tool outputs.
"""
from __future__ import annotations

import os
from typing import Any

from .config import Config
from .feishu import FeishuClient, FeishuError
from .user_oauth import UserTokenManager
from scripts.feishu_smoke import parse_document_url


class UserDocumentReader:
    def __init__(
        self,
        config: Config,
        manager: UserTokenManager,
        client: FeishuClient,
        *,
        test_document_url: str = "",
    ):
        self.config = config
        self.manager = manager
        self.client = client
        self.test_document_url = test_document_url.strip()

    def _token(self) -> str:
        if not self.config.enabled:
            raise FeishuError("Feishu access is disabled in local .env.")
        return self.manager.get_access_token()

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict:
        return self.client.get(
            path,
            params=params,
            user_access_token=self._token(),
        )

    def list_wikis(self, page_token: str = "") -> dict:
        if not self.config.allowed_space_ids:
            raise FeishuError(
                "No Wiki spaces approved. Configure FEISHU_ALLOWED_SPACE_IDS."
            )
        params: dict[str, Any] = {"page_size": 50}
        if page_token:
            params["page_token"] = page_token
        data = self._get("/wiki/v2/spaces", params)
        return {
            "items": [
                {"space_id": item.get("space_id"), "name": item.get("name")}
                for item in data.get("items", [])
                if item.get("space_id") in self.config.allowed_space_ids
            ],
            "has_more": bool(data.get("has_more")),
            "page_token": data.get("page_token", ""),
        }

    def list_wiki_nodes(
        self, space_id: str, parent_node_token: str = "", page_token: str = ""
    ) -> dict:
        self.client.require_space(space_id)
        params: dict[str, Any] = {"page_size": 50}
        if parent_node_token:
            # A node token returned from an allowed space is still untrusted,
            # so the Feishu API's own space_id boundary is retained.
            params["parent_node_token"] = parent_node_token
        if page_token:
            params["page_token"] = page_token
        data = self._get(f"/wiki/v2/spaces/{space_id}/nodes", params)
        return {
            "items": [
                {
                    k: item.get(k)
                    for k in ("title", "node_token", "obj_token", "obj_type", "has_child")
                }
                for item in data.get("items", [])
            ],
            "has_more": bool(data.get("has_more")),
            "page_token": data.get("page_token", ""),
        }

    def _read_blocks(self, document_id: str, page_token: str = "") -> dict:
        params: dict[str, Any] = {"page_size": 100}
        if page_token:
            params["page_token"] = page_token
        data = self._get(
            f"/docx/v1/documents/{document_id}/blocks", params
        )
        return {
            "document_id": document_id,
            "items": data.get("items", []),
            "has_more": bool(data.get("has_more")),
            "page_token": data.get("page_token", ""),
        }

    def read_document(self, document_id: str, page_token: str = "") -> dict:
        self.client.require_document(document_id)
        return self._read_blocks(document_id, page_token)

    def read_test_document(self, page_token: str = "") -> dict:
        """Only reads the exact URL from local .env, not an arbitrary caller URL.

        For a Wiki URL, resolve that fixed node to its Docx object; no
        arbitrary wiki node resolution is exposed to ChatGPT.
        """
        if not self.test_document_url:
            raise FeishuError("FEISHU_DOC_URL has not been set.")
        kind, token = parse_document_url(self.test_document_url)
        if kind == "docx":
            docx_id = token
        else:
            data = self._get(
                "/wiki/v2/spaces/get_node", {"token": token}
            )
            node = data.get("node") or {}
            if node.get("obj_type") != "docx" or not node.get("obj_token"):
                raise FeishuError("Configured Wiki node is not a Docx document.")
            docx_id = node["obj_token"]
        return self._read_blocks(docx_id, page_token)


def make_reader(config: Config) -> UserDocumentReader:
    from .user_oauth import OAuthConfig
    manager = UserTokenManager(OAuthConfig.from_env())
    client = FeishuClient(config)
    return UserDocumentReader(
        config, manager, client,
        test_document_url=os.getenv("FEISHU_DOC_URL", ""),
    )
