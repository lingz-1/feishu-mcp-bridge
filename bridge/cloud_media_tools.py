"""Bounded, in-memory Feishu media upload/download tools.

Feishu's Drive media upload endpoint requires multipart/form-data, and media
download returns a binary body; neither works through JSON-only OpenAPI calls.

No arbitrary HTTP destinations, filesystem reads, or local path uploads are
allowed.  Upload is one-time and requires a separate ChatGPT confirmation.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import secrets
import time
from threading import Lock

import httpx

from .feishu import FeishuError
from .mcp_advanced_api import _enabled, validate_params

_TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_NAME = re.compile(r"^[^/\\\r\n\x00-\x1f]{1,150}$")
_PARENT = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
_MAX_UPLOAD = 2_000_000  # Smaller than Feishu's 20MB API limit: MCP JSON overhead.
_MAX_DOWNLOAD = 512_000  # Never return arbitrarily large binary through ChatGPT.
_TTL = 300


def _safe_token(value: str, kind: str) -> str:
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        raise FeishuError(f"Invalid {kind}.")
    return value


def _require_enabled(*, writing: bool = False) -> None:
    if not _enabled("FEISHU_ADVANCED_API_ENABLED"):
        raise FeishuError("Enable advanced Feishu document API in the local GUI.")
    if writing and not _enabled("FEISHU_MCP_WRITE_ENABLED"):
        raise FeishuError("MCP writes are disabled in local settings.")


class CloudMediaTransfers:
    def __init__(self, service):
        self.service = service
        self._lock = Lock()
        self._pending: dict[str, dict] = {}

    def _user_token(self) -> str:
        # Media uses the authorized user's identity; tenant override is not
        # exposed, to avoid surprising broad media exfiltration.
        return self.service.token()

    def download(self, file_token: str, *, resource: str = "media",
                 extra: str = "") -> dict:
        _require_enabled()
        token = _safe_token(file_token, "media or file token")
        if resource not in ("media", "file", "export"):
            raise FeishuError("resource must be media, file or export.")
        if not isinstance(extra, str) or len(extra) > 2000:
            raise FeishuError("Invalid media access extras.")
        if extra and resource != "media":
            raise FeishuError("The extra query field is only supported for media.")
        path = (f"/drive/v1/medias/{token}/download" if resource == "media"
                else f"/drive/v1/export_tasks/file/{token}/download" if resource == "export"
                else f"/drive/v1/files/{token}/download")
        params = validate_params({"extra": extra}) if extra else {}
        auth = self._user_token()
        # Stream and cap bytes before they are buffered/returned to the client.
        try:
            with self.service.client.http.stream(
                "GET", self.service.client.API_URL + path,
                headers={"Authorization": "Bearer " + auth},
                params=params, timeout=30.0,
            ) as response:
                if response.status_code != 200:
                    raise FeishuError(
                        f"Feishu media download failed with HTTP {response.status_code}."
                    )
                declared = response.headers.get("content-length", "")
                if declared.isdecimal() and int(declared) > _MAX_DOWNLOAD:
                    raise FeishuError(
                        "Media exceeds the MCP transfer limit; use a dedicated "
                        "file export workflow for larger files."
                    )
                data = bytearray()
                for chunk in response.iter_bytes(chunk_size=32768):
                    if len(data) + len(chunk) > _MAX_DOWNLOAD:
                        raise FeishuError(
                            "Media exceeds the MCP transfer limit; download cancelled."
                        )
                    data.extend(chunk)
                content_type = response.headers.get("content-type", "application/octet-stream")
        except httpx.RequestError as exc:
            raise FeishuError(
                "Feishu media download failed due to a network error."
            ) from exc
        # Do not accept an API JSON error as a successful 'binary file'.
        if "application/json" in content_type.lower():
            raise FeishuError("Feishu returned a JSON response, not file bytes.")
        return {
            "resource": resource, "file_token": token,
            "size_bytes": len(data), "content_type": content_type.split(";")[0],
            "base64_data": base64.b64encode(data).decode("ascii"),
        }

    def preview_upload(self, *, filename: str, parent_type: str,
                       parent_node: str, base64_data: str,
                       owner: str, resource: str = "media") -> dict:
        _require_enabled(writing=True)
        if resource not in ("media", "file"):
            raise FeishuError("Upload resource must be media or file.")
        if resource == "file" and parent_type != "explorer":
            raise FeishuError("Drive file uploads require parent_type=explorer.")
        if not isinstance(owner, str) or not owner:
            raise FeishuError("Authenticated owner is required.")
        if not isinstance(filename, str) or not _NAME.fullmatch(filename):
            raise FeishuError("Invalid upload filename.")
        if not isinstance(parent_type, str) or not _PARENT.fullmatch(parent_type):
            raise FeishuError("Invalid media parent type.")
        _safe_token(parent_node, "media parent node")
        if not isinstance(base64_data, str) or len(base64_data) > 3_000_000:
            raise FeishuError("Base64 media is too large.")
        try:
            raw = base64.b64decode(base64_data, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise FeishuError("Upload bytes are not valid base64.") from exc
        if not 1 <= len(raw) <= _MAX_UPLOAD:
            raise FeishuError("Upload must contain 1-2MB of raw file data.")
        plan_id = secrets.token_urlsafe(32)
        record = {
            "owner": owner, "filename": filename, "resource": resource, "parent_type": parent_type,
            "parent_node": parent_node, "blob": raw,
            "created_at": time.time(), "expires": time.time() + _TTL,
        }
        with self._lock:
            self._pending = {k: v for k, v in self._pending.items()
                             if v["expires"] > time.time()}
            if len(self._pending) >= 5:
                raise FeishuError("Too many pending media uploads.")
            self._pending[plan_id] = record
        return {
            "status": "awaiting_explicit_chat_confirmation",
            "plan_id": plan_id,
            "filename": filename, "resource": resource, "parent_type": parent_type,
            "parent_node": parent_node, "size_bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "expires_in_seconds": _TTL,
            "instruction": (
                "Show filename, target, size and digest; execute ONLY after "
                "the user separately confirms this exact upload."
            ),
        }

    def execute_upload(self, plan_id: str, *, confirmed: bool, owner: str,
                       expected_resource: str | None = None) -> dict:
        if confirmed is not True or not isinstance(plan_id, str) or not owner:
            raise FeishuError("Separate upload confirmation is required.")
        with self._lock:
            record = self._pending.get(plan_id)
            if record is None or record["owner"] != owner:
                raise FeishuError("No media upload plan for this client.")
            if expected_resource and record["resource"] != expected_resource:
                raise FeishuError("No media upload plan for this client.")
            if record["expires"] <= time.time():
                self._pending.pop(plan_id, None)
                raise FeishuError("Media upload plan has expired.")
            self._pending.pop(plan_id)
        _require_enabled(writing=True)
        token = self._user_token()
        try:
            response = self.service.client.http.post(
                self.service.client.API_URL + ("/drive/v1/files/upload_all"
                    if record["resource"] == "file" else "/drive/v1/medias/upload_all"),
                headers={"Authorization": "Bearer " + token},
                data={
                    "file_name": record["filename"],
                    "parent_type": record["parent_type"],
                    "parent_node": record["parent_node"],
                    "size": str(len(record["blob"])),
                },
                files={
                    "file": (record["filename"], record["blob"],
                             "application/octet-stream"),
                },
                timeout=40.0,
            )
        except httpx.RequestError as exc:
            raise FeishuError(
                "Media upload result uncertain after network error; inspect "
                "the destination before trying another upload."
            ) from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise FeishuError("Media upload returned invalid JSON; outcome uncertain.") from exc
        code = data.get("code") if isinstance(data, dict) else None
        if response.status_code < 200 or response.status_code >= 300 or code != 0:
            safe_code = code if type(code) is int else "unavailable"
            raise FeishuError(
                f"Media upload failed: HTTP {response.status_code}, code={safe_code}."
            )
        result = data.get("data", {})
        return {
            "uploaded": True,
            "file_token": result.get("file_token", ""),
            "size_bytes": len(record["blob"]),
            "resource": record["resource"],
        }


def install_media_tools(mcp, service, *, caller_identity, safe):
    media = CloudMediaTransfers(service)

    @mcp.tool()
    def feishu_media_download(file_token: str, resource: str = "media",
                              extra: str = "") -> dict:
        """Download a *small* Feishu media/Drive file as base64 (<=512KB).

        resource=media: /drive/v1/medias/{token}/download
        resource=file: /drive/v1/files/{token}/download
        resource=export: /drive/v1/export_tasks/file/{token}/download
        Extra is optional for secured Base attachments. No arbitrary URLs.
        """
        return safe(lambda: (
            caller_identity(), media.download(file_token, resource=resource, extra=extra)
        )[1])

    @mcp.tool()
    def feishu_media_preview_upload(
        filename: str, parent_type: str, parent_node: str, base64_data: str
    ) -> dict:
        """Preview an in-memory media upload (<2MB) without executing it.

        The media parent can be a Docx, Base or whiteboard target. Encode
        the file bytes as base64. No local server-file access is allowed.
        """
        return safe(lambda: media.preview_upload(
            filename=filename, parent_type=parent_type,
            parent_node=parent_node, base64_data=base64_data,
            owner=caller_identity(writing=True),
        ))

    @mcp.tool()
    def feishu_media_execute_confirmed_upload(
        plan_id: str, confirmed: bool = False
    ) -> dict:
        """Execute a one-time media upload ONLY after separate user approval."""
        return safe(lambda: media.execute_upload(
            plan_id, confirmed=confirmed, owner=caller_identity(writing=True),
            expected_resource="media",
        ))


    @mcp.tool()
    def feishu_drive_download_export(file_token: str) -> dict:
        """Download small completed Drive export as base64 (up to 512 KB).

        First create an export ticket with feishu_drive_create_export_task,
        poll via feishu_drive_get_export_task, then provide its file_token.
        Larger exports must use an external streaming download client.
        """
        return safe(lambda: (
            caller_identity(), media.download(file_token, resource="export")
        )[1])

    @mcp.tool()
    def feishu_drive_preview_file_upload(
        filename: str, parent_folder_token: str, base64_data: str
    ) -> dict:
        """Preview a small Drive file upload (<2 MB) under an authorized folder.

        Uses /drive/v1/files/upload_all with parent_type=explorer.
        Does not upload during preview; no filesystem path is accepted.
        """
        return safe(lambda: media.preview_upload(
            filename=filename, parent_type="explorer",
            parent_node=parent_folder_token, base64_data=base64_data,
            owner=caller_identity(writing=True), resource="file",
        ))

    @mcp.tool()
    def feishu_drive_execute_confirmed_file_upload(
        plan_id: str, confirmed: bool = False
    ) -> dict:
        """Execute a single-use Drive-file upload plan after a NEW approval."""
        return safe(lambda: media.execute_upload(
            plan_id, confirmed=confirmed,
            owner=caller_identity(writing=True), expected_resource="file",
        ))
