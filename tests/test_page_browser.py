"""The page of ``orbis open`` in a real browser (M10, D-033): from the start of a task to the saved file, and
what hostile text, another website or a hasty key can do.

Needs Playwright, which only CI installs; without it these tests are skipped. ``ORBIS_TEST_NEEDS_BROWSER=1``
turns that into a failure. ``ORBIS_TEST_BROWSER_KIND`` picks chromium (as if not set), msedge, firefox or
webkit, and ``ORBIS_TEST_BROWSER`` can name the file of a browser that is already on the computer."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from orbis.contracts import HarnessPolicy
from orbis.errors import ContractError
from orbis.harness import Harness
from orbis.kit import Kit
from orbis.models.scripted import ScriptedAdapter
from orbis.page import PageServer
from orbis.team import AgentRegistry

from .conftest import make_genome, make_task
from .test_page import AGENT, SCRIPT, TASK, run_genesis, team_job

if os.environ.get("ORBIS_TEST_NEEDS_BROWSER"):
    from playwright import sync_api as pw
else:
    pw = pytest.importorskip("playwright.sync_api")

HOSTILE = '<img src=x onerror="window.taken=1"><script>window.taken=1</script>'
ENDED = "() => /^(Done|Failed|Cancelled)/.test(document.title)"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    kind = os.environ.get("ORBIS_TEST_BROWSER_KIND") or "chromium"
    options: dict[str, Any] = {"executable_path": os.environ.get("ORBIS_TEST_BROWSER") or None}
    if kind == "msedge":  # the Edge that is installed on the computer
        kind, options = "chromium", {"channel": "msedge"}
    with pw.sync_playwright() as p:
        browser = getattr(p, kind).launch(**options)
        yield browser
        browser.close()


@pytest.fixture
def server(tmp_path: Path) -> Iterator[PageServer]:
    folder, site = tmp_path / "tasks", tmp_path / "site"
    folder.mkdir()
    site.mkdir()
    (site / "index.txt").write_text("old", encoding="utf-8")
    for name, content in {"agent.yaml": AGENT, "script.yaml": SCRIPT, "task.yaml": TASK}.items():
        (folder / name).write_text(content, encoding="utf-8")
    policy = HarnessPolicy.model_validate({"orbis_policy": "1", "project_roots": {"site": str(site)}})
    state = tmp_path / "state"
    with PageServer(state, kit=Kit(folder, policy, AgentRegistry(), state)) as page:
        yield page
        page.service.desk.stop_all()


@pytest.fixture
def tab(browser: Any, server: PageServer) -> Iterator[Any]:
    """A tab with the page open. At the end: no script error, and nothing was fetched from anywhere else."""
    context = browser.new_context(viewport={"width": 1200, "height": 900})
    page = context.new_page()
    page.set_default_timeout(20_000)
    own, errors, elsewhere = f"http://127.0.0.1:{server.http.port}/", [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def on_console(message: Any) -> None:
        # Not errors of the page: a refused request may be part of a test, and Firefox looks for an icon.
        known = message.text.startswith("Failed to load resource") or "/favicon.ico" in message.text
        if message.type == "error" and not known:
            errors.append(message.text)

    page.on("console", on_console)
    page.on("request", lambda r: None if r.url.startswith((own, "blob:")) else elsewhere.append(r.url))
    yield page
    context.close()
    assert not errors and not elsewhere


def test_from_the_form_to_the_saved_file(tab: Any, server: PageServer, tmp_path: Path) -> None:
    tab.goto(server.link())
    tab.get_by_role("button", name="Start a task").click()
    tab.get_by_label("Task", exact=False).first.select_option(label="Write a new task")
    tab.get_by_label("What shall the agent do?").fill("Greet the world.")
    tab.get_by_label("Which file shall it make?").fill("index.txt")
    tab.get_by_label("What must stand in that file?").fill("hello")
    tab.get_by_label("Or a copy of a whole folder").select_option("site")
    tab.get_by_label("Who answers for the agent?").select_option("script.yaml")
    tab.get_by_role("button", name="Check it").click()
    tab.get_by_text("It costs nothing.").wait_for()
    tab.get_by_role("button", name="Start it").click()
    tab.wait_for_function(ENDED)
    assert tab.title().startswith("Done")
    tab.get_by_role("button", name="Show what the agents wrote").click()
    with tab.expect_download() as download:
        tab.get_by_role("button", name="Download index.txt").click()
    assert Path(download.value.path()).read_text(encoding="utf-8") == "hello world"
    file = tmp_path / "site" / "index.txt"
    assert file.read_text(encoding="utf-8") == "old"
    tab.get_by_role("button", name="Save these changes").click()
    tab.locator("#notice", has_text="Saved into").wait_for()
    assert file.read_text(encoding="utf-8") == "hello world"


# Notes in the page itself when the first "Yes" button appears and when it can be pressed. Asking from outside
# would be too late on a slow computer: the button is off for one second only.
WATCH = """
window.seen = null;
new MutationObserver(() => {
  const yes = [...document.querySelectorAll("button")].find((b) => b.textContent === "Yes, allow this once");
  if (!yes) return;
  window.seen ??= { button: yes, at: performance.now(), off: yes.disabled };
  if (yes === window.seen.button && !yes.disabled) window.seen.after ??= performance.now() - window.seen.at;
}).observe(document, { subtree: true, childList: true, attributes: true, attributeFilter: ["disabled"] });
"""


def test_a_question_waits_for_a_real_answer(tab: Any, server: PageServer) -> None:
    tab.add_init_script(WATCH)
    server.start(team_job())
    tab.goto(server.link())
    yes = tab.get_by_role("button", name="Yes, allow this once")
    yes.wait_for()
    for key in ("Enter", "Space", "y"):
        tab.keyboard.press(key)
    tab.wait_for_function("() => window.seen?.after !== undefined")
    # Whoever clicks in the first second hasn't read it. (Browsers may round their clocks a little.)
    assert tab.evaluate("window.seen.off") and tab.evaluate("window.seen.after") > 900
    assert "Copy numbers exactly" in tab.locator(".question").inner_text()
    for more in (True, False):  # the planner asks for a second team later
        this = tab.locator(f'[data-key="{yes.get_attribute("data-key")}"]')
        yes.click()
        this.wait_for(state="detached")
        if more:
            yes.wait_for()
    tab.wait_for_function(ENDED)
    assert tab.title().startswith("Done")
    assert tab.locator("#map button").count() == 9


def test_the_talk_of_two_agents_can_be_read_at_both(tab: Any, server: PageServer, tmp_path: Path) -> None:
    run_genesis(tmp_path / "state")
    tab.goto(server.link())
    tab.get_by_role("button", name="chair-offers").click()
    tab.locator("#map").get_by_role("button", name="totals").click()
    tab.get_by_text("Asked read-cedar (new:offer-reader):").wait_for()
    tab.locator("#map").get_by_role("button", name="read-cedar").click()
    tab.get_by_text("totals (new:cost-calculator) asked:").wait_for()
    tab.get_by_text("Answer: Both. The offer says: all prices in US dollars.").wait_for()
    if folder := os.environ.get("ORBIS_TEST_PICTURES"):
        tab.screenshot(path=f"{folder}/talk.png", full_page=True)


AT_THE_END = "() => flow && flow.at === flow.total && !flow.playing"


def test_a_finished_task_can_be_watched_again(tab: Any, server: PageServer, tmp_path: Path) -> None:
    run_genesis(tmp_path / "state")
    tab.goto(server.link())
    tab.get_by_role("button", name="chair-offers").click()
    replay = tab.locator('[data-key="replay"]')
    tab.wait_for_function(AT_THE_END)  # a task that has just run is shown from its beginning
    tab.evaluate("window.kept = document.querySelector('#map button')")
    # It goes back to the start, where nobody has been created yet, and the agents then appear one by one.
    replay.click()
    tab.wait_for_function("() => document.querySelectorAll('#map .t-later').length === 8")
    tab.wait_for_function("() => document.querySelectorAll('.comet').length > 0")
    assert replay.inner_text() == "Pause"
    replay.click()
    here = tab.evaluate("flow.at")
    tab.wait_for_timeout(300)
    assert replay.inner_text() == "Play" and tab.evaluate("flow.at") == here
    # Any moment can be chosen, also with the keyboard. The end shows what the task's own record says.
    tab.get_by_role("slider", name="Go to a moment of this task").focus()
    tab.keyboard.press("End")
    assert tab.locator("#map .t-later").count() == 0 and tab.locator("#map button.t-good").count() == 9
    assert tab.locator(".ticks .yes").count() == 3
    # Choosing an agent draws the page again, but not the stage: its movements go on.
    tab.locator("#map").get_by_role("button", name="totals").click()
    assert tab.evaluate("window.kept === document.querySelector('#map button') && window.kept.isConnected")


def test_whoever_wants_no_movement_gets_none(browser: Any, server: PageServer, tmp_path: Path) -> None:
    run_genesis(tmp_path / "state")
    context = browser.new_context(reduced_motion="reduce")
    tab = context.new_page()
    tab.goto(server.link())
    tab.get_by_role("button", name="chair-offers").click()
    tab.locator("#map button").first.wait_for()
    assert tab.evaluate(AT_THE_END)
    tab.locator('[data-key="replay"]').click()  # asked for: the steps, but nothing that moves
    tab.wait_for_function("() => flow.at > 15 && flow.playing")
    assert tab.evaluate("document.getAnimations().filter((a) => !(a instanceof CSSTransition)).length") == 0
    assert tab.locator(".comet, .parcel").count() == 0
    context.close()


def test_what_a_person_can_rely_on_stands_on_the_page(tab: Any, server: PageServer, tmp_path: Path) -> None:
    run_genesis(tmp_path / "state")
    tab.goto(server.link())
    tab.get_by_role("button", name="chair-offers").click()
    for fact in ("3 of 3 checks passed", "The record is intact", "2 of 2 requests approved"):
        tab.locator(".trust", has_text=fact).wait_for()


def test_stopping_takes_two_presses(tab: Any, server: PageServer) -> None:
    server.start(team_job())
    tab.goto(server.link())
    tab.locator(".question").wait_for()
    tab.get_by_role("button", name="Stop this task").click()
    tab.get_by_role("button", name="Let it work").click()
    assert tab.locator(".question").count() == 1
    tab.get_by_role("button", name="Stop this task").click()
    tab.get_by_role("button", name="Stop it", exact=True).click()
    tab.wait_for_function(ENDED)
    assert tab.title().startswith("Cancelled") and tab.locator(".question").count() == 0


def test_hostile_text_is_only_text(tab: Any, server: PageServer, tmp_path: Path) -> None:
    file = "<img src=x onerror=window.taken=1>.txt"
    call = {"name": "write_file", "arguments": {"path": file, "content": HOSTILE}}
    with Harness(state_dir=tmp_path / "state") as h:
        h.run(
            make_task(objective=HOSTILE, requirements=[HOSTILE]),
            make_genome(purpose=HOSTILE, instructions=HOSTILE),
            adapter=ScriptedAdapter([{"text": HOSTILE, "tool_calls": [call]}, {"text": HOSTILE}]),
        )
    broken = f"orbis_task: '1'\nobjective: {HOSTILE!r}\nnonsense: {HOSTILE!r}\n"
    (tmp_path / "tasks" / "broken.yaml").write_text(broken, encoding="utf-8")
    tab.goto(server.link())
    tab.locator(".tasks button").click()
    tab.get_by_role("button", name="Show what the agents wrote").click()
    for summary in tab.locator("summary").all():
        summary.click()
    assert tab.get_by_text(file).count() and tab.get_by_text(HOSTILE).count() > 2
    tab.get_by_role("button", name="ORBIS").click()
    tab.get_by_role("button", name="Start a task").click()
    tab.get_by_text("Files that can't be used").click()
    tab.wait_for_timeout(300)
    assert tab.evaluate("window.taken") is None
    assert tab.locator("img, main script, iframe").count() == 0


def test_the_keyboard_alone_is_enough_and_keeps_its_place(tab: Any, server: PageServer) -> None:
    tab.goto(server.link())
    tab.get_by_role("button", name="Start a task").wait_for()

    def go_to(name: str) -> None:
        for _ in range(40):
            tab.keyboard.press("Tab")
            here = """(() => { const e = document.activeElement;
              return e === document.body ? "" : (e.closest("label") || e).innerText; })()"""
            if name in tab.evaluate(here):
                return
        raise AssertionError(f"Tab never reaches {name!r}")

    go_to("Start a task")
    tab.keyboard.press("Enter")
    tab.locator("form").wait_for()
    go_to("Who answers for the agent?")
    tab.keyboard.press("ArrowDown")
    go_to("Check it")
    tab.keyboard.press("Enter")
    tab.get_by_text("This is what will start").wait_for()
    go_to("Start it")
    tab.keyboard.press("Enter")
    tab.wait_for_function(ENDED)
    assert tab.title().startswith("Done")
    go_to("writer")
    tab.keyboard.press("Enter")  # draws the page again
    assert "writer" in tab.evaluate("document.activeElement.innerText")


def test_an_agent_without_a_model_needs_answers_written_in_advance(tab: Any, server: PageServer) -> None:
    tab.goto(server.link())
    tab.get_by_role("button", name="Start a task").click()
    tab.get_by_label("Who answers for the agent?").select_option("")
    tab.get_by_role("button", name="Check it").click()
    tab.locator(".look", has_text="has no AI model of its own").wait_for()
    assert tab.get_by_role("button", name="Start it").count() == 0


def test_an_example_brings_its_answers_along(tab: Any, server: PageServer) -> None:
    """The first person who tried the page started its example on an AI model that wasn't installed."""
    tab.goto(server.link())
    tab.get_by_role("button", name="Start a task").click()
    answers = tab.get_by_label("Who answers for the agent?")
    assert answers.input_value() == "script.yaml"
    task = tab.get_by_label("Task", exact=False).first
    task.select_option(label="Write a new task")
    assert answers.input_value() == ""  # they wouldn't fit
    task.select_option("task.yaml")
    assert answers.input_value() == "script.yaml"
    answers.select_option("")
    task.select_option(label="Write a new task")
    task.select_option("task.yaml")
    assert answers.input_value() == ""  # a person's own choice stays


