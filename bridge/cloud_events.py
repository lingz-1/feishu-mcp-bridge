"""Opt-in signed Feishu cloud-document event receiver.

Must be configured in Feishu Developer Console with Encrypt Key and Verification
Token. The public callback uses the *existing MCP ngrok host* at /feishu/events.
It is NOT an OAuth endpoint; cryptographic Feishu signature verification is
mandatory and happens before decryption. Events are never written to disk and
never trigger automatic document mutations.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import time
from collections import deque
from threading import Lock

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

from .feishu import FeishuError


_MAX_BODY = 128_000
_MAX_EVENT = 100
_EVENT_TTL = 86400
_REPLAY_WINDOW = 300


def events_enabled() -> bool:
    return os.getenv("FEISHU_EVENT_RECEIVER_ENABLED", "false").strip().lower() == "true"


def _signed(key: str, ts: str, nonce: str, body: bytes) -> str:
    return hashlib.sha256((ts + nonce + key).encode("utf-8") + body).hexdigest()


def _decrypt(encrypt_key: str, encoded: str) -> dict:
    if not isinstance(encoded, str) or len(encoded) > 180000:
        raise FeishuError("Invalid encrypted Feishu event.")
    try:
        binary = base64.b64decode(encoded, validate=True)
        if len(binary) < 32 or (len(binary) - 16) % 16:
            raise ValueError("ciphertext length")
        iv, cipher = binary[:16], binary[16:]
        aes_key = hashlib.sha256(encrypt_key.encode("utf-8")).digest()
        decryptor = Cipher(algorithms.AES(aes_key), modes.CBC(iv)).decryptor()
        padded = decryptor.update(cipher) + decryptor.finalize()
        unpadder = PKCS7(128).unpadder()
        plaintext = unpadder.update(padded) + unpadder.finalize()
        parsed = json.loads(plaintext)
    except (ValueError, binascii.Error, KeyError, TypeError, UnicodeError) as exc:
        raise FeishuError("Invalid encrypted Feishu event payload.") from exc
    if not isinstance(parsed, dict):
        raise FeishuError("Invalid Feishu event JSON object.")
    return parsed


class FeishuEventReceiver:
    def __init__(self):
        self._lock = Lock()
        self._nonces = {}
        self._ids = {}
        self._events = deque(maxlen=_MAX_EVENT)

    def process(self, raw_body: bytes, headers: dict, *, now: float | None = None) -> dict:
        if not events_enabled():
            raise FeishuError("Event receiver is disabled in local settings.")
        key = os.getenv("FEISHU_EVENT_ENCRYPT_KEY", "")
        verify_token = os.getenv("FEISHU_EVENT_VERIFICATION_TOKEN", "")
        if not key or not verify_token:
            raise FeishuError("Feishu event encryption/verification credentials are missing.")
        if not isinstance(raw_body, bytes) or not 1 <= len(raw_body) <= _MAX_BODY:
            raise FeishuError("Invalid Feishu event request size.")
        ts = str(headers.get("x-lark-request-timestamp", ""))
        nonce = str(headers.get("x-lark-request-nonce", ""))
        signature = str(headers.get("x-lark-signature", "")).lower()
        clock = time.time() if now is None else now
        if (not ts.isdecimal() or len(ts) > 12 or not nonce or len(nonce) > 150
                or len(signature) != 64 or abs(clock - int(ts)) > _REPLAY_WINDOW):
            raise FeishuError("Invalid or expired Feishu event signature headers.")
        expected = _signed(key, ts, nonce, raw_body)
        if not hmac.compare_digest(signature, expected):
            raise FeishuError("Feishu event signature did not match.")
        try:
            outer = json.loads(raw_body)
        except ValueError as exc:
            raise FeishuError("Invalid Feishu event JSON.") from exc
        if not isinstance(outer, dict) or set(outer) != {"encrypt"}:
            raise FeishuError("Encrypted Feishu event is required.")
        event = _decrypt(key, outer["encrypt"])
        # Verification Token may be carried by v1 events. For v2, the signed
        # and encrypted request is authenticated using the Encrypt Key.
        supplied_token = event.get("token")
        if supplied_token is not None and (
            not isinstance(supplied_token, str)
            or not hmac.compare_digest(supplied_token, verify_token)
        ):
            raise FeishuError("Feishu event verification token mismatch.")
        event_header = event.get("header", {}) if isinstance(event.get("header"), dict) else {}
        origin = event_header.get("app_id")
        configured_app = os.getenv("FEISHU_APP_ID", "")
        if origin and configured_app and origin != configured_app:
            raise FeishuError("Feishu event application identity mismatch.")

        with self._lock:
            self._nonces = {n: t for n, t in self._nonces.items()
                            if clock - t < _REPLAY_WINDOW}
            replay = (ts, nonce)
            if replay in self._nonces:
                raise FeishuError("Duplicate Feishu signed event request.")
            self._nonces[replay] = clock

            if event.get("type") == "url_verification":
                challenge = event.get("challenge")
                if not isinstance(challenge, str) or not challenge or len(challenge) > 1000:
                    raise FeishuError("Invalid Feishu callback challenge.")
                return {"challenge": challenge}

            event_type = str(event_header.get("event_type", event.get("type", "")))
            event_id = event_header.get("event_id")
            if not event_type or len(event_type) > 120:
                raise FeishuError("Missing Feishu event type.")
            if event_id and not isinstance(event_id, str):
                raise FeishuError("Invalid Feishu event ID.")
            self._ids = {eid: t for eid, t in self._ids.items()
                         if clock - t < _EVENT_TTL}
            if event_id and event_id in self._ids:
                return {"code": 0}
            if event_id:
                self._ids[event_id] = clock
            self._events.append({
                "received_at": clock,
                "event_type": event_type,
                "event_id": event_id or "",
                # Keep original event in memory (never logs/disk).
                "payload": event.get("event", {}),
            })
        return {"code": 0}

    def recent(self, limit: int = 20) -> dict:
        if not events_enabled():
            raise FeishuError("Event receiver is disabled.")
        if type(limit) is not int or limit < 1 or limit > 50:
            raise FeishuError("Limit must be 1-50.")
        clock = time.time()
        with self._lock:
            events = [x for x in reversed(self._events)
                      if clock - x["received_at"] <= _EVENT_TTL][:limit]
        return {
            "items": events,
            "count": len(events),
            "buffer": "memory_only",
            "callback_path": "/feishu/events",
            "no_automatic_writes": True,
        }

# One in-memory receiver is shared by HTTP callback and authenticated MCP tools.
RECEIVER = FeishuEventReceiver()
