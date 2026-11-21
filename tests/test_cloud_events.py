"""Offline signature, AES, replay and event-receiver safety tests."""
from __future__ import annotations

import base64
import hashlib
import json
import time

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

from bridge.cloud_events import FeishuEventReceiver, _signed
from bridge.feishu import FeishuError


def packet(event, *, now=None, nonce="example-nonce", key="local-encrypt-key"):
    clock = int(time.time()) if now is None else now
    raw = json.dumps(event, separators=(",", ":")).encode("utf-8")
    padder = PKCS7(128).padder()
    padded = padder.update(raw) + padder.finalize()
    iv = b"0123456789abcdef"
    aes_key = hashlib.sha256(key.encode("utf-8")).digest()
    encryptor = Cipher(algorithms.AES(aes_key), modes.CBC(iv)).encryptor()
    encrypted = iv + encryptor.update(padded) + encryptor.finalize()
    body = json.dumps({"encrypt": base64.b64encode(encrypted).decode("ascii")}).encode("utf-8")
    headers = {
        "x-lark-request-timestamp": str(clock),
        "x-lark-request-nonce": nonce,
        "x-lark-signature": _signed(key, str(clock), nonce, body),
    }
    return body, headers


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv("FEISHU_EVENT_RECEIVER_ENABLED", "true")
    monkeypatch.setenv("FEISHU_EVENT_ENCRYPT_KEY", "local-encrypt-key")
    monkeypatch.setenv("FEISHU_EVENT_VERIFICATION_TOKEN", "event-token")
    monkeypatch.setenv("FEISHU_APP_ID", "cli_test_app")


def test_event_callback_accepts_signed_encrypted_challenge(enabled):
    receiver = FeishuEventReceiver()
    payload, headers = packet({
        "type": "url_verification",
        "challenge": "verify-this",
        "token": "event-token",
    })
    assert receiver.process(payload, headers) == {"challenge": "verify-this"}


def test_event_callback_stores_deduplicated_document_event_only_in_memory(enabled):
    receiver = FeishuEventReceiver()
    event = {
        "header": {
            "app_id": "cli_test_app",
            "event_id": "doc-event-123",
            "event_type": "drive.file.edit_v1",
        },
        "event": {"file_token": "dummy-id", "action": "edit"},
        "token": "event-token",
    }
    raw, headers = packet(event)
    assert receiver.process(raw, headers) == {"code": 0}
    with pytest.raises(FeishuError, match="Duplicate"):
        receiver.process(raw, headers)
    raw2, headers2 = packet(event, nonce="second-nonce")
    assert receiver.process(raw2, headers2) == {"code": 0}
    events = receiver.recent()
    assert events["count"] == 1
    assert events["items"][0]["event_type"] == "drive.file.edit_v1"
    assert events["items"][0]["payload"]["file_token"] == "dummy-id"


def test_wrong_signature_or_old_timestamp_is_rejected(enabled):
    receiver = FeishuEventReceiver()
    body, headers = packet({"type": "url_verification", "challenge": "abc"})
    headers["x-lark-signature"] = "0" * 64
    with pytest.raises(FeishuError, match="signature"):
        receiver.process(body, headers)
    old = int(time.time()) - 500
    body, headers = packet({"type": "url_verification", "challenge": "abc"}, now=old)
    with pytest.raises(FeishuError, match="expired"):
        receiver.process(body, headers)


def test_plaintext_and_mismatched_identity_are_denied(enabled):
    receiver = FeishuEventReceiver()
    body = b'{"type":"url_verification","challenge":"abc"}'
    stamp = str(int(time.time()))
    headers = {
        "x-lark-request-timestamp": stamp,
        "x-lark-request-nonce": "plain",
        "x-lark-signature": _signed("local-encrypt-key", stamp, "plain", body),
    }
    with pytest.raises(FeishuError, match="Encrypted"):
        receiver.process(body, headers)
    body, headers = packet({
        "type": "url_verification",
        "challenge": "abc",
        "token": "wrong",
    })
    with pytest.raises(FeishuError, match="token"):
        receiver.process(body, headers)


def test_receiver_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("FEISHU_EVENT_RECEIVER_ENABLED", raising=False)
    receiver = FeishuEventReceiver()
    body, headers = packet({"type": "url_verification", "challenge": "abc"})
    with pytest.raises(FeishuError, match="disabled"):
        receiver.process(body, headers)
