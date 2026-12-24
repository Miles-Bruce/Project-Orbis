"""``orbis open`` (M10 step 1): who gets the page's data, that it can't change anything, and that it shows
what the traces say. How the page itself looks and behaves needs a real browser; see docs/milestone-10.md."""

from __future__ import annotations

import http.client
import json
import re
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from orbis.cli import main
from orbis.contracts import load_genome, load_policy, load_task
from orbis.desk import Job
from orbis.errors import OrbisError
from orbis.harness import Harness, RunResult
from orbis.models.scripted import ScriptedAdapter
from orbis.page import FILES, PageServer, show_task
from orbis.store import Store
from orbis.team import AgentRegistry

from .conftest import EXAMPLES, make_genome, make_task

GENESIS = EXAMPLES / "genesis"
WRITE = {"name": "write_file", "arguments": {"path": "out.txt", "content": "hello"}}


class Browser:
    """What a browser would send, header by header."""

    def __init__(self, page: PageServer) -> None:
        self.page, self.port = page, page.http.port
        self.own = f"http://127.0.0.1:{self.port}"
        self.key = ""

    def send(
        self,
        path: str,
        method: str = "GET",
        token: str | None = None,
        body: str | None = None,
        **headers: str,
    ) -> tuple[int, bytes, Any]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        sent = {name.replace("_", "-"): value for name, value in headers.items()}
        if token is not None:
            sent["Authorization"] = f"Bearer {token}"
        try:
            conn.request(method, path, body, headers=sent)
            answer = conn.getresponse()
            return answer.status, answer.read(), answer.headers
        finally:
            conn.close()

    def enter(self, link: str) -> int:
        status, body, _ = self.send("/api/enter", "POST", link.split("#")[1], Origin=self.own)
        self.key = json.loads(body).get("key", self.key)
        return status

    def answer(self, question: str, content: Any) -> int:
        body = json.dumps(content)
        path = f"/api/questions/{question}"
        return self.send(path, "POST", self.key, body, Origin=self.own)[0]

    def wait(self, run_id: str, until: Callable[[Any], Any]) -> Any:
        """The task as the page shows it, as soon as ``until`` holds for it."""
        end = time.monotonic() + 60
        while time.monotonic() < end:
            shown = self.get(f"/api/tasks/{run_id}")
            if "state" in shown and until(shown):
                return shown
            time.sleep(0.05)
        raise AssertionError(shown)

    def get(self, path: str) -> Any:
        status, body, _ = self.send(path, token=self.key, Sec_Fetch_Site="same-origin")
        assert status == 200, body
        return json.loads(body)


@pytest.fixture
def browser(tmp_path: Path) -> Iterator[Browser]:
    with PageServer(tmp_path) as page:
        b = Browser(page)
        assert b.enter(page.link()) == 200
        yield b


def run_genesis(state: Path, **more: Any) -> RunResult:
    policy = load_policy(GENESIS / "policy.yaml")
    with Harness(state_dir=state, policy=policy, agents=AgentRegistry.load(policy, GENESIS)) as h:
        return h.run(
            load_task(GENESIS / "task.yaml"),
            load_genome(GENESIS / "agents" / "planner.yaml"),
            adapter=ScriptedAdapter.from_file(GENESIS / "script.yaml"),
            **{"approver": lambda _: True, **more},
        )


def run_one(state: Path, steps: list[dict[str, Any]], **task: Any) -> RunResult:
    with Harness(state_dir=state) as h:
        return h.run(make_task(**task), make_genome(), adapter=ScriptedAdapter(steps))


# ------------------------------------------------------------------------------------------- who gets in


def test_the_files_of_the_page_hold_nothing_private_and_allow_nothing_from_outside(browser: Browser) -> None:
    for path in FILES:
        status, body, headers = browser.send(path)
        assert status == 200 and body
        assert browser.key.encode() not in body
        rules = headers["Content-Security-Policy"]
        assert "default-src 'none'" in rules and "frame-ancestors 'none'" in rules
        assert "unsafe" not in rules and "http" not in rules
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["Cache-Control"] == "no-store"
        assert "Access-Control-Allow-Origin" not in headers


