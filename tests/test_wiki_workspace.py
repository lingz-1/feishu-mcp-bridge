"""Offline Wiki workspace tests: titles/paths, scope boundary, ambiguity and edits.

No user OAuth, no Feishu network, no real data.
"""
import pytest

from bridge.feishu import FeishuError
from bridge.wiki_workspace import WikiWorkspace


def node(space, token, title, obj, *, parent="", has_child=False, kind="docx", **extra):
    return {
        "space_id": space,
        "node_token": token,
        "obj_token": obj,
        "obj_type": kind,
        "title": title,
        "parent_node_token": parent,
        "has_child": has_child,
        **extra,
    }


class FakeService:
    def __init__(self):
        self.config = type("Cfg", (), {
            "allowed_space_ids": frozenset({"space-1"}),
        })()
        self.verified_wiki_document_ids = set()
        self.children = {
            ("space-1", ""): [
                node("space-1", "java", "Java", "obj-java", has_child=True),
                node("space-1", "python", "Python", "obj-python", has_child=True),
                node("space-1", "link", "Offsite shortcut", "external-doc",
                     origin_space_id="outside-space"),
            ],
            ("space-1", "java"): [
                node("space-1", "thread-j", "线程池", "doc-j", parent="java"),
                node("space-1", "lock", "锁机制", "doc-lock", parent="java"),
            ],
            ("space-1", "python"): [
                node("space-1", "thread-p", "线程池", "doc-p", parent="python"),
            ],
        }
        self.nodes = {
            item["node_token"]: item
            for collection in self.children.values() for item in collection
        }
        self.changes = []
        self.reads = []
        self.doc_blocks = {
            "doc-j": [
                {"block_type": 2, "block_id": "b1", "text": {
                    "elements": [{"text_run": {"content": "A 线程池可以复用线程。 B"}}]
                }},
                {"block_type": 2, "block_id": "b2", "text": {
                    "elements": [{"text_run": {"content": "线程调度"}}]
                }},
            ],
        }

    def require_space(self, space_id):
        if space_id not in self.config.allowed_space_ids:
            raise FeishuError("Space is not allowlisted.")

    def _get(self, path, params=None):
        self.reads.append((path, params))
        if path == "/wiki/v2/spaces/get_node":
            return {"node": self.nodes[params["token"]]}
        if path == "/wiki/v2/spaces/space-1/nodes":
            return {"items": self.children.get(("space-1", params.get("parent_node_token", "")), []),
                    "has_more": False, "page_token": ""}
        raise AssertionError("unexpected FakeService request: " + path)

    def get_raw_text(self, doc_id):
        self.changes.append(("read", doc_id))
        return {"content": "This is " + doc_id, "truncated": False}

    def get_blocks(self, doc_id, token=""):
        self.changes.append(("blocks", doc_id))
        assert token == ""
        return {"items": self.doc_blocks.get(doc_id, []), "has_more": False}

    def revision(self, doc_id):
        return 10

    def append_blocks(self, doc_id, blocks, rev):
        self.changes.append(("append", doc_id, blocks, rev))
        return {"written_count": len(blocks), "revision_after": rev + 1}

    def replace_plain_block(self, doc_id, block_id, old, new, rev):
        self.changes.append(("replace", doc_id, block_id, old, new, rev))
        return {"updated": True, "revision_after": rev + 1}

    def create_wiki_doc(self, space, title, parent=""):
        self.changes.append(("create", space, title, parent))
        token = "created-" + str(len(self.changes))
        value = node(space, token, title, "doc-new", parent=parent)
        self.children.setdefault((space, parent), []).append(value)
        self.nodes[token] = value
        self.verified_wiki_document_ids.add("doc-new")
        return {"space_id": space, "node_token": token, "document_id": "doc-new"}

    def rename_wiki_node(self, space, token, title):
        self.changes.append(("rename", space, token, title))
        self.nodes[token]["title"] = title
        return {"renamed": True}


def workspace():
    return WikiWorkspace(FakeService(), cache_seconds=0)


def test_discovers_nested_wiki_paths_without_any_doc_ids():
    w = workspace()
    data = w.tree()
    assert data["total_matches"] == 5  # six pages minus one off-space shortcut
    assert "Java/线程池" in [e["path"] for e in data["items"]]
    assert "Python/线程池" in [e["path"] for e in data["items"]]
    assert "Offsite shortcut" not in str(data)


def test_ambiguous_titles_never_read_or_write():
    w = workspace()
    with pytest.raises(FeishuError, match="Ambiguous Wiki"):
        w.read("线程池")
    assert not w.service.changes


def test_full_wiki_path_selects_document_and_revalidates():
    w = workspace()
    result = w.read("Java/线程池")
    assert result["content"] == "This is doc-j"
    assert result["path"] == "Java/线程池"
    assert "doc-j" in w.service.verified_wiki_document_ids
    assert w.service.changes == [("read", "doc-j")]


def test_space_prefixed_path_is_accepted():
    w = workspace()
    assert w.read("space-1:Python/线程池")["content"] == "This is doc-p"


