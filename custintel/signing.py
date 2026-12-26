"""Sign each saved model, so a model file that was changed or swapped on disk is refused.

A saved model is a Python pickle, and loading a pickle can run code. Only this server writes
model files, into folders only it can read; the signature is a second lock. The key comes from
CUSTINTEL_MODEL_KEY, or is made once and kept beside the control database (readable only by the
server's user).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
from pathlib import Path

from custintel.config import get_settings

_lock = threading.Lock()


class BadSignature(ValueError):
    pass


def _key() -> bytes:
    env = os.getenv("CUSTINTEL_MODEL_KEY", "")
    if env:
        if len(env) < 32:
            raise RuntimeError("CUSTINTEL_MODEL_KEY must be at least 32 characters.")
        return env.encode()
    path = get_settings().control_db_path.parent / "model-signing.key"
    with _lock:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(secrets.token_hex(32))
        return path.read_text().strip().encode()


def sign(data: bytes) -> str:
    return hmac.new(_key(), data, hashlib.sha256).hexdigest()


def verified_bytes(model_path: Path) -> bytes:
    """The model file's bytes, only if its signature matches."""
    sig_path = model_path.with_suffix(model_path.suffix + ".sig")
    data = model_path.read_bytes()
    expected = sig_path.read_text().strip() if sig_path.exists() else ""
    if not expected or not hmac.compare_digest(expected, sign(data)):
        raise BadSignature("The saved model doesn't match its signature, so it wasn't loaded. Train again.")
    return data
