"""Deterministic bookkeeping ledger stored as a portable, git-versioned CSV in the vault.

Unlike freeform markdown notes, all net/tax/gross amounts and period/category totals are computed
with Python `Decimal` arithmetic (`ROUND_HALF_UP`) so models never hallucinate accounting sums.
Because the CSV lives inside the vault (default `areas/bookkeeping/ledger.csv`), it opens directly
in Excel/LibreOffice, stays git-versioned through `Vault` transactions, links to ingested receipt
sources (`[[2026-12-24-hosting-invoice]]`), and automatically honors `privacy.local_only_paths`.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import PurePosixPath

from .ulid import new_ulid
from .vault import Vault, VaultError

DEFAULT_LEDGER = "areas/bookkeeping/ledger.csv"
KINDS = ("expense", "income")
COLUMNS = (
    "id",
    "date",
    "kind",
    "vendor",
    "description",
    "category",
    "currency",
    "net",
    "tax_rate",
    "tax",
    "gross",
    "invoice_no",
    "source",
    "notes",
)
CENT = Decimal("0.01")


class LedgerError(VaultError):
    """Invalid bookkeeping entry or ledger request."""


def _dec(raw, field: str) -> Decimal:
    try:
        val = Decimal(str(raw).strip().replace(",", "."))
    except (InvalidOperation, AttributeError):
        raise LedgerError(f"'{field}' must be a valid number, got {raw!r}")
    if not val.is_finite():
        raise LedgerError(f"'{field}' must be finite")
    return val


def _money(val: Decimal) -> Decimal:
    return val.quantize(CENT, rounding=ROUND_HALF_UP)


def _norm_date(raw: str) -> str:
    text = str(raw or "").strip()
    try:
        return dt.date.fromisoformat(text).isoformat()
    except ValueError:
        raise LedgerError(f"date must be YYYY-MM-DD, got {raw!r}")


def _norm_ledger_path(vault: Vault, path: str | None) -> str:
    rel = vault.norm(path or DEFAULT_LEDGER)
    if not rel.endswith(".csv"):
        raise LedgerError("ledger path must end with .csv")
    parts = rel.split("/")
    if len(parts) < 2 or parts[0] not in vault.config.top_level:
        raise LedgerError("ledger must live inside a top-level vault folder, e.g. areas/bookkeeping/ledger.csv")
    return rel


def _norm_source_link(raw: str | None) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    return s if s.startswith("[[") else f"[[{s}]]"


@dataclass
class LedgerEntry:
    id: str
    date: str
    kind: str
    vendor: str
    description: str
    category: str
    currency: str
    net: Decimal
    tax_rate: Decimal
    tax: Decimal
    gross: Decimal
    invoice_no: str = ""
    source: str = ""
    notes: str = ""

    def to_row(self) -> dict[str, str]:
        return {
            "id": self.id,
            "date": self.date,
            "kind": self.kind,
            "vendor": self.vendor,
            "description": self.description,
            "category": self.category,
            "currency": self.currency,
            "net": f"{self.net:.2f}",
            "tax_rate": f"{self.tax_rate.normalize():f}",
            "tax": f"{self.tax:.2f}",
            "gross": f"{self.gross:.2f}",
            "invoice_no": self.invoice_no,
            "source": self.source,
            "notes": self.notes,
        }

    @classmethod
    def from_row(cls, row: dict[str, str]) -> "LedgerEntry":
        return cls(
            id=row["id"],
            date=row["date"],
            kind=row["kind"],
            vendor=row.get("vendor", ""),
            description=row.get("description", ""),
            category=row.get("category", "uncategorized"),
            currency=(row.get("currency") or "EUR").upper(),
            net=_money(_dec(row["net"], "net")),
            tax_rate=_dec(row.get("tax_rate") or "0", "tax_rate"),
            tax=_money(_dec(row["tax"], "tax")),
            gross=_money(_dec(row["gross"], "gross")),
            invoice_no=row.get("invoice_no", ""),
            source=row.get("source", ""),
            notes=row.get("notes", ""),
        )


def compute_amounts(
    *,
    gross=None,
    net=None,
    tax_rate=0,
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Compute exact (net, tax_rate, tax, gross) using ROUND_HALF_UP so net + tax == gross always."""
    rate = _dec(0 if tax_rate is None else tax_rate, "tax_rate")
    if rate < 0 or rate > 100:
        raise LedgerError("tax_rate must be between 0 and 100")
    if gross is None and net is None:
        raise LedgerError("provide either gross or net amount")

    if gross is not None and net is not None:
        g = _money(_dec(gross, "gross"))
        n = _money(_dec(net, "net"))
        t = _money(g - n)
        if t < 0:
            raise LedgerError("gross cannot be less than net")
        return n, rate, t, g

    factor = Decimal("1") + (rate / Decimal("100"))
    if gross is not None:
        g = _money(_dec(gross, "gross"))
        if g < 0:
            raise LedgerError("gross amount must be non-negative; use kind='income' or 'expense'")
        n = _money(g / factor)
        t = _money(g - n)
        return n, rate, t, g

    n = _money(_dec(net, "net"))
    if n < 0:
        raise LedgerError("net amount must be non-negative; use kind='income' or 'expense'")
    t = _money(n * rate / Decimal("100"))
    g = _money(n + t)
    return n, rate, t, g