def test_the_page_loads_nothing_from_the_internet_and_never_inserts_markup() -> None:
    folder = resources.files("orbis") / "page_files"
    script = (folder / "page.js").read_text(encoding="utf-8")
    everything = "".join((folder / name).read_text(encoding="utf-8") for name, _ in FILES.values())
    addresses = set(re.findall(r"https?://[^\s\"'`)]+", everything))
    assert addresses == {"http://www.w3.org/2000/svg"}  # a name, not an address that is fetched
    for risky in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "DOMParser"):
        assert risky not in script
    assert "@import" not in everything and "url(" not in everything


def test_nothing_is_told_without_the_key(browser: Browser) -> None:
    for token in (None, "", "x" * 43, browser.key[:-1]):
        for path in ("/api/tasks", "/api/tasks/abc", "/api/nothing"):
            assert browser.send(path, token=token)[0] == 401
    assert browser.send("/api/tasks", token=browser.key)[0] == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.example"},
        {"Host": "127.0.0.1:1"},
        {"Origin": "http://evil.example"},
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:1"},
        {"Sec_Fetch_Site": "cross-site"},
        {"Sec_Fetch_Site": "same-site"},
    ],
)
def test_other_pages_get_nothing_even_with_the_key(browser: Browser, headers: dict[str, str]) -> None:
    for path in ("/", "/api/tasks"):
        status, body, _ = browser.send(path, token=browser.key, **headers)
        assert status in (400, 403) and b"tasks" not in body


def test_a_link_works_once_and_a_fresh_one_replaces_it(tmp_path: Path) -> None:
    with PageServer(tmp_path) as page:
        b, first = Browser(page), page.link()
        assert b.send("/api/tasks", token=first.split("#")[1])[0] == 403  # only good for entering
        second = page.link(fresh=True)
        assert b.enter(first) == 401
        assert b.enter(second) == 200
        assert b.enter(second) == 403
        key = b.key
        assert b.enter(page.link(fresh=True)) == 200
        assert b.key == key  # pages that are open already go on working


def test_looking_changes_nothing(browser: Browser, tmp_path: Path) -> None:
    run = run_one(tmp_path, [{"tool_calls": [WRITE]}, {"text": "done"}])
    for path in ("/api/tasks", f"/api/tasks/{run.run_id}", f"/api/tasks/{run.run_id}/changes"):
        assert browser.send(path, "POST", browser.key, Origin=browser.own)[0] == 405
    with Store(tmp_path, read_only=True) as store, pytest.raises(sqlite3.OperationalError, match="readonly"):
        store.request_cancel(run.run_id)


