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

from . import misses, review
from .agents import run_agent
from .engines import EngineError
from .privacy import is_local_only
from .settings import Settings, SettingsError
from .vault import INDEX, Vault, VaultError

ACTOR = "agent:gardener"
AGENT_KINDS = ("oversized-index", "broken-link", "long-summary", "root-note",
               "search-miss", "tiny-folder", "possible-duplicate", "possible-contradiction")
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
        raise SettingsError("gardener: must be a mapping (every_hours, allow_merges)")
    try:
        return max(0.0, float(conf.get("every_hours", EVERY_HOURS)))
    except (TypeError, ValueError):
        raise SettingsError("gardener.every_hours must be a number")


def allow_merges(settings: Settings) -> bool:
    """Whether the gardener may merge duplicates, consolidate tiny folders, and resolve contradictions
    automatically (`gardener.allow_merges: true`, default false so duplicates are only proposed)."""
    conf = settings.extras.get("gardener") or {}
    return bool(conf.get("allow_merges", False)) if isinstance(conf, dict) else False


def _log(msg: str) -> None:
    print(f"[gardener] {msg}", file=sys.stderr, flush=True)


def _key(issue: dict) -> str:
    return f"{issue['kind']}|{issue['path']}|{issue['message']}"


def possible_duplicates(vault: Vault) -> list[dict]:
    """Notes that carry the same title (whatever the case, punctuation and word order): likely the same
    subject written down twice. Listed as proposals (or merged when gardener.allow_merges is true)."""
    groups: dict[str, list[str]] = {}
    for e in vault.entries():
        if e.error or PurePosixPath(e.path).name == INDEX:
            continue
        if e.meta.get("type") in ("index", "source", "conversation", "journal"):
            continue
        if e.meta.get("status") == "outdated":
            continue
        words = sorted(re.findall(r"[a-z0-9]+", e.title.lower()))
        if words:
            groups.setdefault(" ".join(words), []).append(e.path)
    return [{"kind": "possible-duplicate", "notes": sorted(paths),
             "message": f"{len(paths)} notes are titled \"{vault.entry(sorted(paths)[0]).title}\""}
            for _, paths in sorted(groups.items()) if len(paths) > 1]


def tiny_folders(vault: Vault) -> list[dict]:
    """Non-project, non-dated subfolders holding 0 or 1 notes and no child subfolders."""
    found = []
    for e in vault.entries():
        if e.error or PurePosixPath(e.path).name != INDEX:
            continue
        folder = vault.parent(e.path)
        parts = folder.split("/")
        if folder == "." or len(parts) < 2:
            continue
        # Never treat top-level project folders or dated archive folders as tiny folders
        if parts[0] in ("sources", "conversations", "journal", "inbox"):
            continue
        if parts[0] == "projects" and len(parts) == 2:
            continue
        abs_dir = vault.abs(folder)
        if not abs_dir.is_dir():
            continue
        children = [c for c in abs_dir.iterdir() if not c.name.startswith(".") and c.name != INDEX]
        subdirs = [c for c in children if c.is_dir()]
        notes = [c for c in children if c.is_file() and c.suffix == ".md"]
        if not subdirs and len(notes) <= 1:
            found.append({"kind": "tiny-folder", "path": folder,
                          "message": f"subfolder has only {len(notes)} note(s); consider moving it up and removing the folder"})
    return sorted(found, key=lambda i: i["path"])


def possible_contradictions(vault: Vault) -> list[dict]:
    """Pairs of current notes in the same folder with high tag/title overlap (different titles) that
    may supersede or contradict each other."""
    by_folder: dict[str, list] = {}
    for e in vault.entries():
        if e.error or PurePosixPath(e.path).name == INDEX:
            continue
        if e.meta.get("type") in ("index", "source", "conversation", "journal"):
            continue
        if e.meta.get("status") == "outdated":
            continue
        by_folder.setdefault(vault.parent(e.path), []).append(e)
    out = []
    for folder, items in sorted(by_folder.items()):
        if len(items) < 2 or folder.startswith(("sources/", "conversations/", "journal/")):
            continue
        for idx, a in enumerate(items):
            a_words = set(re.findall(r"[a-z0-9]{3,}", a.title.lower()))
            a_tags = {str(t).lower() for t in (a.meta.get("tags") or [])}
            for b in items[idx + 1:]:
                b_words = set(re.findall(r"[a-z0-9]{3,}", b.title.lower()))
                if not a_words or not b_words or a_words == b_words:
                    continue
                b_tags = {str(t).lower() for t in (b.meta.get("tags") or [])}
                word_overlap = len(a_words & b_words) / max(len(a_words | b_words), 1)
                tag_overlap = len(a_tags & b_tags) >= 2 if (a_tags and b_tags) else False
                if word_overlap >= 0.5 and (tag_overlap or len(a_words & b_words) >= 2):
                    notes = sorted([a.path, b.path])
                    out.append({
                        "kind": "possible-contradiction",
                        "path": notes[0],
                        "notes": notes,
                        "message": f"overlapping current notes {notes[0]} and {notes[1]}; check for contradictions or mark the older outdated",
                    })
    return out


