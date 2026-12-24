"""The gardener: keeps the vault easy to navigate as it grows (docs/DESIGN.md §8.3).

A run starts from what `Vault.check` finds. Code does what needs no judgment (indexes that are out of
date are regenerated). An agent does what does: it groups the notes of an index that got too long into
subfolders, repairs links that lead nowhere, shortens summaries that are too long. It reorganizes and
never authors: no new notes, nothing deleted, nothing merged. Notes that look like the same subject are
only listed as proposals for the user.

A tidy vault costs nothing: without problems no model is called. A problem the agent couldn't fix twice
is left alone afterwards, so it isn't paid for every night.

Every change of a run carries "[gardening <run>]" in its commit message, so a run can be looked over
and taken back like a filing (review.py). What the runs found is kept in .brain/cache/gardener.json,
outside the vault's history.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
import threading
import traceback
from pathlib import PurePosixPath
from typing import Callable

from . import review
from .agents import run_agent
from .engines import EngineError
from .privacy import is_local_only
from .settings import Settings, SettingsError
from .vault import INDEX, Vault, VaultError

ACTOR = "agent:gardener"
AGENT_KINDS = ("oversized-index", "broken-link", "long-summary", "root-note")  # what the agent is asked to fix
MAX_TRIES = 2          # runs that may try the same problem
MAX_ISSUES = 40        # problems handed to the agent in one run
KEPT_REPORTS = 20
EVERY_HOURS = 24.0


def job(run: str) -> str:
    return f"gardening {run}"


def schedule_hours(settings: Settings) -> float:
    """How often the gardener runs by itself (`gardener.every_hours` in the settings; 0 switches it off)."""
    conf = settings.extras.get("gardener") or {}
    if not isinstance(conf, dict):
        raise SettingsError("gardener: must be a mapping (every_hours)")
    try:
        return max(0.0, float(conf.get("every_hours", EVERY_HOURS)))
    except (TypeError, ValueError):
        raise SettingsError("gardener.every_hours must be a number")


def _log(msg: str) -> None:
    print(f"[gardener] {msg}", file=sys.stderr, flush=True)


def _key(issue: dict) -> str:
    return f"{issue['kind']}|{issue['path']}|{issue['message']}"


def possible_duplicates(vault: Vault) -> list[dict]:
    """Notes that carry the same title (whatever the case, punctuation and word order): likely the same
    subject written down twice. Listed for the user; whether to merge them is theirs to decide."""
    groups: dict[str, list[str]] = {}
    for e in vault.entries():
        if e.error or PurePosixPath(e.path).name == INDEX:
            continue
        if e.meta.get("type") in ("index", "source", "conversation", "journal"):
            continue
        words = sorted(re.findall(r"[a-z0-9]+", e.title.lower()))
        if words:
            groups.setdefault(" ".join(words), []).append(e.path)
    return [{"kind": "possible-duplicate", "notes": sorted(paths),
             "message": f"{len(paths)} notes are titled \"{vault.entry(sorted(paths)[0]).title}\""}
            for _, paths in sorted(groups.items()) if len(paths) > 1]


def _splittable(vault: Vault, index: str) -> bool:
    """Whether an oversized index can be brought under the limit by moving notes into subfolders.
    Subfolders and source/conversation folders can't be moved (yet), so only plain notes count."""
    folder = vault.abs(vault.parent(index))
    fixed = sum(1 for child in folder.iterdir() if child.is_dir() and not child.name.startswith("."))
    notes = sum(1 for child in folder.iterdir()
                if child.is_file() and child.suffix == ".md" and child.name != INDEX)
    return notes >= 2 and fixed < vault.config.limits.index_max_entries


TASK = """\
The vault's check found these problems. Fix each one as your instructions say, then reply with a short
report: what you fixed, and what you left and why.

{issues}

Current structure of the brain (folders and their summaries):
{outline}"""