def test_paths_reach_only_tasks(browser: Browser, tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("private", encoding="utf-8")
    for path in ("/../secret.txt", "/secret.txt", "/page_files/page.js", "/%2e%2e/secret.txt"):
        assert browser.send(path)[0] in (400, 401, 404)
    for path in ("/api/tasks/../secret.txt", "/api/tasks/nothing", "/api/tasks/nothing/changes", "/api/x"):
        assert browser.send(path, token=browser.key)[0] == 404


# ----------------------------------------------------------------------------------------- what it shows


def test_no_tasks_yet(browser: Browser) -> None:
    assert browser.get("/api/tasks") == {"tasks": []}


def test_a_team_that_made_its_own_agents(browser: Browser, tmp_path: Path) -> None:
    run = run_genesis(tmp_path)
    (listed,) = browser.get("/api/tasks")["tasks"]  # the pieces are not tasks of their own
    assert (listed["id"], listed["state"], listed["tone"]) == (run.run_id, "Done", "good")
    shown = browser.get(f"/api/tasks/{run.run_id}")
    agents = {a["piece"]: a for a in shown["agents"]}
    assert len(agents) == len(shown["agents"]) == 9
    planner, totals = agents.pop(""), agents["totals"]
    assert planner["root"] and planner["parent"] is None
    assert all(a["parent"] == run.run_id and a["created"] and a["why"] for a in agents.values())
    assert {a["piece"] for a in agents.values() if a["id"] in totals["needs"]} == {
        "read-alder",
        "read-birch",
        "read-cedar",
    }
    assert totals["instructions"] and totals["tools"] and all(c["passed"] for c in totals["checks"])
    assert shown["used"]["tokens"] == sum(a["tokens"] for a in shown["agents"])
    assert shown["problems"] == []
    same = browser.get(f"/api/tasks/{run.run_id}?seen={shown['version']}")
    assert same == {"version": shown["version"], "same": True}
    assert "report.md" in browser.get(f"/api/tasks/{run.run_id}/changes")["files"]


def test_a_team_that_is_still_being_approved_and_then_works(browser: Browser, tmp_path: Path) -> None:
    seen: list[dict[str, Any]] = []

    def answer(_: Any) -> bool:
        (task,) = browser.get("/api/tasks")["tasks"]
        seen.append(browser.get(f"/api/tasks/{task['id']}"))
        return True

    def on_event(event: Any) -> None:
        if event.type == "approval.granted":
            seen.append(browser.get(f"/api/tasks/{event.run_id}"))

    run_genesis(tmp_path, approver=answer, on_event=on_event)
    asking, working = seen[0], seen[1]
    assert (asking["state"], asking["tone"], asking["finished"]) == ("Asks you", "ask", None)
    assert asking["agents"][0]["tone"] == "ask"
    assert working["agents"][0]["tone"] == "work"


def test_a_failed_task_says_why(browser: Browser, tmp_path: Path) -> None:
    run = run_one(tmp_path, [{"text": "I am done, it all worked!"}])
    shown = browser.get(f"/api/tasks/{run.run_id}")
    assert shown["tone"] == "bad" and shown["state"] != "Done"
    (check,) = shown["agents"][0]["checks"]
    assert check["passed"] is False and "out.txt" in check["what"]


def test_a_task_whose_process_is_gone_is_not_shown_as_working(browser: Browser, tmp_path: Path) -> None:
    run = run_one(tmp_path, [{"tool_calls": [WRITE]}, {"text": "done"}])
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    with sqlite3.connect(tmp_path / "orbis.db") as db:
        db.execute("UPDATE runs SET status='running', finished_at=NULL, pid=?", (gone.pid,))
    db.close()
    assert browser.get("/api/tasks")["tasks"][0]["state"] == "Interrupted"
    assert browser.get(f"/api/tasks/{run.run_id}")["state"] == "Interrupted"


def test_a_changed_record_is_shown_as_changed(browser: Browser, tmp_path: Path) -> None:
    run = run_one(tmp_path, [{"tool_calls": [WRITE]}, {"text": "done"}])
    with sqlite3.connect(tmp_path / "orbis.db") as db:
        db.execute("UPDATE events SET payload=replace(payload, 'hello', 'HELLO')")
    db.close()
    assert browser.get(f"/api/tasks/{run.run_id}")["problems"]


def test_texts_of_a_model_arrive_as_text(browser: Browser, tmp_path: Path) -> None:
    nasty = "<img src=x onerror=alert(1)>\x1b[2J\u202egnp.exe"
    call = {"name": "write_file", "arguments": {"path": "a.txt", "content": nasty}}
    run = run_one(tmp_path, [{"text": nasty, "tool_calls": [call]}, {"text": nasty}], objective=nasty)
    for path in ("/api/tasks", f"/api/tasks/{run.run_id}", f"/api/tasks/{run.run_id}/changes"):
        body = json.dumps(browser.get(path), ensure_ascii=False)
        assert "\\u001b" not in body and "\u202e" not in body
    assert "<img" in browser.get(f"/api/tasks/{run.run_id}")["objective"]  # shown, not hidden


def test_a_team_that_points_at_itself_ends(tmp_path: Path) -> None:
    run = run_one(tmp_path, [{"tool_calls": [WRITE]}, {"text": "done"}])
    with sqlite3.connect(tmp_path / "orbis.db") as db:
        payload = json.dumps({"child_run": run.run_id})
        db.execute(
            "UPDATE events SET type='delegation.started', payload=? WHERE seq=(SELECT max(seq) FROM events)",
            (payload,),
        )
    db.close()
    with Store(tmp_path, read_only=True) as store:
        assert show_task(store, run.run_id)["id"] == run.run_id


def test_a_task_that_never_began_has_no_files_to_show(browser: Browser, tmp_path: Path) -> None:
    with Harness(state_dir=tmp_path) as h:
        run = h.run(make_task(allowed_tools=["nothing_like_it"]), make_genome(), adapter=ScriptedAdapter([]))
    assert run.status == "rejected"
    assert browser.get(f"/api/tasks/{run.run_id}/changes")["error"]
    assert browser.get(f"/api/tasks/{run.run_id}")["tone"] == "bad"


# -------------------------------------------------------------------------------- answering and stopping


def team_job(**policy: Any) -> Job:
    p = load_policy(GENESIS / "policy.yaml").model_copy(update=policy)
    return Job(
        load_task(GENESIS / "task.yaml"),
        load_genome(GENESIS / "agents" / "planner.yaml"),
        p,
        AgentRegistry.load(p, GENESIS),
        lambda: ScriptedAdapter.from_file(GENESIS / "script.yaml"),
    )


def reasons(state: Path, run_id: str) -> list[str]:
    with Store(state) as store:
        return [
            str(e.payload["reason"])
            for e in store.events(run_id)
            if e.type.startswith("approval.")
            if "reason" in e.payload
        ]


def test_a_task_from_start_to_end_with_its_questions_answered_on_the_page(
    browser: Browser, tmp_path: Path
) -> None:
    run_id = browser.page.start(team_job())
    asking = browser.wait(run_id, lambda t: t["questions"])
    (first,) = asking["questions"]
    assert (asking["tone"], first["tool"], first["run"]) == ("ask", "create_team", run_id)
    assert any("Copy numbers exactly" in line for line in first["details"])  # all of it, unshortened
    assert browser.get("/api/tasks")["tasks"][0]["tone"] == "ask"
    assert browser.answer(first["id"], {"yes": True}) == 200
    assert browser.answer(first["id"], {"yes": True}) == 409  # each question once
    (second,) = browser.wait(run_id, lambda t: t["questions"])["questions"]
    assert second["id"] != first["id"]
    assert browser.answer(first["id"], {"yes": True}) == 409  # an old button never answers a new question
    assert browser.answer(second["id"], {"yes": True}) == 200
    assert browser.wait(run_id, lambda t: t["finished"])["state"] == "Done"
    assert reasons(tmp_path, run_id) == ["approved on the page"] * 2


def test_no_means_no(browser: Browser, tmp_path: Path) -> None:
    run_id = browser.page.start(team_job())
    (question,) = browser.wait(run_id, lambda t: t["questions"])["questions"]
    assert browser.answer(question["id"], {"yes": False}) == 200
    done = browser.wait(run_id, lambda t: t["finished"] or t["questions"])
    assert len(done["agents"]) == 1  # no team
    assert reasons(tmp_path, run_id)[0] == "denied on the page"
    browser.page.service.desk.stop_all()


def test_silence_means_no(browser: Browser, tmp_path: Path) -> None:
    run_id = browser.page.start(team_job(approval_timeout_seconds=0.5))
    done = browser.wait(run_id, lambda t: t["finished"])
    assert len(done["agents"]) == 1 and not done["questions"]
    assert all("no answer" in r for r in reasons(tmp_path, run_id))


@pytest.mark.parametrize("content", [None, {}, [], {"yes": "true"}, {"yes": 1}, {"yes": None}, "yes"])
def test_only_a_plain_yes_or_no_counts(browser: Browser, content: Any) -> None:
    run_id = browser.page.start(team_job())
    (question,) = browser.wait(run_id, lambda t: t["questions"])["questions"]
    assert browser.answer(question["id"], content) == 400
    assert browser.answer("x" * 22, {"yes": True}) == 409
    path, body = f"/api/questions/{question['id']}", '{"yes": true}'
    assert browser.send(path, "POST", browser.key, body)[0] == 403  # a browser always says where from
    assert browser.send(path, "POST", browser.key, body, Origin="http://evil.example")[0] == 403
    assert browser.send(path, "POST", "x" * 43, body, Origin=browser.own)[0] == 401
    assert browser.get(f"/api/tasks/{run_id}")["questions"] == [question]  # it is still waiting
    browser.page.service.desk.stop_all()


def test_a_stopped_task_takes_its_question_with_it(browser: Browser, tmp_path: Path) -> None:
    run_id = browser.page.start(team_job())
    shown = browser.wait(run_id, lambda t: t["questions"])
    assert shown["can_stop"]
    path = f"/api/tasks/{run_id}/stop"
    assert browser.send(path, "POST", browser.key)[0] == 403
    assert browser.send(path, "POST", browser.key, Origin=browser.own)[0] == 200
    ended = browser.wait(run_id, lambda t: t["finished"])
    assert ended["state"] == "Cancelled" and not ended["questions"] and not ended["can_stop"]
    assert browser.answer(shown["questions"][0]["id"], {"yes": True}) == 409
    assert reasons(tmp_path, run_id) == []


def test_a_question_belongs_to_its_own_task(browser: Browser, tmp_path: Path) -> None:
    first, second = browser.page.start(team_job()), browser.page.start(team_job())
    asks = [browser.wait(r, lambda t: t["questions"])["questions"] for r in (first, second)]
    assert [len(a) for a in asks] == [1, 1] and [a[0]["run"] for a in asks] == [first, second]
    assert browser.answer(asks[0][0]["id"], {"yes": False}) == 200
    assert browser.get(f"/api/tasks/{second}")["questions"] == asks[1]
    browser.page.service.desk.stop_all()


def test_a_task_that_cannot_run_says_why(browser: Browser) -> None:
    def broken() -> Any:
        raise OrbisError("the key SOME_KEY is missing")

    run_id = browser.page.start(replace(team_job(), adapter=broken))
    end = time.monotonic() + 30
    while browser.page.service.desk.running() and time.monotonic() < end:
        time.sleep(0.02)
    status, body, _ = browser.send(f"/api/tasks/{run_id}", token=browser.key)
    assert status == 404 and b"SOME_KEY is missing" in body


def test_the_link_leads_to_the_task_that_was_started(tmp_path: Path) -> None:
    with PageServer(tmp_path) as page:
        b = Browser(page)
        run_id = page.start(team_job())
        body = b.send("/api/enter", "POST", page.link().split("#")[1], Origin=b.own)[1]
        assert json.loads(body)["task"] == run_id
        page.service.desk.stop_all()


# ------------------------------------------------------------------------------------------- the command


def test_a_task_needs_its_agent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--state-dir", str(tmp_path), "open", str(GENESIS / "task.yaml")]) != 0
    assert "--agent" in capsys.readouterr().err


def test_the_command_prints_a_link_that_works(tmp_path: Path) -> None:
    command = [sys.executable, "-u", "-m", "orbis", "--state-dir", str(tmp_path), "open", "--no-browser"]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True)
    try:
        assert process.stdout is not None
        found = None
        for line in process.stdout:
            if found := re.search(r"http://127\.0\.0\.1:(\d+)/#(\S+)", line):
                break
        assert found is not None
        conn = http.client.HTTPConnection("127.0.0.1", int(found[1]), timeout=30)
        conn.request("POST", "/api/enter", headers={"Authorization": f"Bearer {found[2]}"})
        assert conn.getresponse().status == 200
        conn.close()
    finally:
        process.kill()
        process.communicate()
