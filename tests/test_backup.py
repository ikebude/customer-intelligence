"""Stage 8: backups, a restore drill, the weekly email and the jobs loop."""

from __future__ import annotations

import tarfile
from datetime import datetime, timedelta, timezone

import pytest

from custintel import backup, jobs, mail, weekly
from custintel.auth import get_control_plane, workspace_dir
from tests.test_accounts import signup

LAGOS = timezone(timedelta(hours=1))


@pytest.fixture
def trained(make_client, tmp_path, monkeypatch):
    monkeypatch.setenv("CUSTINTEL_BACKUP_DIR", str(tmp_path / "backups"))
    c = make_client()
    owner, ws = signup(c, "ada@example.com")
    h = {**owner, "X-Workspace-Id": ws}
    c.post("/v1/data/sample", headers=h)
    assert c.post("/v1/model/train", headers=h).status_code == 200
    c.post("/v1/campaigns", json={"name": "Win-back", "size": 20}, headers=h)
    return c, h, ws


def test_backup_restore_drill(trained):
    c, h, ws = trained
    archive = backup.make_backup()
    assert archive.exists() and oct(archive.stat().st_mode)[-3:] == "600"
    counts = backup.drill(archive)
    assert counts["users"] == 1 and counts["workspaces"] == 1 and counts["campaigns"] == 1
    assert counts["business_folders"] == 1 and counts["sales_files"] == 1
    with tarfile.open(archive) as tar:
        names = tar.getnames()
    assert "model-signing.key" in names and any(n.endswith("model.joblib.sig") for n in names)

    # Lose the business's data, restore, and everything works again, saved model included.
    assert c.delete("/v1/data/transactions", headers=h).status_code == 204
    c.post(f"/v1/campaigns/1/close", headers=h)
    backup.restore(archive)
    assert c.get("/v1/data", headers=h).json()["tables"]["transactions"]["rows"] > 40_000
    assert c.get("/v1/campaigns/1", headers=h).json()["status"] == "open"
    assert c.post("/v1/scores/refresh", headers=h).status_code == 200  # the signature still checks out
    assert oct(workspace_dir(ws).stat().st_mode)[-3:] == "700"


def test_only_the_newest_backups_are_kept(make_client, tmp_path, monkeypatch):
    monkeypatch.setenv("CUSTINTEL_BACKUP_DIR", str(tmp_path / "backups"))
    make_client()
    made = []
    for i in range(4):
        monkeypatch.setattr(backup, "datetime", _Clock(i))
        made.append(backup.make_backup(keep=2))
    assert backup.list_backups() == [made[3], made[2]]


def test_restore_refuses_a_backup_that_escapes_its_folder(make_client, tmp_path):
    make_client()
    evil = tmp_path / "evil.tar.gz"
    payload = tmp_path / "x.txt"
    payload.write_text("hi")
    with tarfile.open(evil, "w:gz") as tar:
        tar.add(payload, arcname="../../escaped.txt")
    with pytest.raises(tarfile.TarError):
        backup.restore(evil)
    assert not (tmp_path.parent / "escaped.txt").exists()


def test_weekly_email_goes_to_people_who_want_it(trained):
    c, h, ws = trained
    vi, _ = signup(c, "vi@example.com", "Their own shop")
    c.post(f"/v1/workspaces/{ws}/members", json={"email": "vi@example.com", "role": "viewer"}, headers=h)
    c.post("/v1/me/weekly-emails", json={"on": False}, headers=vi)
    control = get_control_plane()
    assert weekly.queue_all(control) == 1
    rows = [r for r in mail.outbox_status(control) if "Who to call" in r.get("subject", "")]
    assert [r["to_email"] for r in rows] == ["ada@example.com"]
    body = weekly.body_for(control, {"id": ws, "name": "Ada Stores"})
    assert "Top 10 to call first" in body and "Win-back: 0 of 16 calls done" in body
    assert "+234" not in body and "@" not in body.split("Open the call list")[0]


def test_jobs_run_each_thing_once_at_its_time(trained):
    def at(*args):
        return datetime(*args, tzinfo=LAGOS)

    assert jobs.due(at(2026, 12, 28, 1, 0), {}) == []                     # Monday 01:00: too early
    assert jobs.due(at(2026, 12, 28, 7, 30), {}) == ["backup", "weekly"]  # Monday 07:30
    assert jobs.due(at(2026, 12, 29, 7, 30), {}) == ["backup"]            # Tuesday: no weekly email
    assert jobs.run_once(at(2026, 12, 28, 7, 30)) == ["backup", "weekly"]
    assert jobs.run_once(at(2026, 12, 28, 9, 0)) == []                    # already done today and this week
    assert len(backup.list_backups()) == 1


class _Clock:
    def __init__(self, n):
        self.n = n

    def now(self, tz=None):
        return datetime(2026, 12, 1 + self.n, tzinfo=timezone.utc)
