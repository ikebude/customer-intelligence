"""A real browser goes through the web app: sign up, try the made-up shop, read the scores, start a
campaign, take a call. Runs on GitHub (see .github/workflows/ci.yml):

    pip install playwright==1.66.1 && python -m playwright install --with-deps chromium
    pytest e2e
"""

from __future__ import annotations

import os
import socket
import tempfile
import threading
import time
from pathlib import Path

import pytest

_tmp = Path(tempfile.mkdtemp())
os.environ.update({"CONTROL_DB_PATH": str(_tmp / "control.db"), "CUSTINTEL_DATA_DIR": str(_tmp / "workspaces"),
                   "RATE_LIMIT_PER_MINUTE": "5000", "AUTH_RATE_LIMIT_PER_MINUTE": "100"})

import uvicorn  # noqa: E402
from playwright.sync_api import Page, expect, sync_playwright  # noqa: E402

from custintel.api import app  # noqa: E402

PASSWORD = "correct horse battery"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def base_url():
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def page(base_url):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        pg = context.new_page()
        errors: list[str] = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "401" not in m.text else None)
        pg.on("dialog", lambda d: d.accept())
        pg.base_url = base_url  # type: ignore[attr-defined]
        yield pg
        assert not [e for e in errors if "Content Security Policy" in e], errors
        assert not [e for e in errors if "Uncaught" in e or "TypeError" in e], errors
        browser.close()


def signup(page: Page, email: str, business: str) -> None:
    page.goto(page.base_url + "/")  # type: ignore[attr-defined]
    page.get_by_role("button", name="New here? Create an account").click()
    page.get_by_label("Business name").fill(business)
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Create account").click()
    expect(page.get_by_role("heading", name="Overview")).to_be_visible()


def test_the_whole_journey(page: Page):
    signup(page, "ada@example.com", "Ada Stores")
    page.get_by_role("button", name="Try it with a made-up shop").click()
    expect(page.get_by_text("Customers scored")).to_be_visible(timeout=120_000)
    expect(page.get_by_role("heading", name="Where the money at risk is")).to_be_visible()

    page.get_by_role("link", name="Model", exact=True).click()
    expect(page.get_by_role("heading", name="What it can't do")).to_be_visible()

    page.get_by_role("link", name="Customers", exact=True).click()
    expect(page.get_by_text("scored as of")).to_be_visible()
    page.locator("tbody tr.clickable").first.click()
    expect(page.get_by_role("heading", name="Recent orders")).to_be_visible()

    page.get_by_role("link", name="Call list", exact=True).click()
    with page.expect_download() as dl:
        page.get_by_role("button", name="Download for a spreadsheet").click()
    assert dl.value.suggested_filename.startswith("call-list-")

    page.get_by_role("link", name="Start a campaign").click()
    page.get_by_label("Name", exact=True).fill("Browser test")
    page.get_by_label("How many customers").fill("20")
    page.get_by_role("button", name="Start campaign").click()
    expect(page.get_by_role("heading", name="Browser test")).to_be_visible()
    page.get_by_label("ada@example.com (owner)").check()
    page.get_by_role("button", name="Share out the calls").click()
    expect(page.get_by_text("calls handed out")).to_be_visible()
    page.wait_for_timeout(1500)  # the page reloads its numbers after a short pause

    page.get_by_role("link", name="My calls", exact=True).click()
    first = page.locator(".call").first
    expect(first.locator(".msg")).to_contain_text("Ada Stores")
    first.get_by_label("What happened").select_option("no_answer")
    first.get_by_role("button", name="Save").click()
    expect(page.locator(".call")).to_have_count(15)  # 20 picked, 4 kept aside, one done


def test_customer_data_shows_as_text_never_runs(page: Page):
    signup(page, "bo@example.com", "Bo Foods")
    page.get_by_role("link", name="Your data", exact=True).click()
    sales = "customer,date,amount\n" + "".join(
        f"C{i:03d},2026-0{1 + i % 9}-1{i % 9},{1000 + i}\n" for i in range(300))
    name = '<img src=x onerror="window.pwned=1">'
    customers = f'customer id,name\nC001,"{name}"\n'
    cards = page.locator("section.card")
    for title, body in (("Sales", sales), ("Customer list", customers)):
        card = cards.filter(has=page.get_by_role("heading", name=title, exact=True))
        card.locator("input[type=file]").set_input_files({"name": "f.csv", "mimeType": "text/csv", "buffer": body.encode()})
        card.get_by_role("button", name="Check the file").click()
        expect(card.get_by_text("rows can be saved")).to_be_visible()
        if title == "Customer list":
            expect(card.get_by_role("cell", name=name)).to_be_visible()  # shown as the characters typed
        card.get_by_role("button", name="Save").click()
        expect(card.get_by_text("Saved")).to_be_visible()
        page.wait_for_timeout(1500)  # the page reloads its numbers after a short pause
    assert page.evaluate("window.pwned") is None


def test_phone_layout(page: Page):
    page.set_viewport_size({"width": 390, "height": 844})
    signup(page, "cy@example.com", "Cy Mart")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
