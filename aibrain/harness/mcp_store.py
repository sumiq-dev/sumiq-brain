"""Global MCP server registry stored outside the vault (<config>/mcp_servers.yaml).

Users add an MCP server once (URL or local command), test its connection, and either enable it
everywhere (including project chats) or check it on individual agent recipes.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

import yaml

from .mcp_client import McpClientError, McpServerConfig, connect_mcp


class McpStoreError(ValueError):
    pass


@dataclass
class SavedMcpServer:
    id: str
    label: str
    config: McpServerConfig
    description: str = ""
    enabled: bool = True
    everywhere: bool = True  # true: available in all chats and projects

    @classmethod
    def from_dict(cls, sid: str, data: dict) -> "SavedMcpServer":
        if not isinstance(data, dict):
            raise McpStoreError(f"MCP server '{sid}' must be a mapping")
        try:
            cfg = McpServerConfig.from_dict(sid, data)
        except ValueError as e:
            raise McpStoreError(str(e)) from e
        label = str(data.get("label") or data.get("name") or sid).strip() or sid
        description = str(data.get("description") or "").strip()
        enabled = bool(data.get("enabled", True))
        everywhere = bool(data.get("global", data.get("everywhere", True)))
        return cls(id=sid, label=label, config=cfg, description=description, enabled=enabled, everywhere=everywhere)

    def to_dict(self) -> dict:
        out = self.config.to_dict()
        out["label"] = self.label
        if self.description:
            out["description"] = self.description
        out["enabled"] = self.enabled
        out["global"] = self.everywhere
        return out

    def summary(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "description": self.description,
            "transport": "http" if self.config.url else "stdio",
            "url": self.config.url or "",
            "command": list(self.config.command),
            "headers": dict(self.config.headers),
            "env": dict(self.config.env),
            "approve": self.config.approve,
            "timeout": self.config.timeout,
            "enabled": self.enabled,
            "global": self.everywhere,
        }


def test_mcp_config(cfg: McpServerConfig) -> dict:
    """Connect to an MCP server, list its tools, and close cleanly."""
    client = None
    try:
        client = connect_mcp(cfg)
        tools = client.list_tools()
        return {
            "ok": True,
            "count": len(tools),
            "tools": [
                {"name": str(t.get("name") or ""), "description": str(t.get("description") or "")[:160]}
                for t in tools[:50]
            ],
        }
    except (McpClientError, Exception) as e:
        return {"ok": False, "error": str(e), "count": 0, "tools": []}
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


class McpStore:
    def __init__(self, file: Path):
        self.file = file
        self._lock = threading.RLock()

    def _read(self) -> dict:
        try:
            data = yaml.safe_load(self.file.read_text(encoding="utf-8")) or {}
        except OSError:
            return {}
        except yaml.YAMLError as e:
            raise McpStoreError(f"{self.file} is not valid YAML: {e}")
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_name(self.file.name + ".tmp")
        tmp.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        tmp.replace(self.file)

    def list(self) -> list[SavedMcpServer]:
        with self._lock:
            out: list[SavedMcpServer] = []
            for sid, raw in self._read().items():
                try:
                    out.append(SavedMcpServer.from_dict(str(sid), raw))
                except McpStoreError:
                    continue
            return sorted(out, key=lambda s: s.label.lower())

    def get(self, sid: str) -> SavedMcpServer:
        for s in self.list():
            if s.id == sid:
                return s
        raise KeyError(f"unknown MCP server '{sid}'")

    def upsert(self, sid: str, data: dict) -> SavedMcpServer:
        server = SavedMcpServer.from_dict(sid, data)
        with self._lock:
            raw = self._read()
            raw[server.id] = server.to_dict()
            self._write(raw)
        return server

    def delete(self, sid: str) -> bool:
        with self._lock:
            raw = self._read()
            if sid not in raw:
                raise KeyError(f"unknown MCP server '{sid}'")
            del raw[sid]
            self._write(raw)
        return True

    def active_for(self, recipe) -> dict[str, McpServerConfig]:
        """Effective MCP servers for `recipe` (regular chat or project chat):
        all enabled global servers + any enabled saved server referenced by `recipe.mcp_refs`
        + any inline `recipe.mcp_servers` (inline wins on name conflict)."""
        merged: dict[str, McpServerConfig] = {}
        refs = set(getattr(recipe, "mcp_refs", None) or [])
        for s in self.list():
            if not s.enabled:
                continue
            if s.everywhere or s.id in refs:
                merged[s.id] = s.config
        for name, cfg in (getattr(recipe, "mcp_servers", None) or {}).items():
            merged[name] = cfg
        return merged
