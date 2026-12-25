"""Tests for Priority 4:
- Deterministic bookkeeping CSV ledger (exact Decimal VAT/net/gross math, duplicate checks, privacy)
- External MCP servers per recipe (stdio + HTTP Streamable MCP, env expansion, approvals, cleanup)
- Recipe CRUD API & YAML persistence
"""

import json
import sys
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from aibrain import ledger
from aibrain.harness.mcp_client import McpServerConfig
from aibrain.harness.recipes import Recipe, load_recipes
from aibrain.harness.runtime import Runtime
from aibrain.harness.server import create_app
from aibrain.harness.store import Store
from aibrain.harness.toolbox import ApprovalBroker, Toolbox
from aibrain.settings import Settings

STDIO_MCP_SCRIPT = """\
import json, os, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2024-11-05", "capabilities": {}}}
    elif method == "tools/list":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"tools": [
            {"name": "echo_env", "description": "Echo input and env",
             "inputSchema": {"type": "object", "properties": {"msg": {"type": "string"}}, "required": ["msg"]}}
        ]}}
    elif method == "tools/call":
        args = (msg.get("params") or {}).get("arguments") or {}
        val = f"{args.get('msg')}:{os.environ.get('TEST_MCP_TAG', '')}"
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": val}]}}
    else:
        continue
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
"""


def test_ledger_decimal_math_duplicates_and_totals(vault):
    # Exact Decimal calculations: 119.00 gross at 19% -> 100.00 net + 19.00 tax.
    n, rate, t, g = ledger.compute_amounts(gross="119.00", tax_rate=19)
    assert (n, rate, t, g) == (Decimal("100.00"), Decimal("19"), Decimal("19.00"), Decimal("119.00"))
    # Odd cent rounding guarantees net + tax == gross exactly.
    n2, _, t2, g2 = ledger.compute_amounts(gross="10.00", tax_rate=19)
    assert n2 == Decimal("8.40") and t2 == Decimal("1.60") and n2 + t2 == g2
    # Net + 7% VAT.
    n3, _, t3, g3 = ledger.compute_amounts(net="50.00", tax_rate=7)
    assert (n3, t3, g3) == (Decimal("50.00"), Decimal("3.50"), Decimal("53.50"))

    with vault.transaction("agent:bookkeeper", "record entries"):
        path, e1 = ledger.record_entry(
            vault, date="2026-12-01", vendor="Hetzner", description="Cloud server",
            category="hosting", gross=119.0, tax_rate=19, invoice_no="INV-101",
            source="2026-12-01-hetzner",
        )
        assert path == ledger.DEFAULT_LEDGER
        _, e2 = ledger.record_entry(
            vault, date="2026-12-10", vendor="Client AG", description="Consulting",
            kind="income", category="consulting", net=1000.0, tax_rate=19, invoice_no="OUT-1",
        )

        # Duplicate invoice_no or duplicate source is rejected.
        with pytest.raises(ledger.LedgerError, match="duplicate invoice"):
            ledger.record_entry(vault, date="2026-12-01", vendor="Hetzner", description="Again",
                                gross=119.0, tax_rate=19, invoice_no="INV-101")
        with pytest.raises(ledger.LedgerError, match="already recorded"):
            ledger.record_entry(vault, date="2026-12-01", vendor="Other", description="Again",
                                gross=119.0, tax_rate=19, source="2026-12-01-hetzner")

    report = ledger.query_entries(vault, year=2026, month=12)
    assert report["count"] == 2
    eur = report["totals"]["EUR"]
    assert eur["income_net"] == "1000.00" and eur["income_tax"] == "190.00" and eur["income_gross"] == "1190.00"
    assert eur["expense_net"] == "100.00" and eur["expense_tax"] == "19.00" and eur["expense_gross"] == "119.00"
    assert eur["net_profit"] == "900.00" and eur["vat_payable"] == "171.00"

    # Deleting removes entry cleanly.
    with vault.transaction("agent:bookkeeper", "delete"):
        ledger.delete_entry(vault, e1.id)
    assert ledger.query_entries(vault)["count"] == 1
    assert ledger.query_entries(vault)["entries"][0]["id"] == e2.id


def test_bookkeeping_tools_respect_read_only_and_local_only_privacy(vault):
    rec = Recipe("bk", "Bookkeeper", bookkeeping=True, web=False)
    ro = Toolbox(vault, rec, "agent:bk", lambda e: None, ApprovalBroker(), read_only=True)
    assert "ledger_query" in ro.tools and "ledger_record" not in ro.tools and "ledger_delete" not in ro.tools

    cloud = Toolbox(vault, rec, "agent:bk", lambda e: None, ApprovalBroker(),
                    blocked_paths=["areas/bookkeeping/**"])
    text, err = cloud.call("ledger_record", {"date": "2026-12-20", "vendor": "ACME", "description": "Tools", "gross": 50})
    assert err and "local models" in text

    local = Toolbox(vault, rec, "agent:bk", lambda e: None, ApprovalBroker(),
                    local_only_paths=["areas/bookkeeping/**"])
    text, err = local.call("ledger_record", {"date": "2026-12-20", "vendor": "ACME", "description": "Tools",
                                             "gross": 119, "tax_rate": 19})
    assert not err and "100.00" in text and "19.00" in text
    assert local.ctx.touched_local_only is True
    q, qerr = local.call("ledger_query", {"year": 2026})
    assert not qerr and "ACME" in q and "119.00" in q


