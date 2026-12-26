"""Back up and restore everything the server keeps.

    python -m custintel.backup                 # make a backup now (keeps the newest 14)
    python -m custintel.backup list            # list backups, newest first
    python -m custintel.backup restore FILE    # put a backup back (stop the server first)
    python -m custintel.backup drill           # unpack the newest backup somewhere harmless and check it

A backup is one .tar.gz holding a consistent copy of the accounts database and every business's
folder (its data, campaigns database, model, signature and scores), plus the key that signs saved
models, without which those models can't be loaded. SQLite databases are copied with SQLite's own
online backup, so the server can keep running. Backups go to CUSTINTEL_BACKUP_DIR (default: a
"backups" folder beside the accounts database), readable only by the server's user. They are not
encrypted: copy them off the server encrypted (see docs/GOING_LIVE.md).
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from custintel.config import get_settings

KEEP = 14
PREFIX = "customer-intelligence-"


def backup_dir() -> Path:
    raw = os.getenv("CUSTINTEL_BACKUP_DIR", "").strip()
    return Path(raw) if raw else get_settings().control_db_path.parent / "backups"


def _copy_db(src: Path, dest: Path) -> None:
    """Copy one SQLite database page by page under SQLite's own locking (safe while it's in use)."""
    if not src.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(src, timeout=30)) as source, closing(sqlite3.connect(dest, timeout=30)) as target:
        source.backup(target)


def _copy_tree(src: Path, dest: Path) -> None:
    for path in sorted(src.rglob("*")):
        if not path.is_file() or path.name.startswith(".tmp-"):
            continue
        target = dest / path.relative_to(src)
        if path.suffix == ".db":
            _copy_db(path, target)
        elif not path.name.endswith(("-wal", "-shm", "-journal")):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def make_backup(keep: int = KEEP) -> Path:
    s = get_settings()
    out_dir = backup_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_dir.chmod(0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        _copy_db(s.control_db_path, t / "control.db")
        key = s.control_db_path.parent / "model-signing.key"
        if key.exists():
            shutil.copy2(key, t / "model-signing.key")
        if s.data_dir.is_dir():
            _copy_tree(s.data_dir, t / "workspaces")
        final = out_dir / f"{PREFIX}{stamp}.tar.gz"
        partial = final.with_suffix(".partial")
        with tarfile.open(partial, "w:gz") as tar:
            for item in sorted(t.iterdir()):
                tar.add(item, arcname=item.name)
        os.chmod(partial, 0o600)
        partial.replace(final)
    for old in list_backups()[keep:]:
        old.unlink(missing_ok=True)
    return final


def list_backups() -> list[Path]:
    d = backup_dir()
    return sorted(d.glob(f"{PREFIX}*.tar.gz"), reverse=True) if d.is_dir() else []


def _safe_extract(archive: Path, dest: Path) -> None:
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(dest, filter="data")  # refuses absolute paths, .. and links out of dest


def _check(folder: Path) -> dict[str, int]:
    """Open every database in a backup and count what's in it; raises if one is damaged."""
    counts = {"users": 0, "workspaces": 0, "business_folders": 0, "campaigns": 0, "sales_files": 0}
    dbs = [folder / "control.db"] + sorted((folder / "workspaces").rglob("actions.db"))
    for path in dbs:
        if not path.exists():
            continue
        with closing(sqlite3.connect(path)) as conn:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError(f"{path.relative_to(folder)} in the backup is damaged")
            tables = ("users", "workspaces") if path.name == "control.db" else ("campaigns",)
            for table in tables:
                try:
                    counts[table] += conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                except sqlite3.OperationalError:
                    pass
    ws = folder / "workspaces"
    if ws.is_dir():
        counts["business_folders"] = sum(1 for p in ws.iterdir() if p.is_dir())
        counts["sales_files"] = sum(1 for _ in ws.rglob("transactions.csv"))
    return counts


def restore(archive: Path) -> dict[str, int]:
    """Replace the live files with the backup's. Stop the server first."""
    s = get_settings()
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        _safe_extract(archive, t)
        counts = _check(t)
        _copy_db(t / "control.db", s.control_db_path)
        if (t / "model-signing.key").exists():
            key = s.control_db_path.parent / "model-signing.key"
            shutil.copy2(t / "model-signing.key", key)
            key.chmod(0o600)
        if (t / "workspaces").is_dir():
            if s.data_dir.exists():
                shutil.rmtree(s.data_dir)
            _copy_tree(t / "workspaces", s.data_dir)
            for folder in [s.data_dir, *[p for p in s.data_dir.rglob("*") if p.is_dir()]]:
                folder.chmod(0o700)
            for f in (p for p in s.data_dir.rglob("*") if p.is_file()):
                f.chmod(0o600)
    return counts


def drill(archive: Path | None = None) -> dict[str, int]:
    """Unpack a backup somewhere harmless and check every database in it opens and counts."""
    archive = archive or (list_backups() or [None])[0]
    if archive is None:
        raise RuntimeError("No backups to check")
    with tempfile.TemporaryDirectory() as tmp:
        _safe_extract(archive, Path(tmp))
        return _check(Path(tmp))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", nargs="?", default="make", choices=["make", "list", "restore", "drill"])
    ap.add_argument("file", nargs="?")
    args = ap.parse_args(argv)
    if args.action == "make":
        print(make_backup())
    elif args.action == "list":
        for p in list_backups():
            print(p)
    elif args.action == "restore":
        if not args.file:
            ap.error("restore needs the backup file")
        counts = restore(Path(args.file))
        print("Restored:", ", ".join(f"{k} {v}" for k, v in counts.items()), "- start the server again.")
    else:
        counts = drill(Path(args.file) if args.file else None)
        print("Backup opens and checks out:", ", ".join(f"{k} {v}" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
