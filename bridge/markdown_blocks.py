"""Conservative Markdown -> Feishu Docx block conversion.

Preserves fenced code as a native Feishu code block (with language and exact
interior indentation). Complex tables/inline rich Markdown are still rejected
or left as literal text rather than silently damaging their formatting.
"""
from __future__ import annotations

import re

from .doc_operations import MAX_BLOCKS, validate_text, code_language
from .feishu import FeishuError

_OPEN_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})([A-Za-z0-9_+#-]*)\s*$")


def markdown_to_blocks(markdown: str) -> list[dict[str, str]]:
    if not isinstance(markdown, str) or not markdown.strip():
        raise FeishuError("Markdown input cannot be empty.")
    if len(markdown) > 50000:
        raise FeishuError("Markdown input exceeds 50000 characters.")
    blocks: list[dict[str, str]] = []
    paragraph: list[str] = []
    fence = ""
    language = ""
    code_lines: list[str] = []

    def flush():
        if paragraph:
            text = " ".join(paragraph).strip()
            if text:
                validate_text(text)
                blocks.append({"kind": "paragraph", "text": text})
            paragraph.clear()

    for raw in markdown.splitlines():
        # Code payload is never stripped or interpreted as headings/lists.
        if fence:
            close_pattern = r"^ {0,3}" + re.escape(fence[0]) + "{" + str(len(fence)) + r",}\s*$"
            if re.fullmatch(close_pattern, raw):
                code_text = "\n".join(code_lines)
                validate_text(code_text)
                blocks.append({"kind": "code", "text": code_text, "language": language})
                fence = ""
                language = ""
                code_lines = []
            else:
                code_lines.append(raw)
            continue

        match = _OPEN_FENCE.fullmatch(raw)
        if match:
            flush()
            fence = match.group(1)
            language = match.group(2).lower() or "plaintext"
            code_language(language)  # Reject unknown language BEFORE any write.
            code_lines = []
            continue

        # A malformed/partial fence must not be mistaken for normal prose.
        if raw.lstrip().startswith(("```", "~~~")):
            raise FeishuError("Invalid fenced code block opener. Use ```yaml or ```.")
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

    if fence:
        raise FeishuError("Unclosed fenced code block; no write performed.")
    flush()
    if not blocks:
        raise FeishuError("No text blocks found.")
    if len(blocks) > MAX_BLOCKS:
        raise FeishuError(
            f"Document has {len(blocks)} blocks; use batches of at most {MAX_BLOCKS}."
        )
    return blocks
