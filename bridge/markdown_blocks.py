"""Conservative Markdown -> Feishu block conversion for interview notes.

Only lines whose exact structure can be preserved are converted. Complex
tables, fenced code and inline Markdown remain unsupported rather than being
silently flattened and losing learning content. Use Docx blocks for rich text.
"""
from __future__ import annotations

import re

from .doc_operations import MAX_BLOCKS, validate_text
from .feishu import FeishuError


def markdown_to_blocks(markdown: str) -> list[dict[str, str]]:
    if not isinstance(markdown, str) or not markdown.strip():
        raise FeishuError("Markdown input cannot be empty.")
    if len(markdown) > 50000:
        raise FeishuError("Markdown input exceeds 50000 characters.")
    if "```" in markdown or "~~~" in markdown:
        raise FeishuError(
            "Fenced code blocks are not supported by the simple importer. "
            "Use explicit Docx blocks to avoid losing formatting."
        )
    blocks: list[dict[str, str]] = []
    paragraph: list[str] = []

    def flush():
        if paragraph:
            text = " ".join(paragraph).strip()
            if text:
                validate_text(text)
                blocks.append({"kind": "paragraph", "text": text})
            paragraph.clear()

    for raw in markdown.splitlines():
        line = raw.rstrip()
        if not line.strip():
            flush()
            continue
        m = re.fullmatch(r"(#{1,3})\s+(.+)", line)
        if m:
            flush()
            blocks.append({"kind": "heading" + str(len(m.group(1))), "text": validate_text(m.group(2))})
            continue
        m = re.fullmatch(r"\s*[-*+]\s+(.+)", line)
        if m:
            flush()
            blocks.append({"kind": "bullet", "text": validate_text(m.group(1))})
            continue
        m = re.fullmatch(r"\s*\d+[.)]\s+(.+)", line)
        if m:
            flush()
            blocks.append({"kind": "ordered", "text": validate_text(m.group(1))})
            continue
        m = re.fullmatch(r">\s*(.+)", line)
        if m:
            flush()
            blocks.append({"kind": "quote", "text": validate_text(m.group(1))})
            continue
        if "|" in line and line.count("|") >= 2:
            raise FeishuError("Markdown tables require rich conversion; no write performed.")
        paragraph.append(line.strip())
    flush()
    if not blocks:
        raise FeishuError("No text blocks found.")
    if len(blocks) > MAX_BLOCKS:
        raise FeishuError(
            f"Document has {len(blocks)} blocks; use batches of at most {MAX_BLOCKS}."
        )
    return blocks
