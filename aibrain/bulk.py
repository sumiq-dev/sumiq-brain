"""Bulk import with cost estimates and resumable batches (docs/DESIGN.md §8.1 & §13 Stage 5).

Scans a folder of files, deduplicates by sha256 against the vault and within the batch, prints a
token and USD cost estimate up front, and runs unattended with a persistent checkpoint file in
`.brain/cache/bulk-<batch_id>.json` so crashes, Ctrl-C, or provider outages resume cleanly.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Callable

from .extractors import AUDIO_EXTENSIONS, IMAGE_EXTENSIONS, TEXT_EXTENSIONS, VIDEO_EXTENSIONS
from .librarian import Librarian
from .settings import Settings
from .vault import Vault

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
             ".next", "dist", "build", ".brain"}
OFFICE_EXTENSIONS = {".pdf", ".docx", ".pptx", ".xlsx", ".html", ".htm"}

# Approximate USD per 1M tokens (input, output) for cost estimates. Local and subscription providers are $0.
MODEL_PRICES: list[tuple[str, tuple[float, float]]] = [
    ("haiku", (0.80, 4.00)),
    ("sonnet", (3.00, 15.00)),
    ("opus", (15.00, 75.00)),
    ("gpt-5", (2.50, 10.00)),
    ("gpt-4o-mini", (0.15, 0.60)),
    ("gpt-4o", (2.50, 10.00)),
    ("o3-mini", (1.10, 4.40)),
    ("o3", (10.00, 40.00)),
    ("gemini", (1.25, 5.00)),
]
DEFAULT_API_PRICE = (3.00, 15.00)
SYSTEM_OVERHEAD_TOKENS = 2500
ESTIMATED_OUTPUT_TOKENS = 700


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _estimate_tokens(path: Path, size_bytes: int) -> int:
    """Rough token estimate for filing one file without extracting every PDF during scan."""
    ext = path.suffix.lower()
    if ext in TEXT_EXTENSIONS:
        content_tokens = min(size_bytes // 4, 30_000)
    elif ext in OFFICE_EXTENSIONS:
        # Compressed XML/PDF: roughly 1/10th of raw bytes becomes text, capped per file.
        content_tokens = min(max(300, size_bytes // 40), 25_000)
    elif ext in IMAGE_EXTENSIONS:
        content_tokens = 800
    elif ext in AUDIO_EXTENSIONS or ext in VIDEO_EXTENSIONS:
        content_tokens = min(max(1000, size_bytes // 500), 20_000)
    else:
        return 0
    return SYSTEM_OVERHEAD_TOKENS + content_tokens


def _price_per_million(settings: Settings, provider: str | None = None, model: str | None = None) -> tuple[float, float, str]:
    """Returns (input_per_1m, output_per_1m, label) for the configured librarian model."""
    spec = settings.agent("librarian", provider, model)
    label = f"{spec.provider.name}/{spec.model or 'default'}"
    if spec.provider.is_local() or spec.provider.kind in ("claude_code", "codex", "antigravity"):
        return 0.0, 0.0, f"{label} (local/subscription)"
    name = (spec.model or "").lower()
    for needle, price in MODEL_PRICES:
        if needle in name:
            return price[0], price[1], label
    return DEFAULT_API_PRICE[0], DEFAULT_API_PRICE[1], label


def _batch_dir(vault: Vault) -> Path:
    return vault.root / ".brain" / "cache" / "bulk"


def _batch_file(vault: Vault, batch_id: str) -> Path:
    return _batch_dir(vault) / f"{batch_id}.json"


def list_batches(vault: Vault) -> list[dict]:
    """Return summaries of saved bulk-import batches, newest first."""
    bdir = _batch_dir(vault)
    if not bdir.is_dir():
        return []
    out = []
    for p in sorted(bdir.glob("*.json"), reverse=True):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        counts: dict[str, int] = {}
        for item in data.get("items") or []:
            st = item.get("status", "pending")
            counts[st] = counts.get(st, 0) + 1
        out.append({
            "id": data.get("id", p.stem),
            "source_dir": data.get("source_dir", ""),
            "created": data.get("created", ""),
            "total": len(data.get("items") or []),
            "counts": counts,
            "spent_usd": round(float(data.get("spent_usd") or 0.0), 4),
        })
    return out


class BulkImporter:
    def __init__(self, vault: Vault, settings: Settings, provider: str | None = None,
                 model: str | None = None, log: Callable[[str], None] = lambda m: print(f"[bulk] {m}", file=sys.stderr, flush=True)):
        self.vault = vault
        self.settings = settings
        self.provider = provider
        self.model = model
        self.log = log

    def _save(self, state: dict) -> Path:
        path = _batch_file(self.vault, state["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
        return path

    def load(self, batch_id: str) -> dict:
        path = _batch_file(self.vault, batch_id)
        if not path.is_file():
            raise FileNotFoundError(f"unknown bulk import batch '{batch_id}'")
        return json.loads(path.read_text(encoding="utf-8"))

    def plan(self, source_dir: Path, batch_id: str | None = None, save: bool = True) -> dict:
        """Scan `source_dir`, deduplicate against the vault and batch, and compute cost estimates."""
        root = Path(source_dir).expanduser().resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"'{source_dir}' is not a directory")

        with self.vault.lock:
            known_hashes = {e.meta.get("sha256") for e in self.vault.entries() if e.meta.get("sha256")}

        seen_batch: set[str] = set()
        items: list[dict] = []
        total_in = 0
        total_out = 0
        duplicates = 0
        supported = TEXT_EXTENSIONS | OFFICE_EXTENSIONS | IMAGE_EXTENSIONS | AUDIO_EXTENSIONS | VIDEO_EXTENSIONS

        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
            for fname in sorted(filenames):
                if fname.startswith("."):
                    continue
                fpath = Path(dirpath) / fname
                try:
                    size = fpath.stat().st_size
                except OSError:
                    continue
                if size == 0:
                    continue
                ext = fpath.suffix.lower()
                if ext not in supported:
                    continue
                digest = _sha256(fpath)
                is_dup = digest in known_hashes or digest in seen_batch
                seen_batch.add(digest)
                est_in = 0 if is_dup else _estimate_tokens(fpath, size)
                est_out = 0 if is_dup or est_in == 0 else ESTIMATED_OUTPUT_TOKENS
                total_in += est_in
                total_out += est_out
                if is_dup:
                    duplicates += 1
                items.append({
                    "path": str(fpath),
                    "rel": fpath.relative_to(root).as_posix(),
                    "size_bytes": size,
                    "sha256": digest,
                    "est_input_tokens": est_in,
                    "est_output_tokens": est_out,
                    "status": "duplicate" if is_dup else "pending",
                    "source": None,
                    "detail": "",
                })

        in_price, out_price, model_label = _price_per_million(self.settings, self.provider, self.model)
        est_cost = round((total_in / 1_000_000) * in_price + (total_out / 1_000_000) * out_price, 4)

        bid = batch_id or (dt.datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
        state = {
            "id": bid,
            "source_dir": str(root),
            "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "model": model_label,
            "estimate": {
                "total_files": len(items),
                "to_import": len(items) - duplicates,
                "duplicates": duplicates,
                "input_tokens": total_in,
                "output_tokens": total_out,
                "cost_usd": est_cost,
            },
            "spent_usd": 0.0,
            "items": items,
        }
        if save:
            self._save(state)
        return state

    def run(self, batch_id: str, extract_only: bool = False, max_cost_usd: float | None = None,
            limit: int | None = None, progress: Callable[[int, int, dict], None] | None = None) -> dict:
        """Process pending items in `batch_id`, persisting after every file so restarts resume cleanly."""
        state = self.load(batch_id)
        root = Path(state["source_dir"])
        librarian = Librarian(self.vault, self.settings, self.provider, self.model, import_roots=[root], log=self.log)
        in_price, out_price, _ = _price_per_million(self.settings, self.provider, self.model)

        items = state["items"]
        total = len(items)
        processed = 0
        stopped_reason = ""

        for idx, item in enumerate(items, 1):
            if item["status"] not in ("pending", "added", "queued", "incomplete"):
                continue
            if limit is not None and processed >= limit:
                stopped_reason = f"reached --limit {limit}"
                break
            if max_cost_usd is not None and float(state.get("spent_usd") or 0.0) >= max_cost_usd:
                stopped_reason = f"reached --max-cost ${max_cost_usd:.2f}"
                break

            fpath = Path(item["path"])
            if not fpath.is_file():
                item["status"] = "failed"
                item["detail"] = "file missing"
                self._save(state)
                continue

            # Phase 1: add_source (extract + dedup) if not yet added
            if item["status"] == "pending":
                try:
                    with self.vault.lock, self.vault.transaction("agent:librarian", f"bulk add {fpath.name}"):
                        r = self.vault.add_source(str(fpath), import_roots=[root])
                except Exception as e:
                    item["status"] = "failed"
                    item["detail"] = str(e)
                    self._save(state)
                    if progress:
                        progress(idx, total, item)
                    continue
                item["source"] = r["name"]
                if r["duplicate"]:
                    item["status"] = "duplicate"
                    self._save(state)
                    if progress:
                        progress(idx, total, item)
                    continue
                if r["extraction"] != "done":
                    with self.vault.lock, self.vault.transaction("agent:librarian", f"record {r['name']} without text"):
                        self.vault.set_meta(r["name"], status="current",
                                            summary=f"{fpath.name}: stored, but no text could be extracted yet")
                    item["status"] = "no-text"
                    self._save(state)
                    if progress:
                        progress(idx, total, item)
                    continue
                item["status"] = "added"
                self._save(state)

            if extract_only:
                processed += 1
                if progress:
                    progress(idx, total, item)
                continue

            # Phase 2: file with librarian agent
            outcome = librarian.file_source(item["source"], item["rel"])
            item["status"] = outcome.status
            item["detail"] = outcome.detail[:300]
            if outcome.status == "filed":
                est = (item["est_input_tokens"] / 1_000_000) * in_price + (item["est_output_tokens"] / 1_000_000) * out_price
                state["spent_usd"] = round(float(state.get("spent_usd") or 0.0) + est, 4)
            self._save(state)
            processed += 1
            if progress:
                progress(idx, total, item)
            if librarian.provider_error:
                stopped_reason = f"provider unavailable: {librarian.provider_error}"
                break

        counts: dict[str, int] = {}
        for item in items:
            counts[item["status"]] = counts.get(item["status"], 0) + 1
        return {
            "id": state["id"],
            "processed": processed,
            "total": total,
            "counts": counts,
            "spent_usd": state.get("spent_usd", 0.0),
            "stopped": stopped_reason,
            "done": counts.get("pending", 0) == 0 and counts.get("added", 0) == 0 and counts.get("queued", 0) == 0,
        }
