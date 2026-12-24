"""Privacy rules: keep sensitive vault paths (`privacy.local_only_paths`) on local models only.

Patterns are vault-relative posix globs such as `areas/finance/**` or `areas/health/**`. Cloud
providers (Anthropic, OpenAI API, Claude/ChatGPT/Antigravity subscriptions, public OpenAI-compatible
servers) are blocked from reading, searching, outlining or writing matching paths. Local providers
(Ollama, llama.cpp, vLLM, or any provider with `local: true` in config.yaml) keep full access.
"""

from __future__ import annotations

import ipaddress
import re
import urllib.parse
from functools import lru_cache
from typing import Iterable

LOCAL_HOSTS = {"localhost", "ollama", "ollama.internal", "host.docker.internal"}


def normalize_pattern(pattern: str) -> str:
    p = str(pattern or "").strip().replace("\\", "/").strip("/")
    while "//" in p:
        p = p.replace("//", "/")
    return p


@lru_cache(maxsize=256)
def _compile_glob(pattern: str) -> re.Pattern[str]:
    """Compile a vault-relative glob (`**` crosses folders, `*` stays inside one segment)."""
    out = ["^"]
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                if i + 2 < n and pattern[i + 2] == "/":
                    out.append("(?:.*/)?")
                    i += 3
                else:
                    out.append(".*")
                    i += 2
            else:
                out.append("[^/]*")
                i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    out.append("$")
    return re.compile("".join(out), re.IGNORECASE)


def matches(path: str, pattern: str) -> bool:
    """Whether a vault-relative path (file or folder) falls under a `local_only_paths` pattern."""
    rel = normalize_pattern(path)
    pat = normalize_pattern(pattern)
    if not rel or not pat:
        return False
    # A trailing `/**` also protects the folder itself (e.g. `areas/finance/**` matches `areas/finance`).
    if pat.endswith("/**"):
        prefix = pat[:-3]
        if rel.lower() == prefix.lower() or rel.lower().startswith(prefix.lower() + "/"):
            return True
    elif not any(ch in pat for ch in "*?"):
        if rel.lower() == pat.lower() or rel.lower().startswith(pat.lower() + "/"):
            return True
    return bool(_compile_glob(pat).match(rel))


def is_local_only(path: str, patterns: Iterable[str]) -> bool:
    return any(matches(path, pat) for pat in patterns)


def is_local_url(base_url: str | None) -> bool:
    """Whether an OpenAI-compatible base URL points at a local or private-network server."""
    if not base_url:
        return False
    host = (urllib.parse.urlparse(base_url).hostname or "").lower()
    if not host:
        return False
    if host in LOCAL_HOSTS or host.endswith(".local") or host.endswith(".internal"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private or ip.is_link_local
    except ValueError:
        return False