class Gardener:
    def __init__(self, vault: Vault, settings: Settings, provider: str | None = None, model: str | None = None,
                 log: Callable[[str], None] = _log):
        self.vault = vault
        self.settings = settings
        self.provider = provider
        self.model = model
        self.log = log
        self._running = threading.Lock()
        self._state_file = vault.root / ".brain" / "cache" / "gardener.json"

    # ------------------------------------------------------------------- state

    def _state(self) -> dict:
        try:
            state = json.loads(self._state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            state = {}
        return {"reports": state.get("reports") or [], "tries": state.get("tries") or {}}

    def _save(self, state: dict) -> None:
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._state_file.with_name(self._state_file.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self._state_file)

    def reports(self) -> list[dict]:
        """What the last runs found and did, newest first."""
        return self._state()["reports"]

    @property
    def running(self) -> bool:
        return self._running.locked()

    # --------------------------------------------------------------------- run

    def _blocked_paths(self) -> list[str]:
        """Paths the gardener's configured provider may not see (non-empty for cloud providers)."""
        try:
            spec = self.settings.agent("gardener", self.provider, self.model)
            return [] if spec.provider.is_local() else self.settings.local_only_paths
        except SettingsError:
            return self.settings.local_only_paths

    def survey(self) -> dict:
        """What a run would start from, without changing anything: the problems, which of them the agent
        would be asked to fix, which are left alone (and why), and the proposals."""
        tries = self._state()["tries"]
        blocked = self._blocked_paths()
        with self.vault.lock:
            issues = self.vault.check()
            work, left = [], []
            for issue in issues:
                if issue["kind"] == "stale-index":
                    continue  # regenerated by code
                reason = ""
                if issue["kind"] not in AGENT_KINDS:
                    reason = "needs a person"
                elif blocked and is_local_only(issue["path"], blocked):
                    reason = "restricted to local models (privacy.local_only_paths)"
                elif issue["kind"] == "oversized-index" and not _splittable(self.vault, issue["path"]):
                    reason = "its entries are folders, which can't be moved yet"
                elif tries.get(_key(issue), 0) >= MAX_TRIES:
                    reason = "tried before without success, or you took the fix back"
                (left if reason else work).append({**issue, **({"reason": reason} if reason else {})})
            return {"issues": issues, "stale": sum(1 for i in issues if i["kind"] == "stale-index"),
                    "work": work[:MAX_ISSUES], "left": left + work[MAX_ISSUES:],
                    "proposals": possible_duplicates(self.vault)}

    def run_once(self) -> dict:
        """One gardening run. Returns its report (also kept for `reports`)."""
        if not self._running.acquire(blocking=False):
            raise RuntimeError("the gardener is already running")
        try:
            return self._run()
        finally:
            self._running.release()

    def _run(self) -> dict:
        started = dt.datetime.now().astimezone()
        run = started.strftime("%Y-%m-%d-%H%M%S")
        before = self.survey()
        report = {"run": run, "started": started.isoformat(timespec="seconds"), "status": "tidy",
                  "found": len(before["issues"]), "fixed": 0, "left": before["left"],
                  "proposals": before["proposals"], "detail": "", "changed": False, "undone": False}
        state = self._state()
        if before["stale"] or before["work"]:
            self.log(f"run {run}: {before['stale']} stale index(es), {len(before['work'])} problem(s) to fix")
            with self.vault.lock, self.vault.transaction(ACTOR, f"start {job(run)}"):
                self.vault.append_log("gardener", {"run": run, "found": len(before["issues"])})
            if before["stale"]:
                with self.vault.lock, self.vault.transaction(ACTOR, f"refresh indexes [{job(run)}]"):
                    self.vault.refresh_all()
            if before["work"]:
                for issue in before["work"]:
                    state["tries"][_key(issue)] = state["tries"].get(_key(issue), 0) + 1
                report["detail"] = self._tend(run, before["work"])
            after = self.survey()
            open_keys = {_key(i) for i in after["issues"]}
            report["fixed"] = sum(1 for i in before["issues"] if _key(i) not in open_keys)
            still = [i for i in after["work"] + after["left"] if i["kind"] in AGENT_KINDS]
            report.update(left=after["left"] + after["work"], proposals=after["proposals"],
                          status="failed" if report["detail"].startswith("failed: ") else "partly" if still else "fixed",
                          changed=bool(review.job_changes(self.vault, ACTOR, job(run))))
            state["tries"] = {k: n for k, n in state["tries"].items() if k in open_keys}  # solved: forgotten
            self.log(f"run {run}: {report['status']}, {report['fixed']} fixed, {len(report['left'])} left")
        state["reports"] = ([report] + state["reports"])[:KEPT_REPORTS]
        self._save(state)
        return report

    def _tend(self, run: str, work: list[dict]) -> str:
        """Have the agent fix the problems. Returns what it reported, or "failed: <why>"."""
        issues = "\n".join(f"- [{i['kind']}] {i['path']}: {i['message']}" for i in work)
        blocked = self._blocked_paths()
        with self.vault.lock:
            prompt = TASK.format(issues=issues, outline=self.vault.outline(blocked_paths=blocked))
        try:
            result = run_agent("gardener", prompt, self.vault, self.settings, self.provider, self.model,
                               job=job(run))
        except (EngineError, SettingsError) as e:
            return f"failed: {e}"
        except Exception as e:
            traceback.print_exc()
            return f"failed: {type(e).__name__}: {e}"
        with self.vault.lock, self.vault.transaction(ACTOR, f"record usage [{job(run)}]"):
            self.vault.append_log("usage", {"run": run, "role": "gardener", "provider": result.provider,
                                            "model": result.model, "status": result.status,
                                            "turns": result.turns, **result.usage})
        return (result.text or "").strip()[:2000]

    # ---------------------------------------------------------- review and undo

    def _report(self, run: str) -> dict:
        for report in self.reports():
            if report["run"] == run:
                return report
        raise KeyError(f"unknown gardening run '{run}'")

    def changes(self, run: str) -> list[dict]:
        self._report(run)
        return review.job_changes(self.vault, ACTOR, job(run)) or []

    def diff(self, run: str, path: str) -> str:
        self._report(run)
        return review.job_diff(self.vault, ACTOR, job(run), path)

    def undo(self, run: str) -> dict:
        """Take a run back. What it tried to fix is then left alone by later runs."""
        if self._report(run)["undone"]:
            raise VaultError("this run was undone already")
        result = review.undo_job(self.vault, ACTOR, job(run))
        state = self._state()
        for report in state["reports"]:
            if report["run"] == run:
                report["undone"] = True
        for issue in self.survey()["issues"]:  # the problems are back: don't fix them the same way tomorrow
            if issue["kind"] in AGENT_KINDS:
                state["tries"][_key(issue)] = MAX_TRIES
        self._save(state)
        return result

    # ---------------------------------------------------------------- schedule

    def due(self, every_hours: float, now: dt.datetime | None = None) -> bool:
        if every_hours <= 0:
            return False
        reports = self.reports()
        if not reports:
            return True
        now = now or dt.datetime.now().astimezone()
        try:
            last = dt.datetime.fromisoformat(reports[0]["started"])
        except (KeyError, ValueError):
            return True
        return now - last >= dt.timedelta(hours=every_hours)

    def start_schedule(self, every_hours: float, poll: float = 300.0) -> threading.Event:
        """Run by itself every `every_hours`, counted from the last run (also one before a restart)."""
        stop = threading.Event()

        def loop():
            while not stop.wait(poll):
                try:
                    if self.due(every_hours) and not self.running:
                        self.run_once()
                except Exception:
                    self.log("error during gardening:\n" + traceback.format_exc())

        if every_hours > 0:
            threading.Thread(target=loop, daemon=True, name="gardener").start()
            self.log(f"tending the vault every {every_hours:g}h")
        return stop
