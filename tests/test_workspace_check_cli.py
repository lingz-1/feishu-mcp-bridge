"""CLI tests: explicit --demo replaces repeated WRITE prompt without weakening defaults."""
from types import SimpleNamespace

from scripts import workspace_check


class FakeService:
    def close(self):
        pass


class FakeWorkspace:
    actions = []

    def __init__(self, service):
        assert isinstance(service, FakeService)

    def tree(self):
        return {"total_matches": 2, "items": [
            {"path": "欢迎使用知识库", "type": "docx"}
        ], "truncated": False}

    def create(self, title, *, space="", markdown=""):
        self.actions.append(("create", title, space, markdown))
        return {"created": True}

    def append(self, title, text, *, space=""):
        self.actions.append(("append", title, space, text))

    def replace_text(self, title, old, new, *, space=""):
        self.actions.append(("replace", title, space, old, new))

    def read(self, title, *, space=""):
        self.actions.append(("read", title, space))
        return {"content": "MCP Bridge 空间模式联调成功。"}


def setup(monkeypatch, argv, *, enabled=True):
    FakeWorkspace.actions = []
    monkeypatch.setattr(workspace_check, "load_config", lambda:
                        SimpleNamespace(enabled=True,
                                        allowed_space_ids=frozenset({"space-1"})))
    monkeypatch.setattr(workspace_check, "make_service", lambda config: FakeService())
    monkeypatch.setattr(workspace_check, "WikiWorkspace", FakeWorkspace)
    monkeypatch.setattr(workspace_check.sys, "argv", argv)
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true" if enabled else "false")
    def reject_input(*args, **kwargs):
        raise AssertionError("workspace_check must never ask for WRITE")
    monkeypatch.setattr("builtins.input", reject_input)


def test_default_workspace_check_stays_read_only(monkeypatch, capsys):
    setup(monkeypatch, ["workspace_check"])
    assert workspace_check.main() == 0
    assert FakeWorkspace.actions == []
    assert "READ ONLY" in capsys.readouterr().out


def test_explicit_demo_creates_new_page_without_terminal_prompt(monkeypatch, capsys):
    setup(monkeypatch, ["workspace_check", "--demo"])
    assert workspace_check.main() == 0
    assert [action[0] for action in FakeWorkspace.actions] == [
        "create", "append", "replace", "read"
    ]
    assert "No terminal WRITE prompt" in capsys.readouterr().out


def test_explicit_demo_without_write_opt_in_remains_blocked(monkeypatch):
    setup(monkeypatch, ["workspace_check", "--demo"], enabled=False)
    assert workspace_check.main() == 2
    assert FakeWorkspace.actions == []
