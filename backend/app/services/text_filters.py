"""Shared text-quality helpers for filtering front-matter metadata and sentence fragments."""

from __future__ import annotations

import re

_METADATA_BOILERPLATE_RE = re.compile(
    r"(?:"
    r"\(this article was published in\b"
    r"|^\((?:published in|preprint)\b"
    r"|\boriginally written in\b.*\btranslated into\b"
    r"|all rights reserved"
    r"|©"
    r"|\bgrants? permission to (?:reproduce|use|copy|make)\b"
    r"|\bpermission to make digital\b"
    r"|\blicensed under\b"
    r"|\bequal contribution\b"
    r"|\bwork (?:was )?(?:performed|done) while\b"
    r"|\bcorresponding author\b"
    r")",
    re.IGNORECASE,
)
# The same identifiers inside parentheses are a citation in running text, so they are only checked outside them.
_PUBLICATION_ID_RE = re.compile(
    r"\bvol\.\s*\d+.*\bno\.\s*\d+|\barxiv:\d{4}\.\d+|\bdoi:\s*10\.",
    re.IGNORECASE,
)
_PARENTHESISED_RE = re.compile(r"\([^()]*\)")
# A footnote starts with its mark: "†Human performance ..." or "7For example ..." (the number glued to the text)
_FOOTNOTE_START_RE = re.compile(r"^(?:[†‡§¶∗*]|\d{1,2}(?=[A-Z][a-z]))")
# Text pulled out of an equation: an "=" next to other maths symbols, or several maths symbols together
_MATH_SYMBOLS_RE = re.compile(r"[≥≤∑∏∈∀∃ˆ·⊙⊗∇∂√≈≠]")


def is_metadata_sentence(sentence: str) -> bool:
    """Return True when a sentence is publication boilerplate, translation note, or dangling paren fragment."""
    s = (sentence or "").strip()
    if not s:
        return True
    if s.endswith(")") and s.count("(") < s.count(")"):
        return True
    if _FOOTNOTE_START_RE.match(s):
        return True
    math_symbols = len(_MATH_SYMBOLS_RE.findall(s))
    if math_symbols >= 2 or (math_symbols and "=" in s):
        return True
    return bool(_METADATA_BOILERPLATE_RE.search(s) or _PUBLICATION_ID_RE.search(_PARENTHESISED_RE.sub("", s)))


def is_metadata_or_fragment(sentence: str, resolved_title: str = "") -> bool:
    """Return True for front-matter metadata, publication notes, or incomplete summary fragments."""
    s = (sentence or "").strip()
    if len(s) < 35 or len(s.split()) < 6:
        return True
    if s[0].islower():
        return True
    if is_metadata_sentence(s):
        return True
    if resolved_title and len(resolved_title) >= 8 and s.lower().startswith(resolved_title.lower()):
        # Authors or a subtitle follow a title in front matter; running prose continues in lowercase.
        return not s[len(resolved_title) :].lstrip()[:1].islower()
    return False
