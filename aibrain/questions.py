"""The question runner: does navigating the indexes lead to the right notes? (docs/DESIGN.md §12, stage 3)

A file lists questions about the brain, each with the note that answers it. Every question is put to
the navigator, the same read-only agent as `brain ask`, and the read tools write down each step it
takes. A question passes when the agent reached the right note by navigating (through indexes and
links, not because a search turned it up) within a number of reads, six unless told otherwise.

The questions are yours: they only measure something when they are about your own notes. They live
in the vault at .brain/questions.yaml, so they are versioned with it. What each run came to is kept in
.brain/cache/questions.jsonl, to compare runs.
"""

from __future__ import annotations

import datetime as dt
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable

import yaml

from .agents import run_agent
from .settings import Settings
from .vault import Vault, VaultError

FILE = ".brain/questions.yaml"
MAX_READS = 6
JOB = "questions"  # a run under a job is left out of the miss log: asking the same again would inflate it

EXAMPLE = """\
# Questions that measure whether the brain can be navigated. Each names the note that answers it
# (by name or path). With several notes, reaching any one of them counts.
# Run them with: brain questions --vault <vault>

- question: When does hard pity kick in?
  note: gacha-pity

- question: Who advises us on pricing, and what did we agree in the last call?
  notes: [jonas-weber, 2026-11-18-pricing-call]
"""

OUTCOMES = {
    "navigated": "found by navigating",
    "too-many-reads": "found by navigating, but in too many reads",
    "searched": "found only by search",
    "not-found": "not found",
    "failed": "the agent did not finish",
}


class QuestionsError(ValueError):
    pass


@dataclass
class Question:
    text: str
    notes: list[str]  # vault paths; reaching any of them counts


def load(vault: Vault, path: Path | None = None) -> list[Question]:
    path = path or vault.root / FILE
    if not path.is_file():
        raise QuestionsError(f"no questions at {path}. Write some (see `brain questions --example`): "
                             "a list of questions, each with the note that answers it.")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise QuestionsError(f"{path} is not valid YAML: {e}")
    if not isinstance(data, list) or not data:
        raise QuestionsError(f"{path} must be a list of questions")
    questions = []
    for n, item in enumerate(data, 1):
        if not isinstance(item, dict) or not str(item.get("question") or "").strip():
            raise QuestionsError(f"question {n}: needs a `question`")
        names = item.get("notes") if "notes" in item else item.get("note")
        names = [names] if isinstance(names, str) else names
        if not isinstance(names, list) or not names or not all(isinstance(x, str) and x.strip() for x in names):
            raise QuestionsError(f"question {n}: needs a `note` (or `notes`) that answers it")
        unknown = set(item) - {"question", "note", "notes"}
        if unknown:
            raise QuestionsError(f"question {n}: unknown field(s) {', '.join(sorted(unknown))}")
        notes = []
        for name in names:
            try:
                notes.append(vault.resolve(name.strip()))
            except VaultError:
                raise QuestionsError(f"question {n}: there is no note '{name}' in the brain")
        questions.append(Question(str(item["question"]).strip(), notes))
    return questions


def _cited(answer: str, note: str) -> bool:
    path = PurePosixPath(note)
    name = path.parent.name if path.stem == "index" else path.stem
    answer = answer.lower()
    return f"[[{name.lower()}" in answer or f"[[{note[:-3].lower()}" in answer


def judge(question: Question, steps: list[dict], answer: str, max_reads: int = MAX_READS) -> dict:
    """What the steps of one run came to. `reads` counts the indexes and notes opened until the right
    note was reached (all of them when it never was)."""
    wanted = set(question.notes)
    reads = searches = 0
    opened: list[str] = []
    reached = None   # (reads, by_search): the right note was opened
    shown = None     # reads: a summary of the right note was in front of the agent (an index entry, a link)
    hit = False      # a search listed the right note
    for step in steps:
        if "search" in step:
            searches += 1
            hit = hit or bool(wanted & set(step.get("hits") or []))
        elif "open" in step:
            reads += 1
            opened.append(step["open"])
            if step["open"] in wanted and reached is None:
                reached = (reads, bool(step.get("by_search")))
            if shown is None and wanted & set(step.get("shows") or []):
                shown = reads
        elif "shown" in step and shown is None and wanted & set(step["shown"]):
            shown = reads
    cited = any(_cited(answer, note) for note in wanted)
    if reached and not reached[1]:
        outcome, needed = "navigated", reached[0]
    elif reached:
        outcome, needed = "searched", reached[0]
    elif shown is not None and cited:  # answered from the one-line summary, without opening the note
        outcome, needed = "navigated", shown
    elif hit and cited:
        outcome, needed = "searched", reads
    else:
        outcome, needed = "not-found", reads
    if outcome == "navigated" and needed > max_reads:
        outcome = "too-many-reads"
    return {"outcome": outcome, "reads": needed, "all_reads": reads, "searches": searches, "opened": opened}


def _steps(trace: Path) -> list[dict]:
    try:
        lines = trace.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    steps = []
    for line in lines:
        try:
            step = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(step, dict):
            steps.append(step)
    return steps


def run(vault: Vault, settings: Settings, questions: list[Question], provider: str | None = None,
        model: str | None = None, max_reads: int = MAX_READS,
        progress: Callable[[int, dict], None] | None = None) -> dict:
    """Put every question to the navigator. Returns the report (also kept for `previous`). A provider
    that can't be reached at all raises (EngineError): nothing would be measured."""
    started = dt.datetime.now().astimezone()
    rows, usage, used = [], {}, ""
    with tempfile.TemporaryDirectory(prefix="brain-questions-") as tmp:
        for n, question in enumerate(questions, 1):
            trace = Path(tmp) / f"{n}.jsonl"
            result = run_agent("navigator", question.text, vault, settings, provider, model, job=JOB, trace=trace)
            row = {"question": question.text, "notes": question.notes,
                   **judge(question, _steps(trace), result.text or "", max_reads)}
            if result.status != "done":
                row["outcome"] = "failed"
                row["status"] = result.status
            for key, value in result.usage.items():
                if isinstance(value, (int, float)):
                    usage[key] = usage.get(key, 0) + value
            used = "/".join(x for x in (result.provider, result.model) if x) or used
            rows.append(row)
            if progress:
                progress(n, row)
    report = {"started": started.isoformat(timespec="seconds"), "model": used, "max_reads": max_reads,
              "total": len(rows), "passed": sum(1 for r in rows if r["outcome"] == "navigated"),
              "outcomes": {o: sum(1 for r in rows if r["outcome"] == o) for o in OUTCOMES},
              "usage": usage, "rows": rows}
    try:
        log = vault.root / ".brain" / "cache" / "questions.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(report, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return report


def previous(vault: Vault) -> list[dict]:
    """Earlier runs, oldest first."""
    try:
        lines = (vault.root / ".brain" / "cache" / "questions.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    runs = []
    for line in lines:
        try:
            runs.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return [r for r in runs if isinstance(r, dict) and "passed" in r]
