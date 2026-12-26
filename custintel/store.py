"""Where each workspace's data lives: one folder per workspace, nothing shared between them.

    <CUSTINTEL_DATA_DIR>/<workspace id>/
        customers.csv  transactions.csv  interactions.csv   the business's own data, cleaned
        model.joblib   scorecard.json    scores.csv         its own trained model and results

Files are written whole to a temporary name and then renamed, so a reader never sees half a file,
and only the server's user can read them.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

import pandas as pd

from custintel.accounts import is_valid_workspace_id
from custintel.auth import workspace_dir
from custintel.ingest import KINDS

COLUMNS = {
    "customers": ["customer_id", "signup_date", "city", "acquisition_channel", "loyalty_member", "name", "email", "phone"],
    "transactions": ["customer_id", "date", "amount_ngn", "payment_method"],
    "interactions": ["customer_id", "date", "kind"],
}
KEYS = {
    "customers": ["customer_id"],
    "transactions": ["customer_id", "date", "amount_ngn", "payment_method"],
    "interactions": ["customer_id", "date", "kind"],
}
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def lock(ws: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(ws, threading.Lock())


def folder(ws: str) -> Path:
    if not is_valid_workspace_id(ws):
        raise ValueError("Not a workspace id")
    path = workspace_dir(ws)
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def write_bytes(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _empty(kind: str) -> pd.DataFrame:
    frame = pd.DataFrame(columns=COLUMNS[kind])
    for col in ("date", "signup_date"):
        if col in frame:
            frame[col] = pd.to_datetime(frame[col])
    return frame


_cache: "OrderedDict[str, tuple[tuple[int, int, int], pd.DataFrame]]" = OrderedDict()
_cache_lock = threading.Lock()
CACHE_ENTRIES = 64


def cached_csv(path: Path, read) -> pd.DataFrame:
    """Read a file once and keep it until it changes (by size and modification time).

    Every caller gets its own copy, so changing what it got can't change what others see."""
    st = path.stat()
    stamp = (st.st_mtime_ns, st.st_size, st.st_ino)  # a rewrite makes a new file, so a new inode
    key = str(path)
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[0] == stamp:
            _cache.move_to_end(key)
            return hit[1].copy()
    frame = read(path)
    with _cache_lock:
        _cache[key] = (stamp, frame)
        while len(_cache) > CACHE_ENTRIES:
            _cache.popitem(last=False)
    return frame.copy()


def load(ws: str, kind: str) -> pd.DataFrame:
    path = folder(ws) / f"{kind}.csv"
    if not path.exists():
        return _empty(kind)
    return cached_csv(path, lambda p: _read(p, kind))


def _read(path: Path, kind: str) -> pd.DataFrame:
    dates = [c for c in ("date", "signup_date") if c in COLUMNS[kind]]
    frame = pd.read_csv(path, dtype={"customer_id": str, "phone": str, "name": str, "email": str},
                        keep_default_na=False, na_values=[""],
                        parse_dates=dates)
    frame = frame.reindex(columns=COLUMNS[kind])  # files saved before a column was added
    if kind == "customers":
        frame["loyalty_member"] = frame["loyalty_member"].fillna(0).astype(int)
        for col in ("city", "acquisition_channel", "name", "email", "phone"):
            frame[col] = frame[col].fillna("").astype(str)
    return frame


def save(ws: str, kind: str, new: pd.DataFrame, mode: str = "add") -> dict[str, int]:
    """Save rows. ``add`` keeps what's there and skips rows already saved; ``replace`` starts over."""
    if kind not in KINDS:
        raise ValueError(kind)
    new = new.reindex(columns=COLUMNS[kind])
    with lock(ws):
        old = load(ws, kind) if mode == "add" else _empty(kind)
        before = len(old)
        if kind == "customers":
            # A later upload updates what's known about a customer.
            merged = pd.concat([old, new], ignore_index=True).drop_duplicates("customer_id", keep="last")
        else:
            # The same sale twice in one file is two sales; the same file twice is not.
            keys = KEYS[kind]
            o = old.assign(_n=old.groupby(keys, dropna=False).cumcount())
            n = new.assign(_n=new.groupby(keys, dropna=False).cumcount())
            merged = pd.concat([o, n], ignore_index=True).drop_duplicates(keys + ["_n"], keep="first").drop(columns="_n")
            merged = merged.sort_values(["date", "customer_id"], kind="stable")
        data = merged.to_csv(index=False, date_format="%Y-%m-%d").encode()
        write_bytes(folder(ws) / f"{kind}.csv", data)
        after = len(merged)
        if after != before or mode == "replace" or kind == "customers":
            _bump(ws)
    added = after - before
    return {"saved": int(added), "already_there": int(len(new) - added) if kind != "customers" else 0,
            "total": int(after)}


def clear(ws: str, kind: str) -> bool:
    path = folder(ws) / f"{kind}.csv"
    with lock(ws):
        if path.exists():
            path.unlink()
            _bump(ws)
            return True
    return False


def data_version(ws: str) -> int:
    """Goes up by one each time the workspace's data changes, so old scores can be spotted."""
    path = folder(ws) / "data_version"
    try:
        return int(path.read_text().strip() or 0)
    except (FileNotFoundError, ValueError):
        return 0


def _bump(ws: str) -> None:  # call with the workspace lock held
    write_bytes(folder(ws) / "data_version", str(data_version(ws) + 1).encode())


def summary(ws: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for kind in KINDS:
        frame = load(ws, kind)
        info: dict[str, Any] = {"rows": int(len(frame))}
        if "date" in frame and len(frame):
            info["from"] = frame["date"].min().date().isoformat()
            info["to"] = frame["date"].max().date().isoformat()
        if kind == "transactions" and len(frame):
            info["customers"] = int(frame["customer_id"].nunique())
            info["revenue_ngn"] = round(float(frame["amount_ngn"].sum()))
        out[kind] = info
    return out


def counts(ws: str) -> dict[str, Any]:
    if not is_valid_workspace_id(ws):
        raise ValueError("Not a workspace id")
    path = workspace_dir(ws)
    files = [p for p in path.rglob("*") if p.is_file()] if path.exists() else []
    return {"files": len(files), "bytes": sum(p.stat().st_size for p in files)}


def export(ws: str) -> dict[str, Any]:
    """Everything the workspace holds, for the owner's data download."""
    out: dict[str, Any] = {}
    for kind in KINDS:
        frame = load(ws, kind)
        out[kind] = frame.astype(object).where(frame.notna(), None).to_dict("records")
        for row in out[kind]:
            for col in ("date", "signup_date"):
                if row.get(col) is not None:
                    row[col] = row[col].date().isoformat()
    card = folder(ws) / "scorecard.json"
    if card.exists():
        import json

        out["model_scorecard"] = json.loads(card.read_text())
    return out


def delete_workspace_data(ws: str) -> int:
    n = counts(ws)["files"]
    path = workspace_dir(ws)
    with lock(ws):
        if path.exists():
            shutil.rmtree(path)
    return n