def test_out_of_space_move_blocks_stale_document_even_if_cached(monkeypatch):
    w = workspace()
    assert w.read("Java/锁机制")["path"] == "Java/锁机制"
    w.service.nodes["lock"]["space_id"] = "outside-space"
    # Revalidation detects a moved page after index was built.
    with pytest.raises(FeishuError, match="different space|membership/type changed"):
        w.read("Java/锁机制")
    assert w.service.changes == [("read", "doc-lock")]


def test_shortcut_does_not_allow_reading_an_outside_document():
    w = workspace()
    with pytest.raises(FeishuError, match="not found"):
        w.read("Offsite shortcut")


def test_writes_disabled_until_local_operator_opts_in(monkeypatch):
    monkeypatch.delenv("FEISHU_MCP_WRITE_ENABLED", raising=False)
    w = workspace()
    with pytest.raises(FeishuError, match="writes disabled"):
        w.append("Java/锁机制", "## 新增")


def test_append_uses_title_and_fetches_revision_automatically(monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    w = workspace()
    result = w.append("Java/锁机制", "## 面试问题\n\n- 互斥锁")
    assert result["appended_blocks"] == 2
    assert w.service.changes == [
        ("append", "doc-lock", [
            {"kind": "heading2", "text": "面试问题"},
            {"kind": "bullet", "text": "互斥锁"},
        ], 10)
    ]


def test_replace_unique_text_without_block_id(monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    w = workspace()
    result = w.replace_text("Java/线程池", "复用线程", "管理工作线程")
    assert result["updated"] is True
    assert w.service.changes == [
        ("blocks", "doc-j"),
        ("replace", "doc-j", "b1",
         "A 线程池可以复用线程。 B",
         "A 线程池可以管理工作线程。 B", 10),
    ]


def test_replace_rejects_ambiguous_content_without_writing(monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    w = workspace()
    w.service.doc_blocks["doc-j"].append({
        "block_type": 2,
        "block_id": "b3",
        "text": {"elements": [{"text_run": {"content": "复用线程"}}]},
    })
    with pytest.raises(FeishuError, match="not found uniquely"):
        w.replace_text("Java/线程池", "复用线程", "线程复用")
    assert not any(x[0] == "replace" for x in w.service.changes)


def test_replace_refuses_rich_text_multirun(monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    w = workspace()
    w.service.doc_blocks["doc-j"][0]["text"]["elements"] = [
        {"text_run": {"content": "A 线程池"}},
        {"text_run": {"content": "可以复用线程。 B"}},
    ]
    with pytest.raises(FeishuError, match="rich/mixed"):
        w.replace_text("Java/线程池", "复用线程", "新的内容")
    assert not any(x[0] == "replace" for x in w.service.changes)


def test_create_page_in_existing_space_without_folder_token(monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    w = workspace()
    out = w.create("新的面试题", parent_path="Java", markdown="# 新的面试题\n\n正文")
    assert out["created"]
    assert out["path"] == "Java/新的面试题"
    assert w.service.changes == [
        ("create", "space-1", "新的面试题", "java"),
        ("append", "doc-new", [
            {"kind": "heading1", "text": "新的面试题"},
            {"kind": "paragraph", "text": "正文"},
        ], 10),
    ]


def test_create_refuses_bad_markdown_before_mutation(monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    w = workspace()
    with pytest.raises(FeishuError, match="Unclosed fenced code"):
        w.create("Bad", markdown="```python\nprint(1)")
    assert w.service.changes == []


def test_rename_page_by_wiki_path(monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    w = workspace()
    result = w.rename("Java/锁机制", "锁与同步")
    assert result["renamed"] is True
    assert w.service.changes == [("rename", "space-1", "lock", "锁与同步")]


def test_no_partial_selection_if_wiki_pagination_repeats():
    w = workspace()
    original = w.service._get
    def infinite_page(path, params=None):
        if path.endswith("/nodes"):
            return {"items": [], "has_more": True, "page_token": "repeat"}
        return original(path, params)
    w.service._get = infinite_page
    with pytest.raises(FeishuError, match="pagination did not advance"):
        w.tree()


def test_slash_in_page_title_uses_safe_relative_path_not_failure():
    w = workspace()
    unusual = node("space-1", "slash", "Java/JVM", "doc-slash", parent="java")
    w.service.children[("space-1", "java")].append(unusual)
    w.service.nodes["slash"] = unusual
    entries = w.tree()["items"]
    assert "Java/Java%2FJVM" in [x["path"] for x in entries]
    assert w.read("Java/Java%2FJVM")["content"] == "This is doc-slash"


def test_different_pages_with_same_title_as_path_are_ambiguous():
    w = workspace()
    # One root page whose literal title is Java/线程池 and a nested page
    # Java -> 线程池 must not lead to an invisible unsafe precedence rule.
    same = node("space-1", "slash-top", "Java/线程池", "doc-other")
    w.service.children[("space-1", "")].append(same)
    w.service.nodes["slash-top"] = same
    with pytest.raises(FeishuError, match="Ambiguous Wiki"):
        w.read("Java/线程池")


def test_create_does_not_duplicate_page_in_same_parent(monkeypatch):
    monkeypatch.setenv("FEISHU_MCP_WRITE_ENABLED", "true")
    w = workspace()
    with pytest.raises(FeishuError, match="already exists"):
        w.create("线程池", parent_path="Java", markdown="不应该被写入")
    assert not any(x[0] == "create" for x in w.service.changes)
