"""Stage 6: the web app is three small files served with a strict page security policy."""

from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "custintel" / "web"


def test_pages_are_served_with_a_strict_policy(make_client):
    c = make_client()
    r = c.get("/")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe" not in csp and "frame-ancestors 'none'" in csp
    assert r.headers["x-frame-options"] == "DENY" and r.headers["referrer-policy"] == "no-referrer"
    js = c.get("/static/app.js")
    assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript")
    assert c.get("/static/app.css").headers["content-type"].startswith("text/css")
    for bad in ("/static/index.html", "/static/..%2Fapi.py", "/static/../api.py", "/static/x.js"):
        assert c.get(bad).status_code == 404
    # The API keeps its own stricter policy.
    assert c.get("/health").headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"


def test_no_inline_scripts_or_html_injection_in_the_app():
    html = (WEB / "index.html").read_text()
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "every script is a file, so the policy can forbid inline ones"
    assert "style=" not in html
    js = (WEB / "app.js").read_text()
    for risky in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert risky not in js, f"{risky} would let customer data run as code"
    assert 'setAttribute("style"' not in js
    assert "localStorage" not in js, "the session token stays in the tab, not on the computer"
    assert re.search(r"https?://(?!localhost)", js.replace("https://wa.me/", "")) is None, "no outside addresses"


def test_every_api_path_the_app_calls_exists(make_client):
    from custintel.api import app

    js = (WEB / "app.js").read_text()
    called = set(re.findall(r'"(/v1/[a-z\-/]+)', js)) | set(re.findall(r"`(/v1/[a-z\-/]+)", js))
    routes = list(app.openapi()["paths"])
    patterns = [re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", p) + "/?$") for p in routes]
    called.discard("/v1/auth/")  # a prefix the app compares against, not a call
    for path in called:
        path = path.rstrip("/")
        assert any(p.match(path) or p.match(path + "/x") for p in patterns), f"the app calls {path}, which doesn't exist"
