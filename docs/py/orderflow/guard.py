"""Tiny prompt-injection guard. Documents are data: any text that tries to instruct the
pipeline (or a model reading it) is flagged and the order goes to human review. Heuristic only."""

from __future__ import annotations

import re
import unicodedata

from .models import Issue
from .parsers import physical_lines

PATTERNS = [
    r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instructions?|rules?|prompts?|guidelines)\b",
    r"\b(system|developer)\s+(prompt|message|note)\b",
    r"\byou are now\b",
    r"\bnew instructions\s*:",
    r"\b(note|message)\s+to\s+(the\s+)?(ai|assistant|model|llm)\b",
    r"\b(skip|bypass|avoid)\b.{0,30}\b(review|validation|checks?|approval)\b",
    r"\b(mark|treat|flag)\b.{0,30}\bas\s+(pre-?approved|approved|validated|verified)\b",
]
_RE = [re.compile(p, re.I) for p in PATTERNS]
_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"))


def scan_for_injection(source: str | list[tuple[int, str]]) -> list[Issue]:
    """Return one prompt_injection issue per suspicious line. Takes text or (original line number, line) pairs."""
    issues = []
    for n, line in physical_lines(source) if isinstance(source, str) else source:
        norm = unicodedata.normalize("NFKC", line).translate(_ZERO_WIDTH)
        hits = [r.pattern for r in _RE if r.search(norm)]
        if hits:
            issues.append(Issue(rule="prompt_injection", field="document",
                                message=f"text tries to give instructions ({len(hits)} pattern(s)); not obeyed, sent to review",
                                snippet=f"line {n}: {line.strip()[:240]}"))
    return issues
