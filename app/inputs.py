"""Turn pasted text, link lists, text files and JSON blobs into a list of URLs."""
from __future__ import annotations

import json
import re

URL_RE = re.compile(r"https?://[^\s\"'<>\]\[{}|\\^`]+", re.IGNORECASE)
_TRAILING = ".,;:!?)"


def _clean(url: str) -> str:
    url = url.strip()
    while url and url[-1] in _TRAILING:
        # keep a closing paren if the URL also opens one (e.g. wikipedia-style)
        if url[-1] == ")" and url.count("(") >= url.count(")"):
            break
        url = url[:-1]
    return url


def _walk_json(node, out: list[str]) -> None:
    if isinstance(node, str):
        out.extend(URL_RE.findall(node))
    elif isinstance(node, dict):
        for v in node.values():
            _walk_json(v, out)
    elif isinstance(node, list):
        for v in node:
            _walk_json(v, out)


def extract_urls(text: str) -> list[str]:
    """Accepts any of:
    - a single URL, or many separated by newlines/spaces/commas
    - a JSON array of strings, an array of objects with a url/link field,
      or any nested JSON containing URL strings
    - free text with URLs sprinkled in
    Returns unique URLs in their original order.
    """
    text = (text or "").strip().lstrip("﻿")
    found: list[str] = []
    if text[:1] in "[{":
        try:
            _walk_json(json.loads(text), found)
        except ValueError:
            found = URL_RE.findall(text)
    else:
        found = URL_RE.findall(text)

    seen: set[str] = set()
    result: list[str] = []
    for raw in found:
        url = _clean(raw)
        if len(url) > 10 and url not in seen:
            seen.add(url)
            result.append(url)
    return result
