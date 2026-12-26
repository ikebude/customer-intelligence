"""Where each workspace's data lives: one folder per workspace, nothing shared between them.

Stage 2 only creates, counts, exports and deletes the folder. Customers, sales and models are
added to it in stage 3.
"""

from __future__ import annotations

import shutil
from typing import Any

from custintel.accounts import is_valid_workspace_id
from custintel.auth import workspace_dir


def _folder(ws: str):
    if not is_valid_workspace_id(ws):
        raise ValueError("Not a workspace id")
    return workspace_dir(ws)


def counts(ws: str) -> dict[str, Any]:
    folder = _folder(ws)
    files = [p for p in folder.rglob("*") if p.is_file()] if folder.exists() else []
    return {"files": len(files), "bytes": sum(p.stat().st_size for p in files)}


def export(ws: str) -> dict[str, Any]:
    """Everything the workspace holds, for the owner's data download (grows with later stages)."""
    return {"data_files": counts(ws)}


def delete_workspace_data(ws: str) -> int:
    folder = _folder(ws)
    if not folder.exists():
        return 0
    n = counts(ws)["files"]
    shutil.rmtree(folder)
    return n
