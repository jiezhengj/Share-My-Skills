#!/usr/bin/env python3
"""Verify a Markdown structure edit preserves source text and its original order.

The script computes the difference itself.  New headings, table headers and
table dividers are structural additions and are excluded from the text
comparison; every original character must survive in its original order.
Paragraph splits, merges, list markers and bold markers are layout changes and
do not affect the comparison.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)\s*$")
TITLE_H1 = re.compile(r"^#\s+(.+?)\s*$")
TITLE_TAG = re.compile(r"^<title>(.+)</title>\s*$")
LIST_PREFIX = re.compile(r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+")
TABLE_DIVIDER = re.compile(r"^[ \t]*\|?[ \t:|-]+\|?[ \t]*$")
FENCE = re.compile(r"^[ \t]*(```|~~~)")
STRUCTURE_SUFFIX = re.compile(r"\s*[｜|]\s*结构梳理\s*$")


def split_frontmatter(text: str) -> tuple[str, str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.startswith("---\n"):
        return "", text
    closing = text.find("\n---\n", 4)
    if closing < 0:
        raise ValueError("检测到未闭合的 YAML frontmatter。")
    end = closing + len("\n---\n")
    return text[:end], text[end:]


def normalized_title(value: str) -> str:
    return STRUCTURE_SUFFIX.sub("", value).strip()


def strip_document_title_metadata(body: str, document_title: str) -> tuple[str, bool]:
    """Remove a source/revised document-title line from the body comparison."""
    expected = normalized_title(document_title)
    lines = body.splitlines()
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        h1 = TITLE_H1.fullmatch(line.strip())
        title_tag = TITLE_TAG.fullmatch(line.strip())
        candidate = h1.group(1) if h1 else title_tag.group(1) if title_tag else None
        if candidate is None or normalized_title(candidate) != expected:
            return body, False
        return "\n".join(lines[:index] + lines[index + 1 :]), True
    return body, False


def is_divider(line: str) -> bool:
    return "|" in line and bool(TABLE_DIVIDER.fullmatch(line))


def code_mask(lines: list[str]) -> list[bool]:
    """True for lines strictly inside a fenced code block (fences excluded)."""
    mask: list[bool] = []
    in_code = False
    for line in lines:
        if FENCE.match(line):
            mask.append(False)
            in_code = not in_code
            continue
        mask.append(in_code)
    return mask


def structural_lines(lines: list[str]) -> list[bool]:
    """Mark lines that carry no source text: blanks, headings, table chrome."""
    code = code_mask(lines)
    flags = [
        code[index]
        or not line.strip()
        or bool(HEADING.fullmatch(line))
        or is_divider(line)
        for index, line in enumerate(lines)
    ]
    for index in range(1, len(lines)):
        if code[index] or code[index - 1]:
            continue
        if is_divider(lines[index]) and lines[index - 1].strip():
            flags[index - 1] = True
    for index in range(len(flags)):
        if code[index]:
            flags[index] = False
    return flags


def canonical_text(lines: list[str], skip: list[bool]) -> str:
    output: list[str] = []
    in_code = False
    for line, dropped in zip(lines, skip):
        if FENCE.match(line):
            in_code = not in_code
            output.append(line)
            continue
        if in_code:
            output.append(line)
            continue
        if dropped:
            continue
        line = LIST_PREFIX.sub("", line)
        # Permitted formatting: bold delimiters and Markdown table cell separators.
        output.append(line.replace("**", "").replace("|", ""))
    return re.sub(r"\s+", "", "\n".join(output))


def body_headings(lines: list[str]) -> list[str]:
    headings: list[str] = []
    in_code = False
    for line in lines:
        if FENCE.match(line):
            in_code = not in_code
            continue
        if in_code:
            continue
        matched = HEADING.fullmatch(line)
        if matched:
            headings.append(matched.group(2).strip())
    return headings


def missing_headings(source: list[str], revised: list[str]) -> list[str]:
    """Return source headings that no longer appear, in order, in the revised text."""
    missing: list[str] = []
    cursor = 0
    for heading in source:
        while cursor < len(revised) and revised[cursor] != heading:
            cursor += 1
        if cursor == len(revised):
            missing.append(heading)
        else:
            cursor += 1
    return missing


def divergence(source: str, revised: str) -> str:
    limit = min(len(source), len(revised))
    start = 0
    while start < limit and source[start] == revised[start]:
        start += 1
    return (
        "正文文字或出现顺序发生变化。\n"
        f"  原文：…{source[max(0, start - 30): start + 30]}…\n"
        f"  修订：…{revised[max(0, start - 30): start + 30]}…"
    )


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

    parser = argparse.ArgumentParser(description="校验 Markdown 结构整理是否保留原文文字和顺序。")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--revised", type=Path, required=True)
    parser.add_argument("--document-title", help="来源开头等同文档标题的 H1，按元数据从正文比较中剥离")
    args = parser.parse_args()
    try:
        source_frontmatter, source_body = split_frontmatter(args.source.read_text(encoding="utf-8"))
        revised_frontmatter, revised_body = split_frontmatter(args.revised.read_text(encoding="utf-8"))
        if source_frontmatter != revised_frontmatter:
            raise ValueError("YAML frontmatter 已被修改。")
        if args.document_title:
            source_body, source_had_title = strip_document_title_metadata(source_body, args.document_title)
            revised_body, revised_had_title = strip_document_title_metadata(revised_body, args.document_title)
            if source_had_title and not revised_had_title:
                raise ValueError("修订稿缺少来源中的文档标题元数据。")
        source_lines = source_body.splitlines()
        revised_lines = revised_body.splitlines()
        source_headings = body_headings(source_lines)
        revised_headings = body_headings(revised_lines)
        lost = missing_headings(source_headings, revised_headings)
        if lost:
            raise ValueError("原有正文标题缺失或被改写：" + "、".join(lost))
        source_text = canonical_text(source_lines, structural_lines(source_lines))
        revised_text = canonical_text(revised_lines, structural_lines(revised_lines))
        if source_text != revised_text:
            raise ValueError(divergence(source_text, revised_text))
    except (OSError, ValueError) as error:
        print(f"错误：{error}", file=sys.stderr)
        raise SystemExit(2) from error
    added = [heading for heading in revised_headings if heading not in source_headings]
    print(
        json.dumps(
            {
                "ok": True,
                "body_sha256": digest(source_text),
                "source_heading_count": len(source_headings),
                "added_headings": added,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
