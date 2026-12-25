"""M11: an agent of a created team asks the one whose work it builds on. The answer comes from that agent's
own conversation, the one who asks pays, and nothing here can widen what an agent may do."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from orbis.contracts import HarnessPolicy, document_data
from orbis.errors import ModelError
from orbis.live import LiveView
from orbis.models import ToolResultsMessage
from orbis.models.base import AssistantMessage, ModelRequest, ModelResponse, UserMessage
from orbis.models.recording import ReplayAdapter
from orbis.models.scripted import ScriptedAdapter
from orbis.trace import render

from .conftest import make_genome
from .test_delegation import DONE, call, turn, write
from .test_genesis import Genesis, child, events, new, piece, planner, planner_task, team, told, works
from .test_genesis_replay_resume import random_team, unordered
from .test_team_replay_resume import everything

ASKED = turn(call("ask_teammate", piece="a", question="Which year is it from?"))
FORM = turn(team(piece("a"), piece("out", needs=["a"])))
OUT = turn(write("out.txt", "made by out"))


def answer(text: str = "From 2019.", to: str = "out", n: int = 1, **turn_: Any) -> dict[str, Any]:
    return {"agent": "new:reader", "piece": f"{to}?{n}", "turns": [turn(text=text, **turn_)]}


def asking(tmp_path: Path, **settings: Any) -> Genesis:
    return Genesis(tmp_path, **{"max_questions": 2, **settings})


def asker(g: Genesis, result: Any, id_: str = "out") -> list[Any]:
    return list(g.harness.store.events(child(g, result, id_).run_id))


def last_result(request: ModelRequest) -> str:
    message = next(m for m in reversed(request.messages) if isinstance(m, ToolResultsMessage))
    return message.results[-1].content


def of(g: Genesis, objective: str) -> list[ModelRequest]:
    """The model calls of the piece with this objective, answers it gave included."""
    return [
        r
        for r in g.requests
        if isinstance(r.messages[0], UserMessage) and f"Objective: {objective}" in r.messages[0].text
    ]


# --------------------------------------------------------------------------------- the normal case


def test_an_agent_asks_the_one_it_builds_on_and_uses_the_answer(tmp_path: Path) -> None:
    g = asking(tmp_path)
    result = g.run([FORM, DONE], [works("a"), works("out", ASKED, OUT), answer()])
    assert result.succeeded, result.reason

    first, _, asked = of(g, "Do a.")
    # The asked agent sees its own whole conversation, and the question at the end of it.
    assert asked.system == first.system and asked.tools == first.tools
    assert asked.messages[: len(first.messages)] == first.messages
    before, question = asked.messages[-2:]
    assert isinstance(before, AssistantMessage) and before.text == "a is done."
    assert isinstance(question, UserMessage)
    assert "Which year is it from?" in question.text and 'trust="untrusted"' in question.text
    assert "'out'" in question.text and "not from a person" in question.text

    start, after, *_ = of(g, "Do out.")
    assert "ask_teammate" in [t.name for t in start.tools] and "ask_teammate" not in [
        t.name for t in first.tools
    ]
    assert isinstance(start.messages[0], UserMessage) and "ask_teammate, 2 time(s)" in start.messages[0].text
    assert "From 2019." in last_result(after) and 'trust="untrusted"' in last_result(after)

    kinds = [e.type for e in asker(g, result)]
    assert kinds.index("question.asked") < kinds.index("question.answered") < kinds.index("tool.completed")
    trace = render(child(g, result, "out"), asker(g, result))
    assert "Which year is it from?" in trace and "From 2019." in trace


def test_the_one_who_asks_pays_and_the_sums_agree(tmp_path: Path) -> None:
    g = asking(tmp_path)
    children = [works("a"), works("out", ASKED, OUT), answer(input_tokens=700, output_tokens=30)]
    result = g.run([FORM, DONE], children)
    a, out = child(g, result, "a"), child(g, result, "out")
    assert a.usage["steps"] == 2 and out.usage["steps"] == 4  # asking, the answer, writing, done
    paid = [e.payload for e in asker(g, result) if e.type in ("model.response", "question.answered")]
    assert sum(p["input_tokens"] for p in paid) == out.usage["input_tokens"] > 700
    assert sum(p["output_tokens"] for p in paid) == out.usage["output_tokens"] > 30
    assert sum(p["cost_usd"] for p in paid) == pytest.approx(out.cost_usd, abs=1e-5)
    root = g.harness.store.get_run(result.run_id)
    assert root.usage["steps"] == 2 + 2 + 4


def test_the_live_view_shows_the_talk_and_counts_it(tmp_path: Path) -> None:
    g = asking(tmp_path)
    view = LiveView("test")
    adapter = ScriptedAdapter([FORM, DONE], children=[works("a"), works("out", ASKED, OUT), answer()])
    said: list[str] = []

    def see(event: Any) -> None:
        view.update(event)
        if event.type.startswith("question."):
            said.extend(f"{name}: {text}" for name, text in list(view.latest)[-1:])

    result = g.harness.run(planner_task(), planner(), adapter=adapter, on_event=see)
    assert result.succeeded
    assert said == ["new:reader: asks a: Which year is it from?", "new:reader: answers: From 2019."]
    rows = view.rows.values()
    root = g.harness.store.get_run(result.run_id)
    assert sum(r.turns for r in rows) == root.usage["steps"]
    assert sum(r.tokens for r in rows) == root.usage["input_tokens"] + root.usage["output_tokens"]


def test_every_question_starts_from_the_same_point(tmp_path: Path) -> None:
    g = asking(tmp_path)
    again = turn(call("ask_teammate", piece="a", question="And which month?"))
    result = g.run([FORM, DONE], [works("a"), works("out", ASKED, again, OUT), answer(), answer("May.", n=2)])
    assert result.succeeded
    *_, one, two = of(g, "Do a.")
    assert one.messages[:-1] == two.messages[:-1]
    assert "Which year" not in str(two.messages) and "2019" not in str(two.messages)


# ------------------------------------------------------------------------------------- what is refused


def refusal_of(g: Genesis, form: Any, *turns: dict[str, Any], answers: Any = ()) -> str:
    """Why the only refused call of the asking agent was refused. It finishes its work all the same."""
    others = [works("b", agent="new:counter")]
    result = g.run([form, DONE], [works("a"), works("out", *turns), *others, *answers])
    assert result.succeeded, result.reason
    denied = [e.payload["reason"] for e in asker(g, result) if e.type == "tool.denied"]
    assert len(denied) == 1
    return str(denied[0])


def test_without_the_policy_nobody_can_ask(tmp_path: Path) -> None:
    assert "'ask_teammate' is not permitted" in refusal_of(
        asking(tmp_path, max_questions=0), FORM, ASKED, OUT
    )


def test_an_old_policy_keeps_its_fingerprint() -> None:
    settings = {"planners": ["planner"], "template": {"model": {"provider": "scripted", "model": "scripted"}}}
    assert (
        "max_questions" not in document_data(HarnessPolicy.model_validate({"genesis": settings}))["genesis"]
    )
    more = HarnessPolicy.model_validate({"genesis": {**settings, "max_questions": 1}})
    assert document_data(more)["genesis"]["max_questions"] == 1


def test_only_agents_it_builds_on_can_be_asked(tmp_path: Path) -> None:
    form = turn(team(piece("a"), piece("b", new_agent=new("counter")), piece("out", needs=["a"])))
    wrong = turn(call("ask_teammate", piece="b", question="Hello?"))
    assert "only ['a']" in refusal_of(asking(tmp_path), form, wrong, OUT)


@pytest.mark.parametrize("name", ["new:reader", "reader", "a.txt", "orbis-notes/a.txt"])
def test_a_teammate_can_be_called_by_the_name_of_its_agent_or_note(tmp_path: Path, name: str) -> None:
    g = asking(tmp_path)
    question = turn(call("ask_teammate", piece=name, question="Which year is it from?"))
    result = g.run([FORM, DONE], [works("a"), works("out", question, OUT), answer()])
    assert result.succeeded, result.reason
    asked = [e.payload for e in asker(g, result) if e.type == "question.asked"]
    assert [e["piece"] for e in asked] == ["a"]


@pytest.mark.parametrize("name", ["new:reader", "reader", "A", "a/b", "out", "", "a.txt.txt"])
def test_a_name_that_fits_two_teammates_or_none_is_refused(tmp_path: Path, name: str) -> None:
    g = asking(tmp_path)
    form = turn(team(piece("a"), piece("b", agent="new:reader"), piece("out", needs=["a", "b"])))
    wrong = turn(call("ask_teammate", piece=name, question="Hello?"))
    result = g.run([form, DONE], [works("a"), works("b"), works("out", wrong, OUT)])
    assert result.succeeded, result.reason
    denied = [e.payload["reason"] for e in asker(g, result) if e.type == "tool.denied"]
    assert len(denied) == 1 and "Give one of these as piece" in denied[0]


def test_an_agent_that_builds_on_nobody_has_no_such_tool(tmp_path: Path) -> None:
    form = turn(team(piece("a"), piece("out")))
    assert "is not permitted" in refusal_of(asking(tmp_path), form, ASKED, OUT)


def test_the_number_of_questions_is_limited(tmp_path: Path) -> None:
    g = asking(tmp_path, max_questions=1)
    assert "the most the policy allows" in refusal_of(g, FORM, ASKED, ASKED, OUT, answers=[answer()])


def test_the_last_turn_is_kept_for_finishing(tmp_path: Path) -> None:
    form = turn(team(piece("a"), piece("out", needs=["a"], limits={"steps": 3})))
    assert "one turn left" in refusal_of(asking(tmp_path), form, OUT, ASKED)


def test_an_answer_may_use_at_most_half_of_what_is_left(tmp_path: Path) -> None:
    long = {
        "agent": "new:reader",
        "piece": "a",
        "turns": [*works("a")["turns"][:1], turn(text="a", input_tokens=5000)],
    }
    form = turn(team(piece("a"), piece("out", needs=["a"], limits={"tokens": 9000})))
    g = asking(tmp_path / "live")
    result = g.run([form, DONE], [long, works("out", ASKED, OUT)], record=True)
    assert result.succeeded and result.recording is not None
    again = asking(tmp_path / "again").harness
    replay = again.run(planner_task(), planner(), adapter=ReplayAdapter.from_file(result.recording))
    assert replay.succeeded, replay.reason  # the recording knows nothing of a question that was refused
    denied = [e.payload["reason"] for e in asker(g, result) if e.type == "tool.denied"]
    assert len(denied) == 1 and "more than half of the budget" in denied[0]


@pytest.mark.parametrize("where", ["template", "task", "agent"])
def test_nobody_can_grant_it_in_a_file(tmp_path: Path, where: str) -> None:
    tools = ["read_file", "write_file", "create_team", "ask_teammate"]
    template = {
        "model": {"provider": "scripted", "model": "scripted"},
        "tools": ["read_file", "ask_teammate"],
    }
    g = asking(tmp_path, **({"template": template} if where == "template" else {}))
    result = g.run(
        [DONE],
        genome=planner(tools=tools) if where == "agent" else None,
        **({"allowed_tools": tools} if where == "task" else {}),
    )
    assert result.status == "rejected" and "ask_teammate" in result.reason


def test_a_policy_that_lists_its_tools_must_list_this_one(tmp_path: Path) -> None:
    tools = ["read_file", "write_file", "create_team"]
    result = asking(tmp_path / "1", policy={"allowed_tools": tools}).run([DONE])
    assert result.status == "rejected" and "genesis.max_questions needs 'ask_teammate'" in result.reason
    g = asking(tmp_path / "2", policy={"allowed_tools": [*tools, "ask_teammate"]})
    assert g.run([FORM, DONE], [works("a"), works("out", ASKED, OUT), answer()]).succeeded


def test_the_person_is_told_that_agents_may_ask(tmp_path: Path) -> None:
    g = asking(tmp_path, ask_first=True)
    seen: list[str] = []

    def yes(request: Any) -> bool:
        seen.append("\n".join(request.details))
        return True

    assert g.run([FORM, DONE], [works("a"), works("out", ASKED, OUT), answer()], approver=yes).succeeded
    assert "up to 2 question(s), from its own part" in seen[0]


# ---------------------------------------------------------------------------------- asking the planner

ASK_PLANNER = turn(call("ask_teammate", piece="planner", question="Which year do you mean?"))


def test_every_agent_can_ask_the_planner(tmp_path: Path) -> None:
    g = asking(tmp_path / "live", ask_planner=True)
    plan = turn(
        call("read_file", path="missing.txt"),
        *turn(team(piece("a"), piece("out", needs=["a"])))["tool_calls"],
        call("read_file", path="later.txt"),
        text="I split it in two.",
    )
    children = [
        works("a", ASK_PLANNER, turn(write("a.txt", "a"))),
        works("out", ASK_PLANNER, ASKED, OUT),
        {**answer("2019.", to="a"), "agent": "planner"},
        {**answer("The last one."), "agent": "planner"},
        answer(n=2),
    ]
    result = g.run([plan, DONE], children, record=True)
    assert result.succeeded, result.reason

    planning = [r for r in g.requests if "create_team" in [t.name for t in r.tools]]
    first, *asked, end = planning
    assert len(asked) == 2 and {r.system for r in asked} == {first.system}
    for request in asked:
        # The plan is in it, every tool call has a result, and the question comes last.
        assert request.messages[: len(first.messages)] == first.messages
        reply, results, question = request.messages[len(first.messages) :]
        assert isinstance(reply, AssistantMessage) and reply.text == "I split it in two."
        assert isinstance(results, ToolResultsMessage)
        assert [r.call_id for r in results.results] == [c.id for c in reply.tool_calls]
        assert [r.content for r in results.results][1:] == ["Not finished yet."] * 2
        assert isinstance(question, UserMessage) and "Which year do you mean?" in question.text
        assert "not change the plan" in question.text and "passed its checks" not in question.text
    # The planner goes on as if nobody had asked.
    assert "Which year" not in str(end.messages) and "The last one." not in str(end.messages)

    start, after, *_ = of(g, "Do a.")
    assert isinstance(start.messages[0], UserMessage)
    assert "planner (who made this team" in start.messages[0].text and "2019." in last_result(after)

    again = asking(tmp_path / "again", ask_planner=True)
    assert result.recording is not None
    replay = again.harness.run(planner_task(), planner(), adapter=ReplayAdapter.from_file(result.recording))
    assert replay.succeeded, replay.reason
    assert unordered(everything(g.harness, result)) == unordered(everything(again.harness, replay))


def test_the_planner_can_be_asked_only_if_the_policy_says_so(tmp_path: Path) -> None:
    assert "only ['a']" in refusal_of(asking(tmp_path), FORM, ASK_PLANNER, OUT)


def test_no_piece_can_take_the_planners_name(tmp_path: Path) -> None:
    form = turn(team(piece("planner"), piece("out", needs=["planner"])))
    g = asking(tmp_path / "1", ask_planner=True)
    result = g.run([form, FORM, DONE], [works("a"), works("out", OUT)])
    assert result.succeeded
    denied = [p["reason"] for p in events(result, "tool.denied")]
    assert len(denied) == 1 and "no piece can be called 'planner'" in denied[0]
    assert asking(tmp_path / "2").run([form, DONE], [works("planner"), works("out", OUT)]).succeeded


def test_asking_the_planner_needs_a_number_of_questions(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="ask_planner needs max_questions"):
        asking(tmp_path, max_questions=0, ask_planner=True)


def test_the_person_is_told_that_agents_may_ask_the_planner(tmp_path: Path) -> None:
    g = asking(tmp_path, ask_first=True, ask_planner=True)
    seen: list[str] = []

    def no(request: Any) -> bool:
        seen.append("\n".join(request.details))
        return False

    g.run([FORM, turn(team(piece("out"))), DONE], approver=no)
    assert "Each may ask those it comes after and the planner up to 2 question(s)" in seen[0]
    assert "Each may ask the planner up to 2 question(s)" in seen[1]


# ---------------------------------------------------------------------------- answers that go wrong


@pytest.mark.parametrize(
    "turn_",
    [
        {"text": "", "tool_calls": [{"name": "write_file", "arguments": {"path": "a.txt", "content": "x"}}]},
        {"text": "  "},
        {"text": "I won't.", "stop_reason": "refusal"},
    ],
)
def test_no_answer_is_not_the_end(tmp_path: Path, turn_: dict[str, Any]) -> None:
    g = asking(tmp_path)
    bad = {"agent": "new:reader", "piece": "out?1", "turns": [turn_]}
    result = g.run([FORM, DONE], [works("a"), works("out", ASKED, OUT), bad])
    assert result.succeeded, result.reason
    _, after, *_ = of(g, "Do out.")
    assert "There is no answer from a" in last_result(after)
    answered = [e.payload for e in asker(g, result) if e.type == "question.answered"]
    assert [p["answered"] for p in answered] == [False] and answered[0]["problem"]
    # What the asked agent wanted to do instead was not done.
    files = [e.type for e in g.harness.store.events(child(g, result, "a").run_id)]
    assert files.count("tool.completed") == 1


class Breaks(ScriptedAdapter):
    """Fails when it is asked a question."""

    def for_child(self, agent: str, piece: str | None = None) -> ScriptedAdapter:
        adapter = super().for_child(agent, piece)
        adapter.__class__ = Broken if piece is not None and "?" in piece else Breaks
        return adapter


class Broken(ScriptedAdapter):
    def complete(self, request: ModelRequest, *, timeout: float) -> ModelResponse:
        raise ModelError("the line is dead")


def test_a_model_that_fails_is_no_answer_and_replays_the_same(tmp_path: Path) -> None:
    live, again = asking(tmp_path / "live"), asking(tmp_path / "again")
    adapter = Breaks([FORM, DONE], children=[works("a"), works("out", ASKED, OUT), answer()])
    first = live.harness.run(planner_task(), planner(), adapter=adapter, record=True)
    assert first.succeeded and first.recording is not None
    problems = [e.payload.get("problem") for e in asker(live, first) if e.type == "question.answered"]
    assert problems == ["the line is dead"]
    second = again.harness.run(planner_task(), planner(), adapter=ReplayAdapter.from_file(first.recording))
    assert second.succeeded, second.reason


# ------------------------------------------------------------------------------------ record and replay


def test_a_recorded_talk_replays_identically(tmp_path: Path) -> None:
    form = turn(
        team(piece("a"), piece("b", needs=["a"], new_agent=new("counter")), piece("out", needs=["a"]))
    )
    slow = {"agent": "new:counter", "piece": "b", "turns": [ASKED, turn(write("b.txt", "b")), DONE]}
    children = [works("a"), slow, works("out", ASKED, OUT), answer(to="b"), answer("From 2020.")]
    live, again = asking(tmp_path / "live"), asking(tmp_path / "again")
    first = live.run([form, DONE], children, record=True)
    assert first.succeeded and first.recording is not None
    second = again.harness.run(planner_task(), planner(), adapter=ReplayAdapter.from_file(first.recording))
    assert second.succeeded, second.reason
    before, after = everything(live.harness, first), everything(again.harness, second)
    assert len(before) == 4 and unordered(before) == unordered(after)
    assert "From 2019." in str(before) and "From 2020." in str(before)


def test_a_changed_question_is_a_divergence(tmp_path: Path) -> None:
    live, again = asking(tmp_path / "live"), asking(tmp_path / "again")
    first = live.run([FORM, DONE], [works("a"), works("out", ASKED, OUT), answer()], record=True)
    assert first.recording is not None
    path = Path(first.recording)
    path.write_text(
        path.read_text(encoding="utf-8").replace("Which year is", "Which month is"), encoding="utf-8"
    )
    second = again.harness.run(planner_task(), planner(), adapter=ReplayAdapter.from_file(path))
    pieces = [p["result"]["reason"] for p in events(second, "delegation.finished")]
    assert any("replay diverged" in reason for reason in [second.reason, *pieces])


def test_an_existing_agent_can_be_asked_too(tmp_path: Path) -> None:
    g = asking(tmp_path)
    form = turn(team(piece("a", agent="writer"), piece("out", needs=["a"])))
    said = {**answer(), "agent": "writer"}
    result = g.run([form, DONE], [works("a", agent="writer"), works("out", ASKED, OUT), said])
    assert result.succeeded and told(g)["pieces"][1]["status"] == "succeeded"
    assert make_genome(name="writer").name in [
        e.payload["agent"] for e in asker(g, result) if e.type == "question.asked"
    ]


# ------------------------------------------------------------------------------------------ at random


@pytest.mark.parametrize("ask_planner", [False, True])
@pytest.mark.parametrize("seed", range(16))
def test_random_talk_stays_inside_the_roots_limits(tmp_path: Path, seed: int, ask_planner: bool) -> None:
    """random_team checks every limit, and that what each agent paid adds up to what the task used."""
    first = random_team(tmp_path / "1", seed, 3, ask_planner)
    assert unordered(first) == unordered(
        random_team(tmp_path / "2", seed, 3, ask_planner)
    )  # whoever is faster


def test_the_random_teams_really_talk(tmp_path: Path) -> None:
    said = "".join(str(random_team(tmp_path / str(seed), seed, questions=3)) for seed in range(16))
    assert said.count("'answered': True") >= 5 and "the most the policy allows" in said
    said = "".join(str(random_team(tmp_path / f"p{seed}", seed, 3, True)) for seed in range(8))
    assert said.count("'piece': 'planner'") >= 5
