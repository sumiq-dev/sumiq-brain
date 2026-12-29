"""Stdlib-only MCP client so agent recipes can attach external MCP servers (stdio or Streamable HTTP).

Each server's tools are exposed in the toolbox under `mcp_<server>_<tool>` and follow the same
approval and event model as built-in tools.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .. import __version__

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_ENV_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class McpClientError(Exception):
    """Failed to connect to or call an external MCP server."""


def _expand_env(value: str) -> str:
    return _ENV_REF_RE.sub(lambda m: os.environ.get(m.group(1), ""), str(value))


def sanitize_tool_name(server: str, tool: str) -> str:
    """Stable tool identifier accepted by all model APIs (`[a-zA-Z0-9_-]`, <= 64 chars)."""
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", server).strip("_") or "mcp"
    t = re.sub(r"[^a-zA-Z0-9_-]+", "_", tool).strip("_") or "tool"
    return f"mcp_{s}_{t}"[:64]


def _extract_content(result: dict) -> tuple[str, bool]:
    """Flatten an MCP tools/call result into (text, is_error)."""
    is_error = bool(result.get("isError"))
    content = result.get("content")
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if not isinstance(item, dict):
                parts.append(str(item))
                continue
            if item.get("type") == "text" and item.get("text") is not None:
                parts.append(str(item["text"]))
            elif item.get("type") == "resource" and isinstance(item.get("resource"), dict):
                res = item["resource"]
                parts.append(str(res.get("text") or res.get("uri") or json.dumps(res, ensure_ascii=False)))
            else:
                parts.append(json.dumps(item, ensure_ascii=False))
        return "\n".join(parts) or "(empty result)", is_error
    if isinstance(content, str):
        return content, is_error
    return json.dumps(result, ensure_ascii=False), is_error


@dataclass
class McpServerConfig:
    name: str
    command: list[str] = field(default_factory=list)
    url: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    approve: bool = True
    timeout: float = 60.0

    @classmethod
    def from_dict(cls, name: str, data: dict) -> "McpServerConfig":
        if not SERVER_NAME_RE.match(name):
            raise ValueError(f"MCP server name '{name}' must be lowercase alphanumeric/hyphen/underscore")
        if not isinstance(data, dict):
            raise ValueError(f"MCP server '{name}' must be a mapping")
        raw_cmd = data.get("command") or []
        if isinstance(raw_cmd, str):
            raw_cmd = [raw_cmd]
        args = data.get("args") or []
        if not isinstance(raw_cmd, list) or not isinstance(args, list):
            raise ValueError(f"MCP server '{name}': command/args must be lists")
        command = [str(x) for x in [*raw_cmd, *args] if str(x)]
        url = str(data.get("url") or "").strip() or None
        if bool(command) == bool(url):
            raise ValueError(f"MCP server '{name}': set either 'command' (stdio) or 'url' (HTTP), not both")
        if url and not url.startswith(("http://", "https://")):
            raise ValueError(f"MCP server '{name}': url must start with http:// or https://")
        env = {str(k): str(v) for k, v in (data.get("env") or {}).items()}
        headers = {str(k): str(v) for k, v in (data.get("headers") or {}).items()}
        return cls(
            name=name,
            command=command,
            url=url,
            env=env,
            headers=headers,
            approve=bool(data.get("approve", True)),
            timeout=max(5.0, min(float(data.get("timeout", 60.0)), 600.0)),
        )

    def to_dict(self) -> dict:
        out: dict = {}
        if self.command:
            out["command"] = list(self.command)
        if self.url:
            out["url"] = self.url
        if self.env:
            out["env"] = dict(self.env)
        if self.headers:
            out["headers"] = dict(self.headers)
        if not self.approve:
            out["approve"] = False
        if self.timeout != 60.0:
            out["timeout"] = self.timeout
        return out


class _BaseMcpClient:
    def __init__(self, config: McpServerConfig):
        self.config = config
        self._id = 0
        self._lock = threading.Lock()

    def _next_id(self) -> int:
        self._id += 1
        return self._id

    def _rpc(self, method: str, params: dict | None = None, notify: bool = False) -> dict | None:
        raise NotImplementedError

    def initialize(self) -> None:
        self._rpc("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "ai-brain", "version": __version__},
        })
        self._rpc("notifications/initialized", {}, notify=True)

    def list_tools(self) -> list[dict]:
        res = self._rpc("tools/list", {}) or {}
        tools = res.get("tools") or []
        return [t for t in tools if isinstance(t, dict) and t.get("name")]

    def call_tool(self, name: str, args: dict) -> tuple[str, bool]:
        res = self._rpc("tools/call", {"name": name, "arguments": args or {}}) or {}
        return _extract_content(res)

    def close(self) -> None:
        pass


class StdioMcpClient(_BaseMcpClient):
    def __init__(self, config: McpServerConfig):
        super().__init__(config)
        env = {**os.environ, **{k: _expand_env(v) for k, v in config.env.items()}}
        try:
            self._proc = subprocess.Popen(
                config.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
        except OSError as e:
            raise McpClientError(f"MCP server '{config.name}' failed to start: {e}") from e

    def _rpc(self, method: str, params: dict | None = None, notify: bool = False) -> dict | None:
        with self._lock:
            if self._proc.poll() is not None:
                err = self._proc.stderr.read().strip() if self._proc.stderr else ""
                raise McpClientError(f"MCP server '{self.config.name}' exited ({self._proc.returncode}): {err[-300:]}")
            req: dict = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                req["params"] = params
            req_id = None if notify else self._next_id()
            if req_id is not None:
                req["id"] = req_id
            assert self._proc.stdin is not None and self._proc.stdout is not None
            try:
                self._proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except OSError as e:
                raise McpClientError(f"MCP server '{self.config.name}' write failed: {e}") from e
            if notify:
                return None

            result_holder: list = []
            error_holder: list[Exception] = []

            def read_reply() -> None:
                try:
                    for line in self._proc.stdout:  # type: ignore[union-attr]
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            msg = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(msg, dict) and msg.get("id") == req_id:
                            result_holder.append(msg)
                            return
                except Exception as e:
                    error_holder.append(e)

            reader = threading.Thread(target=read_reply, daemon=True)
            reader.start()
            reader.join(timeout=self.config.timeout)
            if error_holder:
                raise McpClientError(f"MCP server '{self.config.name}' read error: {error_holder[0]}")
            if not result_holder:
                raise McpClientError(f"MCP server '{self.config.name}' did not respond to {method}")
            msg = result_holder[0]
            if "error" in msg and msg["error"]:
                err = msg["error"]
                detail = err.get("message") if isinstance(err, dict) else str(err)
                raise McpClientError(f"MCP server '{self.config.name}' error: {detail}")
            return msg.get("result")

    def close(self) -> None:
        proc = getattr(self, "_proc", None)
        if proc is None:
            return
        with contextlib.suppress(OSError):
            if proc.stdin:
                proc.stdin.close()
        if proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    proc.kill()


class HttpMcpClient(_BaseMcpClient):
    def __init__(self, config: McpServerConfig):
        super().__init__(config)
        self._session_id: str | None = None

    def _rpc(self, method: str, params: dict | None = None, notify: bool = False) -> dict | None:
        with self._lock:
            req: dict = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                req["params"] = params
            req_id = None if notify else self._next_id()
            if req_id is not None:
                req["id"] = req_id
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                **{k: _expand_env(v) for k, v in self.config.headers.items()},
            }
            if self._session_id:
                headers["Mcp-Session-Id"] = self._session_id
            request = urllib.request.Request(
                self.config.url or "",
                data=json.dumps(req, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=self.config.timeout) as resp:
                    sid = resp.headers.get("Mcp-Session-Id")
                    if sid:
                        self._session_id = sid
                    if notify or resp.status == 202:
                        return None
                    raw = resp.read().decode("utf-8", errors="replace")
                    ctype = resp.headers.get_content_type()
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", errors="replace")[:300]
                raise McpClientError(f"MCP server '{self.config.name}' HTTP {e.code}: {body}") from e
            except OSError as e:
                raise McpClientError(f"MCP server '{self.config.name}' unreachable: {e}") from e

            msg = _parse_http_payload(raw, ctype, req_id)
            if msg is None:
                raise McpClientError(f"MCP server '{self.config.name}' returned no JSON-RPC reply")
            if "error" in msg and msg["error"]:
                err = msg["error"]
                detail = err.get("message") if isinstance(err, dict) else str(err)
                raise McpClientError(f"MCP server '{self.config.name}' error: {detail}")
            return msg.get("result")


def _parse_http_payload(raw: str, ctype: str, req_id: int | None) -> dict | None:
    if ctype == "text/event-stream" or raw.lstrip().startswith("event:") or raw.lstrip().startswith("data:"):
        last = None
        for block in raw.split("\n\n"):
            data = "\n".join(ln[5:].lstrip() for ln in block.splitlines() if ln.startswith("data:"))
            if not data:
                continue
            try:
                parsed = json.loads(data)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                if req_id is None or parsed.get("id") == req_id:
                    return parsed
                last = parsed
        return last
    try:
        parsed = json.loads(raw) if raw.strip() else None
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def connect_mcp(config: McpServerConfig) -> _BaseMcpClient:
    client: _BaseMcpClient = HttpMcpClient(config) if config.url else StdioMcpClient(config)
    try:
        client.initialize()
    except Exception:
        client.close()
        raise
    return client
