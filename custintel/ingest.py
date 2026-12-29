"""Turn a business's own export (CSV or Excel) into clean customers, sales or interactions.

Column names vary from one shop's system to the next, so the header is matched against common
names (or a mapping the user gives). Each row is checked; rows that can't be used are left out
and listed with their line number and the reason, never silently guessed.

Dates: ISO (2026-03-05) first, then day-first as Nigerian systems write them (05/03/2026,
5-Mar-2026). Amounts: naira signs, "NGN" and thousands commas are removed.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd

from custintel import ngdata

KINDS = ("customers", "transactions", "interactions")
MAX_ROWS = 200_000
EARLIEST = date(2000, 1, 1)

# What each kind needs, and the names a column might go by.
FIELDS: dict[str, dict[str, tuple[str, ...]]] = {
    "transactions": {
        "customer_id": ("customer id", "customer_id", "customer", "customer code", "client id", "client",
                        "account", "account number", "phone", "customer phone", "phone number", "member id"),
        "date": ("date", "order date", "transaction date", "sale date", "created at", "created", "paid at",
                 "invoice date", "time", "timestamp"),
        "amount_ngn": ("amount", "total", "total amount", "value",
                       "sales", "grand total", "net amount", "price", "paid"),
        "payment_method": ("payment method", "payment", "method", "channel", "payment type", "mode", "tender"),
        # Optional. Shopify, Bumpa and most POS item lists have one row per item bought, with the
        # order's number repeated; rows sharing it become one order.
        "order_id": ("order id", "order_id", "order", "order number", "order no", "order #", "order name",
                     "invoice", "invoice number", "invoice no", "receipt", "receipt number", "receipt no",
                     "transaction id", "sale id"),
    },
    "customers": {
        "customer_id": ("customer id", "customer_id", "customer", "customer code", "client id", "client",
                        "account", "phone", "customer phone", "phone number", "member id"),
        "signup_date": ("signup date", "sign up date", "joined", "join date", "created at", "created",
                        "registration date", "first seen", "date"),
        "city": ("city", "location", "state", "area", "branch", "town"),
        "acquisition_channel": ("channel", "acquisition channel", "source", "how they found us", "referral source",
                                "lead source"),
        "loyalty_member": ("loyalty", "loyalty member", "member", "vip", "loyalty programme", "loyalty program"),
        "name": ("name", "customer name", "full name"),
        "email": ("email", "e-mail", "email address", "customer email"),
        "phone": ("phone", "phone number", "mobile", "mobile number", "whatsapp", "telephone", "gsm"),
    },
    "interactions": {
        "customer_id": ("customer id", "customer_id", "customer", "client id", "account", "phone",
                        "customer phone", "phone number"),
        "date": ("date", "created at", "created", "reported", "time", "timestamp", "logged at"),
        "kind": ("kind", "type", "category", "issue", "issue type", "reason", "subject", "topic"),
    },
}
REQUIRED = {
    "transactions": ("customer_id", "date", "amount_ngn"),
    "customers": ("customer_id",),
    "interactions": ("customer_id", "date", "kind"),
}
_KIND_WORDS = (
    ("refund", ("refund", "return", "money back", "chargeback", "reversal")),
    ("late_delivery", ("late", "delay", "delivery", "not delivered", "shipping", "dispatch")),
    ("complaint", ("complain", "complaint", "bad", "poor", "rude", "wrong", "broken", "damaged", "issue",
                   "unhappy", "angry", "quality", "problem")),
)
_EMAIL = re.compile(r"[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[a-z]{2,}")
_TRUE = {"1", "yes", "y", "true", "t", "member", "vip", "gold", "silver", "platinum"}


@dataclass
class Parsed:
    kind: str
    frame: pd.DataFrame
    skipped: list[dict[str, Any]] = field(default_factory=list)
    mapping: dict[str, str] = field(default_factory=dict)
    # Customers written more than one way (0803..., +234803..., 803... with the 0 lost in Excel)
    # that were read as one person, and item rows folded into their orders.
    ids_merged: int = 0
    lines_folded: int = 0
    date_order: str = "dmy"


class IngestError(ValueError):
    pass


def _norm(s: str) -> str:
    """Lower case, single spaces, no currency marks: "Total (NGN)" and "total" match."""
    s = (s or "").lstrip("\ufeff").replace("_", " ").replace(".", " ").strip().lower()
    s = re.sub(r"\((?:ngn|₦|naira|n)\)|\b(?:ngn|naira)\b|₦", "", s)
    return re.sub(r"\s+", " ", s).strip(" :#")


def rows_from_csv(text: str) -> list[list[str]]:
    if not text.strip():
        raise IngestError("The file is empty.")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if len(rows) > MAX_ROWS + 50:
        raise IngestError(f"The file has more than {MAX_ROWS:,} rows. Split it and upload the parts.")
    return rows


def _find_header(rows: list[list[str]], kind: str, mapping: dict[str, str]) -> tuple[int, dict[str, int]]:
    """The first row (of the first 30) that names every required column."""
    wanted = {f: ({_norm(mapping[f])} if f in mapping else {_norm(n) for n in names})
              for f, names in FIELDS[kind].items()}
    for i, row in enumerate(rows[:30]):
        cells = [_norm(c) for c in row]
        found: dict[str, int] = {}
        for f, names in wanted.items():
            for j, c in enumerate(cells):
                if c in names and j not in found.values():
                    found[f] = j
                    break
        if all(f in found for f in REQUIRED[kind]):
            return i, found
    need = ", ".join(REQUIRED[kind])
    raise IngestError(f"I couldn't find the columns for {need}. Name them, or match them by hand.")


def customer_key(raw: str) -> str:
    """A customer id as it's compared and shown. A phone written 0803..., +234 803..., 234803...
    or 803... (Excel drops the 0) is one customer, kept the way Nigerians write it: 08031234567."""
    phone = ngdata.nigerian_mobile(raw)
    if phone:
        return "0" + phone[4:]
    return " ".join(str(raw).split())


def parse_date(raw: str, order: str = "dmy") -> date | None:
    s = (raw or "").strip()
    if not s:
        return None
    # The shared reader: day-first unless the column says otherwise, ordinals ("3rd Dec 2026"),
    # "03 Dec 2026, 14:22", two-digit years and Excel day numbers.
    shared = ngdata.parse_date(s, order)
    if shared is not None:
        return shared
    s = s.split("T")[0] if re.match(r"^\d{4}-\d{2}-\d{2}T", s) else s
    s = re.sub(r"\s+\d{1,2}:\d{2}(:\d{2})?(\s*[ap]m)?$", "", s, flags=re.I)
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%b-%Y",
                "%d %b %Y", "%d-%B-%Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d-%b-%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    if re.fullmatch(r"\d{5}(\.\d+)?", s):  # an Excel day number that slipped through as text
        n = float(s)
        if 30000 < n < 80000:
            return (datetime(1899, 12, 30) + timedelta(days=n)).date()
    return None


def parse_amount(raw: str) -> float | None:
    s = (raw or "").strip()
    if not s:
        return None
    # 15k, 1.5m, N2,500, 2,500.00 CR (DR is money back to the customer: negative).
    value, side = ngdata.parse_amount(s)
    if value is not None:
        return -abs(value) if side == "dr" else value
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-")
    s = re.sub(r"(?i)ngn|naira|₦|n(?=\d)", "", s)
    s = s.replace(",", "").replace(" ", "").strip("()-+")
    if not re.fullmatch(r"\d+(\.\d{1,2})?", s):
        return None
    v = float(s)
    return -v if neg else v


def _payment(raw: str) -> str:
    s = _norm(raw)
    for name, words in (("Cash", ("cash",)), ("Transfer", ("transfer", "bank")), ("POS", ("pos", "card")),
                        ("USSD", ("ussd",))):
        if any(w in s for w in words):
            return name
    return raw.strip()[:30] or "Unknown"


def _interaction_kind(raw: str) -> str | None:
    s = _norm(raw)
    if s in ("complaint", "late_delivery", "late delivery", "refund"):
        return s.replace(" ", "_")
    for kind, words in _KIND_WORDS:
        if any(w in s for w in words):
            return kind
    return None


def parse(kind: str, rows: list[list[str]], mapping: dict[str, str] | None = None,
          today: date | None = None) -> Parsed:
    if kind not in KINDS:
        raise IngestError(f"Kind must be one of: {', '.join(KINDS)}.")
    mapping = {k: v for k, v in (mapping or {}).items() if k in FIELDS[kind] and v}
    today = today or date.today()
    latest = today + timedelta(days=1)
    head, cols = _find_header(rows, kind, mapping)
    out: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    body = rows[head + 1:]
    # One reading order for the whole date column: 03/04/2026 is 3 April unless some row in the
    # column can only be month-first (12/29/2026), so a US-style export isn't half read wrongly.
    order = "dmy"
    if "date" in cols:
        order = ngdata.date_order(r[cols["date"]] for r in body if cols["date"] < len(r))[0]
    raw_ids: dict[str, set[str]] = {}
    orders: dict[tuple[str, str], dict[str, Any]] = {}
    pending_lines: list[tuple[int, str, str]] = []  # item rows with no amount, by order
    folded = 0
    for line, row in enumerate(body, start=head + 2):
        if not any((c or "").strip() for c in row):
            continue
        get = lambda f: (row[cols[f]].strip() if f in cols and cols[f] < len(row) else "")  # noqa: E731
        raw_cid = get("customer_id")
        cid = customer_key(raw_cid) if raw_cid else ""
        if cid:
            raw_ids.setdefault(cid, set()).add(" ".join(raw_cid.split()))
        if not cid:
            skipped.append({"line": line, "reason": "no customer"})
            continue
        if len(cid) > 80:
            skipped.append({"line": line, "reason": "customer id is too long"})
            continue
        rec: dict[str, Any] = {"customer_id": cid}
        if kind in ("transactions", "interactions"):
            d = parse_date(get("date"), order)
            if d is None:
                skipped.append({"line": line, "reason": "no date I can read"})
                continue
            if d < EARLIEST or d > latest:
                skipped.append({"line": line, "reason": "date is out of range"})
                continue
            rec["date"] = d
        if kind == "transactions":
            oid = get("order_id")[:60] if "order_id" in cols else ""
            amt = parse_amount(get("amount_ngn"))
            if amt is None and oid:
                pending_lines.append((line, cid, oid))  # a later item row of an order (Shopify)
                continue
            if amt is None:
                skipped.append({"line": line, "reason": "no amount I can read"})
                continue
            if amt <= 0:
                skipped.append({"line": line, "reason": "refund or zero amount (upload refunds as interactions)"})
                continue
            if amt > 1e10:
                skipped.append({"line": line, "reason": "amount is too large"})
                continue
            rec["amount_ngn"] = amt
            rec["payment_method"] = _payment(get("payment_method"))
            if oid:
                key = (cid, oid)
                if key in orders:  # another item of the same order: add it, keep the first date
                    orders[key]["amount_ngn"] += amt
                    folded += 1
                    continue
                orders[key] = rec
        elif kind == "interactions":
            k = _interaction_kind(get("kind"))
            if k is None:
                skipped.append({"line": line, "reason": "not a complaint, late delivery or refund"})
                continue
            rec["kind"] = k
        else:
            sd = parse_date(get("signup_date")) if "signup_date" in cols else None
            rec["signup_date"] = sd
            rec["city"] = get("city")[:40] or "Unknown"
            rec["acquisition_channel"] = get("acquisition_channel")[:40] or "Unknown"
            rec["loyalty_member"] = int(_norm(get("loyalty_member")) in _TRUE)
            rec["name"] = get("name")[:80]
            email = get("email").strip().lower()
            rec["email"] = email if _EMAIL.fullmatch(email) and len(email) <= 254 else ""
            rec["phone"] = re.sub(r"[^\d+]", "", get("phone"))[:20] if cols.get("phone") != cols["customer_id"] else ""
        out.append(rec)
        if len(out) > MAX_ROWS:
            raise IngestError(f"The file has more than {MAX_ROWS:,} rows. Split it and upload the parts.")
    for line, cid, oid in pending_lines:
        if (cid, oid) in orders:
            folded += 1  # its order's total was on another row
        else:
            skipped.append({"line": line, "reason": "no amount I can read"})
    skipped.sort(key=lambda s: s["line"])
    for r in out:
        if "amount_ngn" in r:
            r["amount_ngn"] = round(r["amount_ngn"], 2)
    frame = pd.DataFrame(out)
    for col in ("date", "signup_date"):
        if col in frame:
            frame[col] = pd.to_datetime(frame[col])
    used = {f: rows[head][j] for f, j in cols.items()}
    merged = sum(len(v) - 1 for v in raw_ids.values())
    return Parsed(kind, frame, skipped, used, ids_merged=merged, lines_folded=folded, date_order=order)
