"""Validate conservative Markdown import (no code/table corruption)."""
import pytest

from bridge.feishu import FeishuError
from bridge.markdown_blocks import markdown_to_blocks


def test_interview_qa_markdown_becomes_structured_docx_blocks():
    src = """# Java 面试题

## 什么是线程池？
线程池用来复用线程，
降低创建成本。

- 优点一
- 优点二

1. 创建
2. 提交

> 注意边界情况
"""
    assert markdown_to_blocks(src) == [
        {"kind": "heading1", "text": "Java 面试题"},
        {"kind": "heading2", "text": "什么是线程池？"},
        {"kind": "paragraph", "text": "线程池用来复用线程， 降低创建成本。"},
        {"kind": "bullet", "text": "优点一"},
        {"kind": "bullet", "text": "优点二"},
        {"kind": "ordered", "text": "创建"},
        {"kind": "ordered", "text": "提交"},
        {"kind": "quote", "text": "注意边界情况"},
    ]


@pytest.mark.parametrize("markdown", [
    "", "   ", "| A | B |\\n|---|---|",
])
def test_unsupported_or_empty_markdown_rejected(markdown):
    with pytest.raises(FeishuError):
        markdown_to_blocks(markdown)


def test_more_than_30_blocks_requires_batches():
    with pytest.raises(FeishuError, match="batches"):
        markdown_to_blocks("\n".join(f"- item {i}" for i in range(31)))


def test_yaml_fence_is_one_native_code_block_with_exact_indentation():
    src = (
        "## Ngrok config\n\n"
        "```yaml\n"
        "version: 3\n"
        "agent:\n"
        "  authtoken: YOUR_TOKEN\n"
        "```\n"
    )
    assert markdown_to_blocks(src) == [
        {"kind": "heading2", "text": "Ngrok config"},
        {"kind": "code", "text": "version: 3\nagent:\n  authtoken: YOUR_TOKEN", "language": "yaml"},
    ]


def test_fenced_code_language_aliases_and_inner_markdown_not_parsed():
    src = "~~~yml\n# Do not become a heading\n  key: val\n- list literal\n~~~"
    assert markdown_to_blocks(src) == [
        {"kind": "code", "text": "# Do not become a heading\n  key: val\n- list literal", "language": "yml"}
    ]


@pytest.mark.parametrize("bad", [
    "```yaml\nkey: 1",
    "```nolang-not-supported\na = 1\n```",
    "```yaml\n```",
    "```yaml garbage\nvalue\n```",
])
def test_invalid_code_fence_refused_before_writing(bad):
    with pytest.raises(FeishuError):
        markdown_to_blocks(bad)


def test_multiple_code_blocks_count_as_one_block_each():
    src = "```yaml\na: 1\n```\n\n```json\n{\"a\":1}\n```"
    assert [b["kind"] for b in markdown_to_blocks(src)] == ["code", "code"]