def miss_issues(vault: Vault, limit: int = 10) -> list[dict]:
    """Navigated search misses: notes agents failed to find by navigating indexes."""
    out = []
    for row in misses.summary(vault):
        if row["navigated"] <= 0:
            continue
        queries = ", ".join(f'"{q}"' for q in row["queries"][:3])
        tried = ", ".join(row["tried"][:4])
        out.append({
            "kind": "search-miss",
            "path": row["note"],
            "message": f"reached {row['navigated']}x only by search ({queries}) after reading {tried}",
        })
        if len(out) >= limit:
            break
    return out


def _splittable(vault: Vault, index: str) -> bool:
    """Whether an oversized index has at least two children that can be grouped into subfolders."""
    folder = vault.abs(vault.parent(index))
    children = [c for c in folder.iterdir() if not c.name.startswith(".") and c.name != INDEX]
    return len(children) >= 2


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

    def survey(self, merge_mode: bool | None = None) -> dict:
        """What a run would start from, without changing anything: the problems, which of them the agent
        would be asked to fix, which are left alone (and why), and the proposals."""
        tries = self._state()["tries"]
        blocked = self._blocked_paths()
        can_merge = allow_merges(self.settings) if merge_mode is None else merge_mode
        with self.vault.lock:
            issues = list(self.vault.check())
            issues.extend(miss_issues(self.vault))
            dups = possible_duplicates(self.vault)
            contras = possible_contradictions(self.vault)
            if can_merge:
                issues.extend(tiny_folders(self.vault))
                for d in dups:
                    issues.append({"kind": "possible-duplicate", "path": d["notes"][0],
                                   "message": f"{d['message']} ({', '.join(d['notes'])})"})
                issues.extend(contras)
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
                    reason = "too few entries to split"
                elif tries.get(_key(issue), 0) >= MAX_TRIES:
                    reason = "tried before without success, or you took the fix back"
                (left if reason else work).append({**issue, **({"reason": reason} if reason else {})})
            proposals = [] if can_merge else dups
            return {"issues": issues, "stale": sum(1 for i in issues if i["kind"] == "stale-index"),
                    "work": work[:MAX_ISSUES], "left": left + work[MAX_ISSUES:],
                    "proposals": proposals}

    def run_once(self, merge_mode: bool | None = None) -> dict:
        """One gardening run. Returns its report (also kept for `reports`)."""
        if not self._running.acquire(blocking=False):
            raise RuntimeError("the gardener is already running")
        try:
            return self._run(merge_mode=merge_mode)
        finally:
            self._running.release()

    def _run(self, merge_mode: bool | None = None) -> dict:
        started = dt.datetime.now().astimezone()
        run = started.strftime("%Y-%m-%d-%H%M%S")
        before = self.survey(merge_mode=merge_mode)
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
                # Dismiss a search-miss only when the gardener actually edited that note or added a link to it.
                changes_made = review.job_changes(self.vault, ACTOR, job(run)) or []
                if changes_made and not report["detail"].startswith("failed: "):
                    changed_paths = {c["path"] for c in changes_made}
                    with self.vault.lock:
                        for issue in before["work"]:
                            if issue["kind"] != "search-miss":
                                continue
                            target = issue["path"]
                            if target in changed_paths or any(
                                target in {p for _, p in self.vault.outgoing(cp) if p}
                                for cp in changed_paths if self.vault.abs(cp).is_file()
                            ):
                                misses.dismiss(self.vault, target)
            after = self.survey(merge_mode=merge_mode)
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
