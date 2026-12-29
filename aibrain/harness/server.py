"""HTTP API for the harness (the web UI talks to this). Local by default: binds to 127.0.0.1."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import sys
import threading
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .. import graph, misses
from ..gardener import allow_merges
from ..settings import SettingsError
from ..vault import VaultError
from . import options
from .accounts import AccountError
from .attachments import MAX_BYTES, AttachmentError, public
from ..connector import VERSION as CONNECTOR_VERSION
from .connectors import POLL_SECONDS, ConnectorError
from .mcp_store import McpStoreError
from .projects import ProjectError
from .recipes import RecipeError
from .runtime import Runtime


class NewThread(BaseModel):
    recipe: str = "standard"
    options: dict | None = None


class NewMessage(BaseModel):
    text: str = ""
    attachments: list[str] = []  # ids of uploaded files


class Decision(BaseModel):
    approved: bool
    remember: bool = False


class LoginCode(BaseModel):
    code: str


class NewProject(BaseModel):
    name: str
    folder: str | None = None   # an existing folder: in the workspaces root, in a root, or on `machine`
    git_url: str | None = None  # or a repository to clone (https only)
    machine: str | None = None  # the connected machine the folder is on


class Pairing(BaseModel):
    code: str
    name: str = ""
    system: str = ""
    version: int = 0


class PairRequest(BaseModel):
    name: str = ""
    system: str = ""
    version: int = 0


class PairClaim(BaseModel):
    request_id: str
    secret: str


class Poll(BaseModel):
    version: int = 0
    machine: dict | None = None
    wait: float | None = None


class JobResult(BaseModel):
    id: str
    ok: bool
    value: object = None


class JobOutput(BaseModel):
    id: str
    chunk: str = ""


class RepoRevert(BaseModel):
    path: str | None = None


class RepoCommit(BaseModel):
    message: str
    paths: list[str] | None = None


class RepoPush(BaseModel):
    remote: str = "origin"
    branch: str | None = None


class UndoFiling(BaseModel):
    path: str | None = None


class SaveRecipe(BaseModel):
    id: str
    name: str = ""
    description: str = ""
    instructions: str = ""
    provider: str | None = None
    model: str | None = None
    effort: str | None = None
    tools: dict = {}
    workspaces: list[str] = []
    shell_allow: list[str] = []
    approve_writes: bool = True
    save: str | None = None
    mcp_refs: list[str] = []
    mcp_servers: dict = {}


class SaveMcpServer(BaseModel):
    model_config = {"populate_by_name": True}
    id: str
    label: str = ""
    description: str = ""
    url: str | None = None
    command: list[str] = []
    headers: dict[str, str] = {}
    env: dict[str, str] = {}
    approve: bool = True
    timeout: float = 60.0
    enabled: bool = True
    everywhere: bool = Field(default=True, alias="global")


class TestMcpServer(BaseModel):
    id: str = "test"
    url: str | None = None
    command: list[str] = []
    headers: dict[str, str] = {}
    env: dict[str, str] = {}
    approve: bool = True
    timeout: float = 20.0


class Forget(BaseModel):
    note: str | None = None  # None: all of them


class GardenerRun(BaseModel):
    merge: bool | None = None


class BulkPlan(BaseModel):
    source: str


class BulkRun(BaseModel):
    batch_id: str
    extract_only: bool = False
    limit: int | None = None
    max_cost_usd: float | None = None


SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; "
        "base-uri 'self'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(self), geolocation=()",
}


def default_web_dir() -> Path | None:
    env = os.environ.get("BRAIN_WEB_DIR")
    candidates: list[Path] = [Path(env)] if env else []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "web" / "out")
    candidates.append(Path(__file__).resolve().parents[2] / "web" / "out")
    return next((p for p in candidates if (p / "index.html").is_file()), None)


def create_app(runtime: Runtime, token: str | None = None, web_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="AI Brain harness", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        return response

    def auth(request: Request) -> None:
        if token is None:
            return
        supplied = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if not hmac.compare_digest(supplied.encode(), token.encode()):
            raise HTTPException(401, "missing or invalid token")

    api = [Depends(auth)]
    connectors = runtime.projects.connectors

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/recipes", dependencies=api)
    def recipes():
        return [{**r.summary(), "defaults": options.defaults(r, runtime.settings)} for r in runtime.recipes.values()]

    @app.post("/api/recipes", dependencies=api)
    def upsert_recipe(body: SaveRecipe):
        try:
            r = runtime.save_recipe(body.id, body.model_dump(exclude={"id"}))
        except RecipeError as e:
            raise HTTPException(400, str(e))
        return {**r.summary(), "defaults": options.defaults(r, runtime.settings)}

    @app.delete("/api/recipes/{rid}", dependencies=api)
    def remove_recipe(rid: str):
        try:
            runtime.delete_recipe(rid)
        except KeyError as e:
            raise HTTPException(404, str(e))
        except RecipeError as e:
            raise HTTPException(400, str(e))
        return {"removed": True}

    # Global MCP servers (see mcp_store.py): configured once, testable live, enabled everywhere or per-agent.
    @app.get("/api/mcp", dependencies=api)
    def list_mcp_servers():
        return runtime.list_mcp()

    @app.post("/api/mcp", dependencies=api)
    def upsert_mcp_server(body: SaveMcpServer):
        try:
            return runtime.save_mcp(body.id, body.model_dump(by_alias=True, exclude={"id"}))
        except McpStoreError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/mcp/test", dependencies=api)
    def test_mcp_draft(body: TestMcpServer):
        try:
            return runtime.test_mcp(data=body.model_dump())
        except McpStoreError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/mcp/{sid}/test", dependencies=api)
    def test_saved_mcp(sid: str):
        try:
            return runtime.test_mcp(sid=sid)
        except KeyError as e:
            raise HTTPException(404, str(e))
        except McpStoreError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/mcp/{sid}", dependencies=api)
    def remove_mcp_server(sid: str):
        try:
            runtime.delete_mcp(sid)
        except KeyError as e:
            raise HTTPException(404, str(e))
        return {"removed": True}

    # Projects: folders of code with a place in the brain (see projects.py). Each is also a recipe.
    @app.get("/api/projects", dependencies=api)
    def projects():
        return runtime.project_list()

    @app.post("/api/projects", dependencies=api)
    def add_project(body: NewProject):
        try:
            return runtime.add_project(body.name, body.folder or None, body.git_url or None, body.machine or None)
        except ProjectError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/projects/browse", dependencies=api)
    def browse_folders(path: str | None = None, machine: str | None = None):
        try:
            return runtime.projects.browse(path, machine or None)
        except ProjectError as e:
            raise HTTPException(400, str(e))

    # Connected machines (see connectors.py). The user gets a one-time code here and removes machines;
    # the connector itself talks to the three routes below, with a token of its own, not the app's.
    @app.post("/api/connectors/code", dependencies=api)
    def connector_code():
        return connectors.new_code()

    @app.get("/api/connectors/requests", dependencies=api)
    def connector_requests():
        return connectors.pending_requests()

    @app.post("/api/connectors/requests/{rid}/approve", dependencies=api)
    def approve_connector_request(rid: str):
        try:
            return connectors.approve_request(rid)
        except KeyError as e:
            raise HTTPException(404, str(e))

    @app.post("/api/connectors/requests/{rid}/deny", dependencies=api)
    def deny_connector_request(rid: str):
        try:
            connectors.deny_request(rid)
        except KeyError as e:
            raise HTTPException(404, str(e))
        return {"denied": True}

    CONNECTOR_BINARIES = (
        ("linux", "Linux", "sumiq-brain-connector-linux"),
        ("macos", "macOS (Apple Silicon)", "sumiq-brain-connector-macos"),
        ("macos-intel", "macOS (Intel)", "sumiq-brain-connector-macos-intel"),
        ("windows", "Windows", "sumiq-brain-connector-windows.exe"),
    )

    def _downloads_dir() -> Path | None:
        raw = os.environ.get("BRAIN_DOWNLOADS_DIR")
        if raw:
            p = Path(raw).expanduser()
            return p if p.is_dir() else None
        default = Path(__file__).resolve().parents[2] / "dist"
        return default if default.is_dir() else None

    @app.get("/api/connectors/downloads", dependencies=api)
    def connector_downloads():
        ddir = _downloads_dir()
        conf = runtime.settings.extras.get("connector") or {}
        base = (str(conf.get("downloads_url") or "").rstrip("/") if isinstance(conf, dict) else "") \
            or "https://github.com/sumiq-dev/sumiq-brain/releases/latest/download"
        items = []
        for os_key, label, filename in CONNECTOR_BINARIES:
            local_file = (ddir / filename) if ddir else None
            is_local = bool(local_file and local_file.is_file())
            items.append({
                "os": os_key,
                "label": label,
                "filename": filename,
                "url": f"/api/connectors/download/{filename}" if is_local else f"{base}/{filename}",
                "local": is_local,
            })
        return {"items": items}

    @app.get("/api/connectors/download/{filename}", dependencies=api)
    def connector_download_file(filename: str):
        allowed = {fn for _, _, fn in CONNECTOR_BINARIES}
        ddir = _downloads_dir()
        if filename not in allowed or ddir is None or not (ddir / filename).is_file():
            raise HTTPException(404, "connector binary not bundled on this server")
        return FileResponse(ddir / filename, filename=filename, media_type="application/octet-stream")

    @app.delete("/api/connectors/{cid}", dependencies=api)
    def remove_connector(cid: str):
        try:
            connectors.remove(cid)
        except KeyError as e:
            raise HTTPException(404, str(e))
        return {"removed": True}

    def speaks(version: int) -> None:
        if version != CONNECTOR_VERSION:
            raise HTTPException(426, "the connector and the app are different versions: update the older one")

    def connector(request: Request) -> str:
        cid = connectors.authenticate(request.headers.get("Authorization", "").removeprefix("Bearer "))
        if cid is None:
            raise HTTPException(401, "this machine is not paired with the app")
        return cid

    @app.post("/api/connector/pair")
    def connector_pair(body: Pairing):
        speaks(body.version)
        try:
            return connectors.pair(body.code, body.name, body.system)
        except ConnectorError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/connector/request")
    def connector_request(body: PairRequest):
        speaks(body.version)
        try:
            return connectors.request_pair(body.name, body.system)
        except ConnectorError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/connector/claim")
    def connector_claim(body: PairClaim):
        try:
            return connectors.claim_request(body.request_id, body.secret)
        except ConnectorError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/connector/poll")
    def connector_poll(body: Poll, cid: str = Depends(connector)):
        speaks(body.version)
        wait = POLL_SECONDS if body.wait is None else max(0.0, min(body.wait, POLL_SECONDS))
        return {"jobs": connectors.poll(cid, body.machine, wait)}

    @app.post("/api/connector/output")
    def connector_output(body: JobOutput, cid: str = Depends(connector)):
        connectors.output(cid, body.id, body.chunk)
        return {"ok": True}

    @app.post("/api/connector/result")
    def connector_result(body: JobResult, cid: str = Depends(connector)):
        connectors.result(cid, body.id, body.ok, body.value)
        return {"ok": True}

    @app.delete("/api/projects/{pid}", dependencies=api)
    def remove_project(pid: str):
        try:
            runtime.remove_project(pid)
        except KeyError as e:
            raise HTTPException(404, str(e))
        return {"removed": True}

    @app.post("/api/projects/{pid}/map", dependencies=api)
    def map_project(pid: str):
        try:
            return runtime.map_project(pid)
        except KeyError as e:
            raise HTTPException(404, str(e))
        except (ProjectError, options.OptionsError, RuntimeError) as e:
            raise HTTPException(400, str(e))

    @app.get("/api/projects/{pid}/changes", dependencies=api)
    def project_changes(pid: str):
        try:
            return runtime.projects.changes(pid)
        except KeyError as e:
            raise HTTPException(404, str(e))
        except ProjectError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/projects/{pid}/diff", dependencies=api)
    def project_diff(pid: str, path: str):
        try:
            return {"diff": runtime.projects.diff(pid, path)}
        except KeyError as e:
            raise HTTPException(404, str(e))
        except ProjectError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/projects/{pid}/revert", dependencies=api)
    def project_revert(pid: str, body: RepoRevert):
        try:
            return runtime.projects.revert(pid, body.path)
        except KeyError as e:
            raise HTTPException(404, str(e))
        except ProjectError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/projects/{pid}/commit", dependencies=api)
    def project_commit(pid: str, body: RepoCommit):
        try:
            return runtime.commit_project(pid, body.message, body.paths)
        except KeyError as e:
            raise HTTPException(404, str(e))
        except ProjectError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/projects/{pid}/push", dependencies=api)
    def project_push(pid: str, body: RepoPush | None = None):
        try:
            return runtime.push_project(pid, body.remote if body else "origin", body.branch if body else None)
        except KeyError as e:
            raise HTTPException(404, str(e))
        except ProjectError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/providers", dependencies=api)
    def providers():
        chat = runtime.settings.agents.get("chat") or runtime.settings.agents.get("default") or {}
        out = []
        for p in runtime.settings.providers.values():
            account = runtime.accounts.status({"claude_code": "claude", "codex": "codex", "antigravity": "antigravity"}[p.kind]) \
                if p.kind in ("claude_code", "codex", "antigravity") else None
            out.append(options.provider_info(p, chat.get("model") if chat.get("provider") == p.name else None,
                                             account))
        return out

    # Sign in to the subscription CLIs (their own flows; see accounts.py)
    @app.get("/api/accounts", dependencies=api)
    def accounts():
        return runtime.accounts.all()

    def account_call(fn, *args):
        try:
            return fn(*args)
        except AccountError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/accounts/{kind}/login", dependencies=api)
    def start_login(kind: str):
        return account_call(runtime.accounts.start_login, kind).public()

    @app.get("/api/accounts/logins/{lid}", dependencies=api)
    def login_state(lid: str):
        return account_call(runtime.accounts.get, lid).public()

    @app.post("/api/accounts/logins/{lid}/code", dependencies=api)
    def login_code(lid: str, body: LoginCode):
        return account_call(runtime.accounts.submit_code, lid, body.code).public()

    @app.delete("/api/accounts/logins/{lid}", dependencies=api)
    def cancel_login(lid: str):
        return account_call(runtime.accounts.cancel, lid).public()

    @app.post("/api/accounts/{kind}/logout", dependencies=api)
    def logout(kind: str):
        return account_call(runtime.accounts.logout, kind)

    # The brain itself, read-only, for the graph view
    @app.get("/api/graph", dependencies=api)
    def brain_graph():
        return graph.build_graph(runtime.vault)

    @app.get("/api/notes/{path:path}", dependencies=api)
    def note(path: str):
        try:
            return graph.read_note(runtime.vault, path)
        except VaultError as e:
            raise HTTPException(404, str(e))

    @app.get("/api/threads", dependencies=api)
    def threads():
        return runtime.store.threads()

    @app.post("/api/threads", dependencies=api)
    def new_thread(body: NewThread):
        try:
            t = runtime.new_thread(body.recipe, body.options)
        except KeyError as e:
            raise HTTPException(404, str(e))
        except options.OptionsError as e:
            raise HTTPException(400, str(e))
        return {**{k: v for k, v in t.items() if k != "state"}, "options": runtime.thread_options(t)}

    @app.get("/api/threads/{tid}", dependencies=api)
    def thread(tid: str):
        t = runtime.store.thread(tid)
        if t is None:
            raise HTTPException(404, "unknown thread")
        active = runtime._active.get(tid)
        try:
            opts = runtime.thread_options(t)
        except KeyError:  # the thread's recipe was deleted
            opts = None
        return {**{k: v for k, v in t.items() if k != "state"}, "items": runtime.store.items(tid),
                "active_run": active, "options": opts, "saved": runtime.saved(t)}

    # Saving a conversation into the brain: the transcript at once, the filing into notes in the background.
    @app.post("/api/threads/{tid}/save", dependencies=api)
    def save_thread(tid: str):
        try:
            return runtime.save_thread(tid)
        except KeyError as e:
            raise HTTPException(404, str(e))
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        except (ValueError, VaultError) as e:
            raise HTTPException(400, str(e))

    # Saving without the button (see Runtime.leave): the UI reports when the user leaves a conversation.
    @app.post("/api/threads/{tid}/leave", dependencies=api)
    def leave_thread(tid: str):
        try:
            return runtime.leave(tid)
        except KeyError as e:
            raise HTTPException(404, str(e))
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        except (ValueError, VaultError) as e:
            raise HTTPException(400, str(e))

    @app.post("/api/threads/{tid}/save/decline", dependencies=api)
    def decline_save(tid: str):
        try:
            runtime.decline_save(tid)
        except KeyError as e:
            raise HTTPException(404, str(e))
        return {"ok": True}

    @app.get("/api/threads/{tid}/saved", dependencies=api)
    def saved_thread(tid: str):
        t = runtime.store.thread(tid)
        if t is None:
            raise HTTPException(404, "unknown thread")
        return runtime.saved(t)

    # Looking over what the librarian filed, and taking it back (see review.py).
    def filing_call(fn, *args):
        try:
            return fn(*args)
        except KeyError as e:
            raise HTTPException(404, str(e))
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        except VaultError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/threads/{tid}/filing", dependencies=api)
    def filing(tid: str):
        return filing_call(runtime.filing, tid)

    @app.get("/api/threads/{tid}/filing/diff", dependencies=api)
    def filing_diff(tid: str, path: str):
        return {"diff": filing_call(runtime.filing_diff, tid, path)}

    @app.post("/api/threads/{tid}/filing/undo", dependencies=api)
    def undo_filing(tid: str, body: UndoFiling | None = None):
        return filing_call(runtime.undo_filing, tid, body.path if body else None)

    # The gardener: what its runs found and changed, starting one, taking one back (see gardener.py).
    @app.get("/api/gardener", dependencies=api)
    def gardener():
        reports = runtime.gardener.reports()
        for report in reports[:5]:  # the list of changes is read from the vault's history: recent runs only
            report["changes"] = runtime.gardener.changes(report["run"]) if report["changed"] else []
        return {"running": runtime.gardener.running, "every_hours": runtime.gardener_hours,
                "allow_merges": allow_merges(runtime.settings), "reports": reports,
                "misses": misses.summary(runtime.vault)}

    # The miss log: notes agents reached only through search (see misses.py). Forgetting one is the
    # user saying "seen it".
    @app.post("/api/misses/forget", dependencies=api)
    def forget_misses(body: Forget):
        return {"forgotten": misses.dismiss(runtime.vault, body.note)}

    @app.post("/api/gardener/run", dependencies=api)
    def gardener_run(body: GardenerRun | None = None):
        if runtime.gardener.running:
            raise HTTPException(409, "the gardener is already running")
        merge_mode = body.merge if body is not None else None

        def run():
            try:
                runtime.gardener.run_once(merge_mode=merge_mode)
            except RuntimeError:
                pass  # another run got there first

        threading.Thread(target=run, daemon=True, name="gardener-run").start()
        return {"running": True}

    # Platform settings (non-secret preferences persisted in config.yaml) & bulk import.
    @app.get("/api/settings", dependencies=api)
    def get_settings():
        return runtime.get_settings()

    @app.patch("/api/settings", dependencies=api)
    def patch_settings(body: dict):
        try:
            return runtime.update_settings(body)
        except (SettingsError, ValueError) as e:
            raise HTTPException(400, str(e))

    @app.get("/api/import/batches", dependencies=api)
    def import_batches():
        return runtime.bulk_batches()

    @app.post("/api/import/plan", dependencies=api)
    def import_plan(body: BulkPlan):
        try:
            return runtime.bulk_plan(body.source)
        except (ValueError, FileNotFoundError) as e:
            raise HTTPException(400, str(e))

    @app.post("/api/import/run", dependencies=api)
    def import_run(body: BulkRun):
        try:
            return runtime.bulk_run(body.batch_id, body.extract_only, body.limit, body.max_cost_usd)
        except FileNotFoundError as e:
            raise HTTPException(404, str(e))
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/gardener/{run}/diff", dependencies=api)
    def gardener_diff(run: str, path: str):
        return {"diff": filing_call(runtime.gardener.diff, run, path)}

    @app.post("/api/gardener/{run}/undo", dependencies=api)
    def gardener_undo(run: str):
        return filing_call(runtime.gardener.undo, run)

    @app.patch("/api/threads/{tid}", dependencies=api)
    def update_thread(tid: str, body: dict):
        try:
            return {"options": runtime.set_options(tid, body.get("options") or {})}
        except KeyError as e:
            raise HTTPException(404, str(e))
        except options.OptionsError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/threads/{tid}", dependencies=api)
    def delete_thread(tid: str):
        if tid in runtime._active:
            raise HTTPException(409, "conversation is still answering")
        runtime.delete_thread(tid)
        return {"ok": True}

    # Files for a message: uploaded first (the raw file as the request body), then sent by id.
    @app.post("/api/uploads", dependencies=api)
    async def upload(request: Request, name: str):
        if int(request.headers.get("content-length") or 0) > MAX_BYTES:
            raise HTTPException(413, f"the file is larger than {MAX_BYTES // 1_000_000} MB")
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_BYTES:
                raise HTTPException(413, f"the file is larger than {MAX_BYTES // 1_000_000} MB")
        try:
            return public(await asyncio.to_thread(runtime.attachments.add, name, bytes(data)))
        except AttachmentError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/uploads/{aid}/image", dependencies=api)
    def upload_image(aid: str):
        """An attached image, for the chat to show. Only images: other files are never sent back."""
        try:
            meta = runtime.attachments.get(aid)
        except AttachmentError as e:
            raise HTTPException(404, str(e))
        if meta["kind"] != "image":
            raise HTTPException(404, "not an image")
        return FileResponse(runtime.attachments.path(meta), media_type=meta["mime"],
                            headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/uploads/{aid}/audio", dependencies=api)
    def upload_audio(aid: str):
        """An attached audio clip, for inline playback in the chat."""
        try:
            meta = runtime.attachments.get(aid)
        except AttachmentError as e:
            raise HTTPException(404, str(e))
        if meta["kind"] != "audio":
            raise HTTPException(404, "not an audio clip")
        return FileResponse(runtime.attachments.path(meta), media_type=meta["mime"],
                            headers={"Cache-Control": "private, max-age=86400"})

    @app.delete("/api/uploads/{aid}", dependencies=api)
    def delete_upload(aid: str):
        """Drop a file that was uploaded but not sent. Files of sent messages go with their conversation."""
        try:
            runtime.attachments.get(aid)
        except AttachmentError as e:
            raise HTTPException(404, str(e))
        if any(aid in (runtime.store.thread(t["id"]) or {}).get("state", {}).get("attachments", {})
               for t in runtime.store.threads()):
            raise HTTPException(409, "this file belongs to a conversation")
        runtime.attachments.remove(aid)
        return {"ok": True}

    @app.post("/api/threads/{tid}/messages", dependencies=api)
    def send(tid: str, body: NewMessage):
        if not body.text.strip() and not body.attachments:
            raise HTTPException(400, "empty message")
        try:
            run = runtime.start(tid, body.text, body.attachments)
        except AttachmentError as e:
            raise HTTPException(400, str(e))
        except KeyError as e:
            raise HTTPException(404, str(e))
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        return {"run_id": run.id}

    @app.get("/api/runs/{rid}/events", dependencies=api)
    async def events(rid: str, request: Request, after: int = 0):
        run = runtime.runs.get(rid)
        if run is None:
            raise HTTPException(404, "unknown run")
        if request.headers.get("last-event-id", "").isdigit():
            after = int(request.headers["last-event-id"]) + 1

        async def stream():
            nonlocal after
            while not await request.is_disconnected():
                batch = await asyncio.to_thread(run.wait, after, 15.0)
                if not batch:
                    if run.done:
                        return
                    yield ": keep-alive\n\n"
                    continue
                for e in batch:
                    yield f"id: {e['seq']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"
                    after = e["seq"] + 1
                if run.done and after >= len(run.events):
                    return

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/runs/{rid}/cancel", dependencies=api)
    def cancel(rid: str):
        return {"cancelled": runtime.cancel(rid)}

    @app.get("/api/approvals", dependencies=api)
    def approvals():
        return runtime.broker.pending()

    @app.post("/api/approvals/{aid}", dependencies=api)
    def decide(aid: str, body: Decision):
        if not runtime.broker.resolve(aid, body.approved, body.remember):
            raise HTTPException(404, "no such pending approval")
        return {"ok": True}

    if web_dir is not None:  # the web UI: a static export, served last so /api wins
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")
    return app


def harness_token() -> str | None:
    return os.environ.get("BRAIN_HARNESS_TOKEN") or os.environ.get("BRAIN_TOKEN") or None


def serve(runtime: Runtime, host: str = "127.0.0.1", port: int = 8780) -> None:
    import uvicorn

    is_loopback = host in ("127.0.0.1", "localhost", "::1")
    no_auth = is_loopback and os.environ.get("BRAIN_HARNESS_NO_AUTH", "").lower() in ("1", "true", "yes")
    token = None if no_auth else harness_token()
    if token is None and not is_loopback:
        raise SystemExit("refusing to serve the harness without a token: set BRAIN_TOKEN "
                         "(in Docker: in .env, or start with ./docker/up.sh to load it from KeePassXC)")
    web = default_web_dir()
    runtime.start_autosave()
    runtime.gardener.start_schedule(runtime.gardener_hours)
    print(f"harness{' and web UI' if web else ''} on http://{host}:{port}", file=sys.stderr, flush=True)
    uvicorn.run(create_app(runtime, token, web), host=host, port=port, log_level="warning",
                server_header=False)
