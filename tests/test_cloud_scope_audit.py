"""No-credentials audit of every user/tenant scope in the supplied grant list."""
from bridge.cloud_scope_audit import scope_report
from bridge.cloud_scope_profiles import (
    CLOUD_DOC_TENANT_SCOPES, CLOUD_DOC_USER_SCOPES,
)


def test_scope_catalog_has_exact_distinct_identity_counts():
    assert len(CLOUD_DOC_USER_SCOPES) == 102
    assert len(CLOUD_DOC_TENANT_SCOPES) == 94
    assert len(set(CLOUD_DOC_USER_SCOPES)) == len(CLOUD_DOC_USER_SCOPES)
    assert set(CLOUD_DOC_TENANT_SCOPES).issubset(CLOUD_DOC_USER_SCOPES)
    for scope in (
        "docx:document", "bitable:app", "slides:presentation:read",
        "board:whiteboard:node:create", "wiki:wiki", "sheets:spreadsheet",
        "docs:permission.member:transfer",
    ):
        assert scope in CLOUD_DOC_USER_SCOPES
        assert scope in CLOUD_DOC_TENANT_SCOPES
    assert "offline_access" not in CLOUD_DOC_TENANT_SCOPES


def test_report_does_not_claim_all_scopes_are_implemented():
    report = scope_report()
    assert len(report["scopes"]) == report["user_scopes_in_preset"] == 102
    assert report["tenant_scopes_in_catalog"] == 94
    assert report["named_json_operations"] >= 50
    records = {r["scope"]: r for r in report["scopes"]}
    assert records["docx:document:readonly"]["status"] == "named_json_tool"
    assert "tenant" in records["docx:document:readonly"]["identities"]
    assert records["offline_access"]["status"] == "oauth_refresh"
    assert records["offline_access"]["identities"] == ["user"]
    assert records["mindnote:node:read"]["status"] == "platform_api_not_confirmed"
    assert records["docs:event.document_edited:read"]["status"] == "event_receiver_opt_in"
    assert "not" in report["disclaimer"].lower()
