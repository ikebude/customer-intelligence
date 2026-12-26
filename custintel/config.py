"""Runtime settings read from environment variables (see .env.example).

Read on every call, not cached, so tests can point each test at its own files.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _path(name: str, default: str) -> Path:
    p = Path(os.environ.get(name, "") or default)
    return p if p.is_absolute() else REPO_ROOT / p


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    allowed_origins: list[str]
    control_db_path: Path
    data_dir: Path
    rate_limit_per_minute: int
    auth_rate_limit_per_minute: int
    allow_signup: bool


def get_settings() -> Settings:
    origins = os.environ.get("ALLOWED_ORIGINS", "") or "http://localhost:5173"
    return Settings(
        allowed_origins=[o.strip() for o in origins.split(",") if o.strip()],
        control_db_path=_path("CONTROL_DB_PATH", "data/control.db"),
        # Each workspace's customers, sales and models live in their own folder under here.
        data_dir=_path("CUSTINTEL_DATA_DIR", "data/workspaces"),
        rate_limit_per_minute=_int("RATE_LIMIT_PER_MINUTE", 300),
        auth_rate_limit_per_minute=_int("AUTH_RATE_LIMIT_PER_MINUTE", 10),
        allow_signup=os.environ.get("ALLOW_SIGNUP", "1").strip().lower() not in ("0", "false", "no"),
    )


def check_settings(settings: Settings) -> list[str]:
    """Plain-language warnings about risky settings, logged once at start-up."""
    warnings: list[str] = []
    if "*" in settings.allowed_origins:
        warnings.append("ALLOWED_ORIGINS contains '*'; list the real web address instead.")
    if settings.rate_limit_per_minute <= 0 or settings.auth_rate_limit_per_minute <= 0:
        warnings.append("A rate limit is 0 or below, which blocks every request it covers.")
    public = os.getenv("CUSTINTEL_PUBLIC_URL", "")
    if public.startswith("http://") and not any(h in public for h in ("localhost", "127.0.0.1")):
        warnings.append("CUSTINTEL_PUBLIC_URL is not https: links in emails would send people to an unencrypted page.")
    if os.getenv("CUSTINTEL_BILLING_ENFORCE", "0").strip() == "1" and not os.getenv(
            "CUSTINTEL_PAYSTACK_SECRET_KEY", "").startswith(("sk_test_", "sk_live_")):
        warnings.append("CUSTINTEL_BILLING_ENFORCE is on but Paystack isn't set up, so nobody can upgrade past a limit.")
    if os.getenv("CUSTINTEL_PAYSTACK_SECRET_KEY", "").startswith("sk_test_") and public.startswith("https://"):
        warnings.append("Paystack is using a test key on a public address: payments won't take real money.")
    if settings.allow_signup and not os.getenv("CUSTINTEL_ADMIN_EMAILS", "").strip():
        warnings.append("Sign-up is open but CUSTINTEL_ADMIN_EMAILS is empty, so nobody can reach the admin side.")
    return warnings
