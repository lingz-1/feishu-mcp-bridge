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
    "", "   ", "~~~python\nprint(42)\n~~~",
    "```js\nconsole.log(1)\n```",
    "| A | B |\n|---|---|",
])
def test_unsupported_or_empty_markdown_rejected(markdown):
    with pytest.raises(FeishuError):
        markdown_to_blocks(markdown)


def test_more_than_30_blocks_requires_batches():
    with pytest.raises(FeishuError, match="batches"):
        markdown_to_blocks("\n".join(f"- item {i}" for i in range(31)))