def test_stdio_and_http_mcp_servers_in_recipe(vault, tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_MCP_SECRET", "alpha42")
    monkeypatch.setenv("HTTP_MCP_TOKEN", "bearer-xyz")

    script = tmp_path / "fake_mcp.py"
    script.write_text(STDIO_MCP_SCRIPT, encoding="utf-8")

    seen_auth: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            seen_auth.append(self.headers.get("Authorization", ""))
            msg = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            method = msg.get("method")
            mid = msg.get("id")
            if method == "notifications/initialized":
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if method == "initialize":
                res = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2024-11-05", "capabilities": {}}}
                body = json.dumps(res).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif method == "tools/list":
                res = {"jsonrpc": "2.0", "id": mid, "result": {"tools": [
                    {"name": "ping", "description": "Ping remote", "inputSchema": {"type": "object", "properties": {}}}
                ]}}
                # Return SSE payload to test Streamable HTTP SSE parsing as well.
                body = f"event: message\ndata: {json.dumps(res)}\n\n".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif method == "tools/call":
                res = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": "pong!"}]}}
                body = json.dumps(res).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        rec = Recipe(
            id="ops",
            name="Ops",
            web=False,
            mcp_servers={
                "local-stdio": McpServerConfig(
                    name="local-stdio",
                    command=[sys.executable, str(script)],
                    env={"TEST_MCP_TAG": "${TEST_MCP_SECRET}"},
                    approve=True,
                ),
                "remote-http": McpServerConfig(
                    name="remote-http",
                    url=f"http://127.0.0.1:{httpd.server_port}/mcp",
                    headers={"Authorization": "Bearer ${HTTP_MCP_TOKEN}"},
                    approve=False,
                ),
                "broken": McpServerConfig(name="broken", command=["/nonexistent-mcp-binary"], approve=False),
            },
        )
        events: list[dict] = []
        broker = ApprovalBroker()
        remembered: dict = {}

        def emit(ev: dict):
            events.append(ev)
            if ev["type"] == "approval_request":
                threading.Thread(target=broker.resolve, args=(ev["approval_id"], True, True)).start()

        tb = Toolbox(vault, rec, "agent:ops", emit, broker, thread_approvals=remembered)
        try:
            assert "mcp_local-stdio_echo_env" in tb.tools
            assert "mcp_remote-http_ping" in tb.tools
            # Broken server emits a notice instead of crashing the turn.
            assert any(e["type"] == "notice" and "broken" in e["text"] for e in events)

            # First stdio call asks approval and remembers `local-stdio`.
            out1, err1 = tb.call("mcp_local-stdio_echo_env", {"msg": "hello"})
            assert not err1 and out1 == "hello:alpha42"
            assert "local-stdio" in remembered.get("mcp", [])
            # Second stdio call skips approval.
            out2, err2 = tb.call("mcp_local-stdio_echo_env", {"msg": "again"})
            assert not err2 and out2 == "again:alpha42"
            assert sum(1 for e in events if e["type"] == "approval_request") == 1

            # HTTP MCP call works without approval (approve=False) and sends expanded header.
            out3, err3 = tb.call("mcp_remote-http_ping", {})
            assert not err3 and out3 == "pong!"
            assert all(a == "Bearer bearer-xyz" for a in seen_auth)
        finally:
            tb.close()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_recipe_crud_api_and_yaml_persistence(vault, tmp_path):
    settings = Settings.parse({"providers": {"p": {"kind": "anthropic", "api_key_env": "K"}},
                               "agents": {"default": {"provider": "p"}}})
    rdir = tmp_path / "recipes"
    rt = Runtime(vault, settings, load_recipes(rdir), Store(tmp_path / "h.db"), tmp_path / "harness",
                 recipes_dir=rdir)
    client = TestClient(create_app(rt, token="tok"))
    h = {"Authorization": "Bearer tok"}

    # Create a bookkeeper recipe with bookkeeping + MCP server via API.
    res = client.post("/api/recipes", headers=h, json={
        "id": "bookkeeper",
        "name": "Bookkeeper",
        "description": "Handles invoices and VAT.",
        "instructions": "Use ledger tools.",
        "tools": {"web": False, "bookkeeping": True, "files": False, "shell": False},
        "save": "always",
        "mcp_servers": {"acct": {"url": "https://acct.example/mcp", "approve": True}},
    })
    assert res.status_code == 200
    body = res.json()
    assert body["id"] == "bookkeeper" and body["tools"]["bookkeeping"] is True
    assert body["mcp_servers"]["acct"]["url"] == "https://acct.example/mcp"
    assert (rdir / "bookkeeper.yaml").is_file()

    # Persisted YAML reloads identically on restart.
    reloaded = load_recipes(rdir)
    assert "bookkeeper" in reloaded and reloaded["bookkeeper"].bookkeeping is True
    assert "acct" in reloaded["bookkeeper"].mcp_servers

    # Reserved project-* id is rejected.
    bad = client.post("/api/recipes", headers=h, json={"id": "project-foo", "name": "Bad"})
    assert bad.status_code == 400

    # Delete removes YAML and live recipe.
    deleted = client.delete("/api/recipes/bookkeeper", headers=h)
    assert deleted.status_code == 200 and not (rdir / "bookkeeper.yaml").exists()
    assert all(r["id"] != "bookkeeper" for r in client.get("/api/recipes", headers=h).json())


def test_global_mcp_store_api_test_connection_and_project_merging(vault, tmp_path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            msg = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            method, mid = msg.get("method"), msg.get("id")
            if method == "notifications/initialized":
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if method == "initialize":
                res = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2024-11-05", "capabilities": {}}}
            elif method == "tools/list":
                res = {"jsonrpc": "2.0", "id": mid, "result": {"tools": [
                    {"name": "ping", "description": "Ping tool"},
                    {"name": "search", "description": "Search items"},
                ]}}
            else:
                res = {"jsonrpc": "2.0", "id": mid, "result": {}}
            body = json.dumps(res).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{httpd.server_port}/mcp"
        settings = Settings.parse({"providers": {"p": {"kind": "anthropic", "api_key_env": "K"}},
                                   "agents": {"default": {"provider": "p"}}})
        rdir = tmp_path / "recipes"
        rt = Runtime(vault, settings, load_recipes(rdir), Store(tmp_path / "h.db"), tmp_path / "harness",
                     recipes_dir=rdir)
        client = TestClient(create_app(rt, token="tok"))
        h = {"Authorization": "Bearer tok"}

        # 1. Test draft before saving.
        draft = client.post("/api/mcp/test", headers=h, json={"url": url})
        assert draft.status_code == 200
        dbody = draft.json()
        assert dbody["ok"] is True and dbody["count"] == 2
        assert {t["name"] for t in dbody["tools"]} == {"ping", "search"}

        # 2. Save global, agent-only, and paused MCP servers.
        r1 = client.post("/api/mcp", headers=h, json={
            "id": "global-svc", "label": "Global Service", "url": url, "enabled": True, "global": True,
        })
        assert r1.status_code == 200 and r1.json()["global"] is True
        r2 = client.post("/api/mcp", headers=h, json={
            "id": "agent-only", "label": "Agent Only", "url": url, "enabled": True, "global": False,
        })
        assert r2.status_code == 200 and r2.json()["global"] is False
        r3 = client.post("/api/mcp", headers=h, json={
            "id": "paused-svc", "label": "Paused", "url": url, "enabled": False, "global": True,
        })
        assert r3.status_code == 200 and r3.json()["enabled"] is False

        listed = client.get("/api/mcp", headers=h).json()
        assert {s["id"] for s in listed} == {"global-svc", "agent-only", "paused-svc"}

        # 3. Test saved server by ID.
        tested = client.post("/api/mcp/global-svc/test", headers=h)
        assert tested.status_code == 200 and tested.json()["ok"] is True and tested.json()["count"] == 2
        assert client.post("/api/mcp/missing/test", headers=h).status_code == 404

        # 4. Save an agent referencing agent-only and verify YAML round-trip + active_for merging.
        rec_res = client.post("/api/recipes", headers=h, json={
            "id": "researcher",
            "name": "Researcher",
            "mcp_refs": ["agent-only", "paused-svc"],
        })
        assert rec_res.status_code == 200 and rec_res.json()["mcp_refs"] == ["agent-only", "paused-svc"]
        reloaded = load_recipes(rdir)
        assert reloaded["researcher"].mcp_refs == ["agent-only", "paused-svc"]

        # Standard & project chats automatically get enabled global servers.
        assert set(rt.mcp_store.active_for(rt.recipes["standard"])) == {"global-svc"}
        proj_recipe = Recipe("project-demo", "Demo", project="demo")
        assert set(rt.mcp_store.active_for(proj_recipe)) == {"global-svc"}
        # Researcher gets global-svc + enabled referenced agent-only, not paused-svc.
        assert set(rt.mcp_store.active_for(reloaded["researcher"])) == {"global-svc", "agent-only"}

        # 5. Delete works and 404s when missing.
        assert client.delete("/api/mcp/paused-svc", headers=h).status_code == 200
        assert client.delete("/api/mcp/paused-svc", headers=h).status_code == 404
    finally:
        httpd.shutdown()
        httpd.server_close()
