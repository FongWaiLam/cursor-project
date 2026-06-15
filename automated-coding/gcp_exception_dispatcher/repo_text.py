from __future__ import annotations

import re


def summarize_root_cause(message: str) -> str:
    if not message:
        return "production exception"
    for raw in message.replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("at ") or line.startswith("java.") or line.startswith("org."):
            continue
        compact = re.sub(r"\s+", " ", line)
        return compact[:180]
    return "production exception"


def _exception_tokens(message: str) -> list[str]:
    patterns = (
        r"java\.lang\.(\w+)",
        r"([\w]+Exception)",
        r"([\w]+Error)",
    )
    for pattern in patterns:
        match = re.search(pattern, message, re.IGNORECASE)
        if not match:
            continue
        raw = match.group(1)
        core = re.sub(r"(Exception|Error)$", "", raw, flags=re.IGNORECASE)
        tokens = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|[0-9]|$)", core)
        if tokens:
            return [token.lower() for token in tokens]
    return []


def fix_branch_slug(message: str, *, max_words: int = 6, max_len: int = 48) -> str:
    exception_words = _exception_tokens(message)
    if exception_words:
        slug = "-".join(exception_words[:max_words])
    else:
        summary = summarize_root_cause(message).lower()
        words = re.findall(r"[a-z0-9]+", summary)
        if not words:
            return "exception"
        slug = "-".join(words[:max_words])
    if len(slug) > max_len:
        slug = slug[:max_len].rstrip("-")
    return slug or "exception"


def fix_branch_name(message: str, fingerprint: str = "") -> str:
    slug = fix_branch_slug(message)
    if not slug and fingerprint:
        slug = fingerprint[:8]
    return f"fix/fix-{slug}"