def test_an_installed_ai_model_is_chosen_with_a_click(
    tab: Any, server: PageServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    offered = {
        "models": [{"name": "ollama/able:4b", "size": 2_500_000_000, "tools": True, "free": True}],
        "why": "",
        "here": ["ollama"],
    }
    kit = server.service.kit
    assert kit is not None
    monkeypatch.setattr(kit, "models", lambda: offered)
    sent: list[Any] = []

    def prepare(wish: Any) -> Any:
        sent.append(wish)
        raise ContractError("that is all this test wants to know")

    monkeypatch.setattr(kit, "prepare", prepare)
    tab.goto(server.link())
    tab.get_by_role("button", name="Start a task").click()
    answers = tab.get_by_label("Who answers for the agent?")
    tab.locator("option", has_text="able:4b, 2.5 GB (free)").wait_for(state="attached")
    assert answers.input_value() == "script.yaml"
    tab.get_by_label("Task", exact=False).first.select_option(label="Write a new task")
    assert answers.input_value() == "model:ollama/able:4b"  # this agent has no model of its own
    tab.get_by_text("on your computer does the work. It is free.").wait_for()
    tab.get_by_label("Task", exact=False).first.select_option("task.yaml")
    answers.select_option("model:ollama/able:4b")
    tab.get_by_role("button", name="Check it").click()
    tab.get_by_text("that is all this test wants to know").wait_for()
    assert sent == [{"agent": "agent.yaml", "model": "ollama/able:4b", "task": "task.yaml"}]


def test_the_line_at_the_bottom_is_on_every_view(tab: Any, server: PageServer) -> None:
    star = tab.get_by_role("link", name="Star on GitHub")
    tab.goto(server.link())
    tab.get_by_role("button", name="Start a task").click()
    assert star.is_visible()
    tab.get_by_role("button", name="Check it").click()
    tab.get_by_role("button", name="Start it").click()
    tab.wait_for_function(ENDED)
    assert star.is_visible()
    tab.get_by_role("button", name="ORBIS").click()
    tab.locator(".tasks button").wait_for()
    assert star.is_visible() and star.get_attribute("rel") == "noopener noreferrer"
    assert tab.get_by_role("link", name="Buy me a coffee").is_visible()
    assert tab.get_by_role("link", name="Follow on X").is_visible()
    assert tab.get_by_role("link", name="Contribute").is_visible()


def test_every_button_has_a_name_and_nothing_scrolls_sideways_on_a_phone(
    tab: Any, server: PageServer
) -> None:
    tab.set_viewport_size({"width": 360, "height": 740})

    def look() -> None:
        assert tab.evaluate("document.documentElement.scrollWidth") <= 360
        for button in tab.get_by_role("button").all():
            assert (button.get_attribute("aria-label") or button.inner_text()).strip()

    server.start(team_job())
    tab.goto(server.link())
    tab.locator(".question").wait_for()
    look()
    tab.get_by_role("button", name="ORBIS").click()
    tab.locator(".tasks button").wait_for()
    look()
    tab.get_by_role("button", name="Start a task").click()
    tab.locator("form").wait_for()
    look()


def test_a_used_link_opens_nothing_in_another_browser(browser: Any, server: PageServer) -> None:
    link = server.link()
    first, second = browser.new_context().new_page(), browser.new_context().new_page()
    first.goto(link)
    first.get_by_text("No tasks yet").wait_for()
    assert "#" not in first.url  # the code is gone from the address
    second.goto(link)
    second.locator("#notice", has_text="isn't connected").wait_for()
    assert second.locator("main").inner_text() == ""


def test_another_website_can_neither_read_nor_frame_the_page(browser: Any, server: PageServer) -> None:
    class Evil(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(f"<iframe src='http://127.0.0.1:{server.http.port}/'></iframe>".encode())

        def log_message(self, *args: Any) -> None:
            pass

    evil = HTTPServer(("127.0.0.1", 0), Evil)
    threading.Thread(target=evil.serve_forever, daemon=True).start()
    try:
        page, asked = browser.new_context().new_page(), []
        page.on("request", lambda r: asked.append(r.url))
        page.goto(f"http://127.0.0.1:{evil.server_port}/")
        page.wait_for_timeout(500)
        orbis = [url for url in asked if url.startswith(f"http://127.0.0.1:{server.http.port}/")]
        assert orbis == [f"http://127.0.0.1:{server.http.port}/"]  # shown, it would ask for its script too
        # Even with the real key, which it can't know.
        got = page.evaluate(
            """async ([address, key]) => {
                 const tries = [["GET", "/api/tasks"], ["POST", "/api/start"]].map(([method, path]) =>
                   fetch(address + path, { method, headers: { Authorization: `Bearer ${key}` } })
                     .then(() => "read", () => "refused"));
                 return Promise.all(tries);
               }""",
            [f"http://127.0.0.1:{server.http.port}", server.service.key],
        )
        assert got == ["refused", "refused"]
    finally:
        evil.shutdown()
        evil.server_close()