def load_entries(vault: Vault, path: str | None = None) -> list[LedgerEntry]:
    rel = _norm_ledger_path(vault, path)
    full = vault.abs(rel)
    if not full.is_file():
        return []
    text = full.read_text(encoding="utf-8")
    reader = csv.DictReader(io.StringIO(text))
    entries = []
    for row in reader:
        if not row or not row.get("id"):
            continue
        entries.append(LedgerEntry.from_row(row))
    return entries


def _render_csv(entries: list[LedgerEntry]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    for entry in sorted(entries, key=lambda e: (e.date, e.id)):
        writer.writerow(entry.to_row())
    return buf.getvalue()


def _ensure_ledger_folders(vault: Vault, rel: str) -> None:
    folder = vault.parent(rel)
    parts = folder.split("/")
    cur = parts[0]
    for part in parts[1:]:
        cur = f"{cur}/{part}"
        if not vault.abs(vault.index_of(cur)).is_file():
            title = part.replace("-", " ").title()
            vault.create_folder(cur, title, f"Bookkeeping records and {PurePosixPath(rel).name} ledger.")


def record_entry(
    vault: Vault,
    *,
    date: str,
    vendor: str,
    description: str,
    kind: str = "expense",
    category: str = "general",
    currency: str = "EUR",
    gross=None,
    net=None,
    tax_rate=0,
    invoice_no: str = "",
    source: str = "",
    notes: str = "",
    path: str | None = None,
    allow_duplicate: bool = False,
) -> tuple[str, LedgerEntry]:
    """Add a validated bookkeeping entry to the ledger CSV inside the current vault transaction."""
    rel = _norm_ledger_path(vault, path)
    kind = str(kind or "expense").strip().lower()
    if kind not in KINDS:
        raise LedgerError(f"kind must be one of: {', '.join(KINDS)}")
    clean_date = _norm_date(date)
    clean_vendor = " ".join(str(vendor or "").split())
    clean_desc = " ".join(str(description or "").split())
    if not clean_vendor:
        raise LedgerError("vendor is required")
    if not clean_desc:
        raise LedgerError("description is required")
    clean_cat = " ".join(str(category or "general").split()).lower() or "general"
    clean_cur = str(currency or "EUR").strip().upper()
    if len(clean_cur) != 3 or not clean_cur.isalpha():
        raise LedgerError(f"currency must be a 3-letter ISO code (e.g. EUR, USD), got {currency!r}")
    clean_inv = " ".join(str(invoice_no or "").split())
    clean_src = _norm_source_link(source)
    clean_notes = " ".join(str(notes or "").split())
    n, rate, t, g = compute_amounts(gross=gross, net=net, tax_rate=tax_rate)

    entries = load_entries(vault, rel)
    if not allow_duplicate:
        for existing in entries:
            if clean_inv and existing.invoice_no.lower() == clean_inv.lower() and existing.vendor.lower() == clean_vendor.lower():
                raise LedgerError(f"duplicate invoice '{clean_inv}' for {clean_vendor} already recorded as {existing.id}")
            if clean_src and existing.source.lower() == clean_src.lower():
                raise LedgerError(f"source {clean_src} is already recorded in ledger as {existing.id}")

    entry = LedgerEntry(
        id=new_ulid(),
        date=clean_date,
        kind=kind,
        vendor=clean_vendor,
        description=clean_desc,
        category=clean_cat,
        currency=clean_cur,
        net=n,
        tax_rate=rate,
        tax=t,
        gross=g,
        invoice_no=clean_inv,
        source=clean_src,
        notes=clean_notes,
    )
    entries.append(entry)
    _ensure_ledger_folders(vault, rel)
    vault._write(rel, _render_csv(entries))
    return rel, entry


def delete_entry(vault: Vault, entry_id: str, path: str | None = None) -> tuple[str, LedgerEntry]:
    rel = _norm_ledger_path(vault, path)
    entries = load_entries(vault, rel)
    kept, removed = [], None
    for e in entries:
        if e.id == entry_id:
            removed = e
        else:
            kept.append(e)
    if removed is None:
        raise LedgerError(f"no ledger entry with id '{entry_id}' in {rel}")
    vault._write(rel, _render_csv(kept))
    return rel, removed


def query_entries(
    vault: Vault,
    *,
    path: str | None = None,
    year: int | None = None,
    month: int | None = None,
    kind: str | None = None,
    category: str | None = None,
    vendor: str | None = None,
    currency: str | None = None,
) -> dict:
    """Filter ledger entries and return exact Decimal totals by currency and category."""
    rel = _norm_ledger_path(vault, path)
    entries = load_entries(vault, rel)
    matched: list[LedgerEntry] = []
    for e in entries:
        if year is not None and not e.date.startswith(f"{int(year):04d}-"):
            continue
        if month is not None:
            m_str = f"-{int(month):02d}-"
            if m_str not in e.date:
                continue
        if kind and e.kind != kind.strip().lower():
            continue
        if category and category.strip().lower() not in e.category.lower():
            continue
        if vendor and vendor.strip().lower() not in e.vendor.lower():
            continue
        if currency and e.currency != currency.strip().upper():
            continue
        matched.append(e)

    by_currency: dict[str, dict[str, Decimal]] = {}
    by_category: dict[tuple[str, str, str], dict[str, Decimal]] = {}
    for e in matched:
        cur = by_currency.setdefault(e.currency, {
            "income_net": Decimal("0.00"), "income_tax": Decimal("0.00"), "income_gross": Decimal("0.00"),
            "expense_net": Decimal("0.00"), "expense_tax": Decimal("0.00"), "expense_gross": Decimal("0.00"),
        })
        cur[f"{e.kind}_net"] += e.net
        cur[f"{e.kind}_tax"] += e.tax
        cur[f"{e.kind}_gross"] += e.gross

        cat = by_category.setdefault((e.currency, e.kind, e.category), {
            "net": Decimal("0.00"), "tax": Decimal("0.00"), "gross": Decimal("0.00"), "count": Decimal("0"),
        })
        cat["net"] += e.net
        cat["tax"] += e.tax
        cat["gross"] += e.gross
        cat["count"] += 1

    totals = {}
    for cur, t in sorted(by_currency.items()):
        totals[cur] = {
            "income_net": f"{t['income_net']:.2f}",
            "income_tax": f"{t['income_tax']:.2f}",
            "income_gross": f"{t['income_gross']:.2f}",
            "expense_net": f"{t['expense_net']:.2f}",
            "expense_tax": f"{t['expense_tax']:.2f}",
            "expense_gross": f"{t['expense_gross']:.2f}",
            "net_profit": f"{(t['income_net'] - t['expense_net']):.2f}",
            "vat_payable": f"{(t['income_tax'] - t['expense_tax']):.2f}",
        }

    categories = [
        {"currency": cur, "kind": k, "category": cat, "count": int(v["count"]),
         "net": f"{v['net']:.2f}", "tax": f"{v['tax']:.2f}", "gross": f"{v['gross']:.2f}"}
        for (cur, k, cat), v in sorted(by_category.items())
    ]

    return {
        "path": rel,
        "count": len(matched),
        "entries": [e.to_row() for e in matched],
        "totals": totals,
        "categories": categories,
    }


def format_report(report: dict) -> str:
    if report["count"] == 0:
        return f"[{report['path']}] no matching entries"
    lines = [f"[{report['path']}] {report['count']} entries"]
    for cur, t in report["totals"].items():
        lines.append(
            f"Totals ({cur}): income net {t['income_net']} (+{t['income_tax']} tax = {t['income_gross']}) | "
            f"expenses net {t['expense_net']} (+{t['expense_tax']} tax = {t['expense_gross']}) | "
            f"net profit {t['net_profit']} | VAT payable {t['vat_payable']}"
        )
    if report["categories"]:
        lines.append("By category:")
        for c in report["categories"]:
            lines.append(f"  - {c['kind']} / {c['category']} ({c['count']}): net {c['net']} + tax {c['tax']} = {c['gross']} {c['currency']}")
    lines.append("Entries:")
    for e in report["entries"][-50:]:
        src = f" {e['source']}" if e.get("source") else ""
        inv = f" #{e['invoice_no']}" if e.get("invoice_no") else ""
        lines.append(
            f"  - {e['date']} [{e['id']}] {e['kind']} {e['vendor']}{inv}: {e['description']} "
            f"({e['category']}) net {e['net']} + {e['tax_rate']}% ({e['tax']}) = {e['gross']} {e['currency']}{src}"
        )
    if report["count"] > 50:
        lines.append(f"  … showing latest 50 of {report['count']} entries")
    return "\n".join(lines)
