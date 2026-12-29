"""The server's regular jobs, in one small loop (run as its own container, see deploy/).

    python -m custintel.jobs

- every 5 minutes: send waiting emails (resets, invitations, weekly emails) and retry failed ones,
  and renewal reminders 7, 3 and 1 days before a paid plan ends (Dec 2026)
- every day at 02:00 Lagos time: back up everything, then check the backup opens (the drill)
- every Monday at 07:00 Lagos time: queue the weekly email

Each job writes when it last ran to a small file beside the accounts database, so a restart doesn't
run a day's job twice. A job that fails is logged and tried again at its next time.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from custintel import backup, billing, mail, weekly
from custintel.auth import get_control_plane
from custintel.config import get_settings

LAGOS = timezone(timedelta(hours=1))  # no daylight saving in Nigeria
log = logging.getLogger("custintel.jobs")


def _state_path() -> Path:
    return get_settings().control_db_path.parent / "jobs-state.json"


def _load() -> dict[str, str]:
    try:
        return json.loads(_state_path().read_text())
    except (FileNotFoundError, ValueError):
        return {}


def _save(state: dict[str, str]) -> None:
    path = _state_path()
    path.write_text(json.dumps(state))
    path.chmod(0o600)


def due(now: datetime, state: dict[str, str]) -> list[str]:
    """Which daily or weekly jobs should run at ``now`` (Lagos time) and haven't yet."""
    out = []
    day = now.strftime("%Y-%m-%d")
    if now.hour >= 2 and state.get("backup") != day:
        out.append("backup")
    week = now.strftime("%G-W%V")
    if now.weekday() == 0 and now.hour >= 7 and state.get("weekly") != week:
        out.append("weekly")
    return out


def run_once(now: datetime | None = None) -> list[str]:
    now = now or datetime.now(LAGOS)
    state = _load()
    ran = []
    control = get_control_plane()
    try:
        if billing.send_renewal_reminders(control, now.timestamp()):
            ran.append("reminders")
    except Exception:  # noqa: BLE001 (a job must not stop the loop)
        log.exception("Renewal reminders failed")
    try:
        mail.send_pending(control)
    except Exception:  # noqa: BLE001 (a job must not stop the loop)
        log.exception("Sending emails failed")
    for job in due(now, state):
        try:
            if job == "backup":
                path = backup.make_backup()
                counts = backup.drill(path)
                log.info("Backup %s checked: %s", path.name, counts)
                state["backup"] = now.strftime("%Y-%m-%d")
            elif job == "weekly":
                log.info("Weekly emails queued: %s", weekly.queue_all(control))
                mail.send_pending(control)
                state["weekly"] = now.strftime("%G-W%V")
            ran.append(job)
        except Exception:  # noqa: BLE001
            log.exception("Job %s failed; it runs again at its next time", job)
    _save(state)
    return ran


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    log.info("Jobs started")
    while True:
        run_once()
        time.sleep(300)


if __name__ == "__main__":
    main()
