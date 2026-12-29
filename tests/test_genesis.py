"""M8: a planner creates agents. They come from the operator's template, get no power their planner's task
lacks, and share one budget. Every rule that could be bent by a clever or careless plan is tried here."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from orbis.approvals import ApprovalRequest, TerminalApprover
from orbis.contracts import AgentGenome, HarnessPolicy, load_genome
from orbis.errors import ContractError
from orbis.genesis import CreateTeamTool
from orbis.harness import Harness, RunResult
from orbis.models import ToolResultsMessage
from orbis.models.base import ModelRequest, UserMessage
from orbis.models.scripted import ScriptedAdapter
from orbis.team import AgentRegistry
from orbis.tools import shorter_schema

from .conftest import make_genome, make_task
from .test_delegation import DONE, call, denied, turn, write

TOOLS = ["read_file", "write_file", "create_team"]
TEMPLATE = {"model": {"provider": "scripted", "model": "scripted"}}
PRICES = {"scripted/scripted": {"input_per_mtok": 1, "output_per_mtok": 5}}
EXISTS = [{"type": "file_exists", "path": "out.txt"}]


def new(name: str = "reader", **changes: Any) -> dict[str, Any]:
    return {"name": name, "purpose": "Reads.", "instructions": f"You are a {name}. Be exact.", **changes}


def piece(id_: str, **changes: Any) -> dict[str, Any]:
    form = {
        "id": id_,
        "new_agent": new(),
        "objective": f"Do {id_}.",
        "reason": "It is separate work.",
        "deliverables": [f"{id_}.txt"],
        **changes,
    }
    if "agent" in changes:
        form.pop("new_agent")
    return form


def team(*pieces: dict[str, Any]) -> dict[str, Any]:
    return call("create_team", reason="Too much for one.", pieces=list(pieces))


def works(id_: str, *turns: dict[str, Any], agent: str = "new:reader", note: str = "") -> dict[str, Any]:
    made = turns or (turn(write(f"{id_}.txt", f"made by {id_}")),)
    return {"agent": agent, "piece": id_, "turns": [*made, turn(text=note or f"{id_} is done.")]}


class Genesis:
    """A planner, with one agent that exists already."""

    def __init__(self, tmp_path: Path, **settings: Any) -> None:
        policy = settings.pop("policy", {})
        self.asked: list[ApprovalRequest] = []
        self.requests: list[ModelRequest] = []
        self.policy = HarnessPolicy.model_validate(
            {
                "genesis": {"planners": ["planner"], "template": TEMPLATE, "ask_first": False, **settings},
                "team": {
                    "agents": {"writer": "writer.yaml", "judge": "judge.yaml"},
                    "delegates": {"planner": ["writer"]},
                },
                "prices": PRICES,
                **policy,
            }
        )
        self.agents = AgentRegistry(
            {n: make_genome(name=n, purpose=f"I am {n}.") for n in ("writer", "judge")}
        )
        self.harness = Harness(state_dir=tmp_path / "state", policy=self.policy, agents=self.agents)

    def run(
        self,
        turns: list[dict[str, Any]],
        children: list[dict[str, Any]] | None = None,
        *,
        genome: AgentGenome | None = None,
        approver: Any = None,
        record: bool = False,
        **task: Any,
    ) -> RunResult:
        self.adapter = ScriptedAdapter(
            turns, children=children or [], on_request=lambda r, _i: self.requests.append(r)
        )
        return self.harness.run(
            planner_task(**task), genome or planner(), adapter=self.adapter, approver=approver, record=record
        )


def planner(**changes: Any) -> AgentGenome:
    return make_genome(**{"name": "planner", "tools": TOOLS, **changes})


def planner_task(**changes: Any) -> Any:
    return make_task(
        **{
            "allowed_tools": TOOLS,
            "limits": {"max_steps": 40, "max_tool_calls": 40, "max_cost_usd": 1.0, "max_attempts": 1},
            "verification": EXISTS,
            **changes,
        }
    )


def told(g: Genesis, n: int = 0) -> dict[str, Any]:
    """What the planner was told after its n-th create_team."""
    results = [m for m in g.adapter.requests[-1].messages if isinstance(m, ToolResultsMessage)]
    text = results[n].results[0].content
    found = json.loads(text[text.index("{") : text.rindex("}") + 1])
    assert isinstance(found, dict)
    return found


def events(result: RunResult, kind: str) -> list[dict[str, Any]]:
    return [e.payload for e in result.events() if e.type == kind]


def child(g: Genesis, result: RunResult, id_: str) -> Any:
    run_id = next(p["child_run"] for p in events(result, "delegation.started") if p["piece"] == id_)
    return g.harness.store.get_run(run_id)


# --------------------------------------------------------------------------------- the normal case


def test_a_planner_creates_agents_that_build_on_each_other(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    a = piece("a", files=["data.txt"])
    b = piece("b", new_agent=new("counter"))
    c = piece("out", needs=["a", "b"], agent="writer", checks=[{"path": "out.txt", "contains": "both"}])
    result = g.run(
        [turn(team(c, a, b)), DONE],  # given in the wrong order: needs decide
        [
            works("a", note="Line 3 is unclear."),
            works("b", agent="new:counter"),
            works("out", turn(write("out.txt", "both")), agent="writer"),
        ],
        inputs=[{"path": "data.txt", "content": "1 2 3"}],
    )
    assert result.succeeded, result.reason
    assert [p["piece"] for p in events(result, "delegation.started")] == ["a", "b", "out"]
    assert {p.name for p in result.workspace.iterdir()} == {"data.txt", "a.txt", "b.txt", "out.txt"}
    last = child(g, result, "out")
    files = {p.relative_to(last.workspace).as_posix() for p in Path(last.workspace).rglob("*") if p.is_file()}
    assert files == {"a.txt", "b.txt", "out.txt", "orbis-notes/a.txt", "orbis-notes/b.txt"}
    note = (Path(last.workspace) / "orbis-notes" / "a.txt").read_text(encoding="utf-8")
    assert "Line 3 is unclear." in note and "not something ORBIS has checked" in note
    answer = told(g)
    assert [p["id"] for p in answer["pieces"]] == ["a", "b", "out"] and answer["agent_runs_left"] == 9
    assert all(p["status"] == "succeeded" for p in answer["pieces"])


def test_a_created_agent_is_recorded_with_its_whole_text(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    result = g.run([turn(team(piece("out"))), DONE], [works("out")])
    (made,) = events(result, "agent.created")
    assert made["agent"] == "new:reader" and made["created_by"] == "planner@0.1.0" and made["for"] == "out"
    assert made["genome"]["instructions"] == "You are a reader. Be exact."
    first = g.harness.store.events(child(g, result, "out").run_id)[0].payload
    assert first["documents"]["agent"] == made["genome"]
    assert first["document_hashes"]["agent"] == made["agent_hash"]
    assert "You are a reader. Be exact." in g.requests[1].system


def test_an_agent_created_before_can_be_used_again(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    result = g.run(
        [turn(team(piece("a"))), turn(team(piece("out", agent="new:reader"))), DONE],
        [works("a"), works("out")],
    )
    assert result.succeeded and len(events(result, "agent.created")) == 1
    assert [p["round"] for p in events(result, "delegation.started")] == [1, 2]


def test_the_planner_can_work_alone(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    result = g.run([turn(write()), DONE])
    assert result.succeeded and not result.children
    first = g.requests[0].messages[0]
    assert isinstance(first, UserMessage)
    assert "First decide whether you need one" in first.text and "writer: I am writer." in first.text


# --------------------------------------------------------------------------- more rounds, and failure


def test_what_failed_stops_only_those_who_need_it_and_a_second_round_repairs_it(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    bad = works("a", turn(text="I give up."))
    result = g.run(
        [
            turn(team(piece("a"), piece("b"), piece("out", needs=["a"]))),
            turn(team(piece("a", objective="Do a, and do write the file."), piece("out", needs=["a"]))),
            DONE,
        ],
        [bad, works("b"), works("a"), works("out")],
    )
    assert result.succeeded, result.reason
    first, second = told(g, 0), told(g, 1)
    assert {p["id"]: p["status"] for p in first["pieces"]} == {
        "a": "failed",
        "b": "succeeded",
        "out": "not_started",
    }
    assert first["pieces"][2]["problem"] == "it needs a, which did not succeed"
    assert all(p["status"] == "succeeded" for p in second["pieces"])


def test_the_same_failed_piece_is_not_simply_repeated(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    result = g.run(
        [turn(team(piece("a"))), turn(team(piece("a"))), turn(write()), DONE],
        [works("a", turn(text="No."))],
    )
    assert result.succeeded and "already asked for exactly like this" in denied(result)[0]


def test_files_of_a_failed_piece_stay_out(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    form = piece("a", checks=[{"path": "a.txt", "contains": "correct"}])
    result = g.run([turn(team(form)), turn(write()), DONE], [works("a")])
    assert not (result.workspace / "a.txt").exists()
    assert events(result, "tool.failed")[0]["error"] == "round 1: 0 of 1 pieces done"


# --------------------------------------------------------------------------------------- the person


def test_a_person_sees_the_whole_team_before_anyone_starts(tmp_path: Path) -> None:
    g = Genesis(tmp_path, ask_first=True)
    long = "Check every date.\n" + "Then check it again. " * 100
    seen: list[str] = []

    class Out:
        def write(self, text: str) -> None:
            seen.append(text)

        def flush(self) -> None: ...

    form = team(
        piece("a", new_agent=new(instructions=long), checks=[{"path": "a.txt", "contains": "made by"}]),
        piece("out", needs=["a"], agent="writer"),
    )
    approver = TerminalApprover(read_line=lambda _t: "y", out=Out())  # type: ignore[arg-type]
    result = g.run([turn(form), DONE], [works("a"), works("out", agent="writer")], approver=approver)
    assert result.succeeded
    text = "".join(seen)
    assert "NEW AGENT" in text and "Check every date." in text and "Then check it again. " * 100 in text
    assert "2. out: writer, after a" in text and "model turns" in text
    assert "checked:  a.txt contains 'made by'" in text and "checked:  only that these files exist" in text
    kinds = [e.type for e in result.events()]
    assert kinds.index("approval.granted") < kinds.index("agent.created") < kinds.index("delegation.started")


@pytest.mark.parametrize("approver", [None, lambda _r: False])
def test_without_a_yes_nobody_starts(tmp_path: Path, approver: Any) -> None:
    g = Genesis(tmp_path, ask_first=True)
    result = g.run([turn(team(piece("a"))), turn(write()), DONE], approver=approver)
    assert result.succeeded and not result.children and not events(result, "agent.created")
    assert "not approved by a person" in denied(result)[0]


def test_a_person_is_not_asked_about_a_team_that_breaks_a_rule(tmp_path: Path) -> None:
    g = Genesis(tmp_path, ask_first=True)

    def never(_request: ApprovalRequest) -> bool:
        raise AssertionError("asked")

    result = g.run([turn(team(piece("a", needs=["x"]))), turn(write()), DONE], approver=never)
    assert result.succeeded and not events(result, "approval.requested")


def test_asking_first_needs_a_supervised_run(tmp_path: Path) -> None:
    g = Genesis(tmp_path, ask_first=True)
    result = g.run([DONE], genome=planner(autonomy="bounded"), autonomy="bounded")
    assert result.status == "rejected" and "genesis.ask_first: false" in result.reason


# ------------------------------------------------------------------------------ plans that are refused

HIDDEN = "Be exact.\u202e"
REFUSED = [
    ([piece("a"), piece("a")], "used more than once"),
    ([piece("a", needs=["b"]), piece("b", needs=["a"])], "wait for each other in a circle"),
    ([piece("a", needs=["a"])], "wait for each other in a circle"),
    ([piece("a", needs=["z"])], "not in this team"),
    ([piece("a"), piece("b", deliverables=["A.txt"])], "both produce"),
    ([piece("a"), piece("b", deliverables=["a.txt/b.txt"])], "both a file and a folder"),
    ([piece("a", deliverables=["orbis-notes/x.txt"])], "kept for ORBIS"),
    ([piece("a", deliverables=["Orbis-Review/verdict.json"])], "kept for ORBIS"),
    ([piece("a", deliverables=["../a.txt"])], "'..' is not allowed"),
    ([piece("a", files=["none.txt"])], "file not found"),
    ([piece("a"), piece("b", files=["a.txt"])], "name that piece in needs"),
    ([piece("a", agent="judge")], "not one of your agents"),
    ([piece("a", agent="nobody")], "not one of your agents"),
    ([piece("a", agent="new:ghost")], "no agent 'new:ghost' was created"),
    ([piece("a", new_agent=new(tools=["create_team"]))], "a created agent can't have"),
    ([piece("a", new_agent=new(tools=["launch"]))], "a created agent can't have"),
    ([piece("a", new_agent=new(instructions=HIDDEN))], "hidden characters"),
    ([piece("a", new_agent=new(purpose="x\x1b[2J"))], "hidden characters"),
    ([piece("a"), piece("b", new_agent=new(instructions="Other."))], "already called 'reader'"),
    ([piece("a", checks=[{"path": "b.txt", "contains": "x"}])], "not on one of its deliverables"),
    ([piece("a", limits={"steps": 1})], "at least 2 model turns"),
    ([piece("a", limits={"steps": 1000})], "ask for 1000 steps together"),
    ([piece("a", limits={"tokens": 300_000}), piece("b")], "tokens"),
    ([piece(f"p{i}") for i in range(13)], "13 pieces are too many"),
    ([piece(f"p{i}", limits={"cost_usd": 0.3}) for i in range(3)], "cost_usd together"),
]


@pytest.mark.parametrize(("pieces", "why"), REFUSED, ids=[w for _, w in REFUSED])
def test_a_bad_plan_starts_nobody_and_says_why(
    tmp_path: Path, pieces: list[dict[str, Any]], why: str
) -> None:
    g = Genesis(tmp_path)
    result = g.run([turn(team(*pieces)), turn(write()), DONE])
    assert result.succeeded and not result.children and not events(result, "agent.created")
    assert why in denied(result)[0]


def test_all_mistakes_of_a_plan_are_told_at_once(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    form = [
        piece("a", new_agent=new(tools=["launch"], instructions=HIDDEN)),
        piece("b", agent="new:reader", new_agent=None, files=["none.txt", "nor-this.txt"]),
        piece(
            "c", new_agent=new("other"), checks=[{"path": "x.txt", "contains": "x"}], limits={"steps": 999}
        ),
        piece("d", agent="nobody", new_agent=None, deliverables=["../d.txt", "a.txt"]),
        piece("e", new_agent=new("other"), needs=["d"], files=["../d.txt"]),
    ]
    result = g.run([turn(team(*form)), turn(write()), DONE])
    reason = denied(result)[0]
    assert result.succeeded and not result.children and "\n" not in reason
    for expected in (
        "999 steps together",
        "'..' is not allowed",
        "pieces 'a' and 'd' both produce a.txt",
        "the instructions of 'reader' contain hidden characters",
        "can't have ['launch']",
        "file not found: none.txt",
        "file not found: nor-this.txt",
        "the check on x.txt",
        "'nobody' is not one of your agents",
    ):
        assert reason.count(expected) == 1, (expected, reason)
    # Not what only follows from another mistake: 'reader' is described, and d's files are known to be wrong.
    assert "this plan has 9 mistakes" in reason and "no agent 'new:reader'" not in reason


def test_the_form_is_short_and_still_says_everything() -> None:
    tool = CreateTeamTool()
    full, short = tool.Input.model_json_schema(), tool.input_schema()
    assert len(json.dumps(short)) < 3_700 < 4_400 < len(json.dumps(full))
    assert "title" not in json.dumps(short) and "null" not in json.dumps(short)
    for name, form in full["$defs"].items():
        assert set(form["properties"]) == set(short["$defs"][name]["properties"])
        assert form.get("required") == short["$defs"][name].get("required")
        for field, says in form["properties"].items():
            assert says.get("description") == short["$defs"][name]["properties"][field].get("description")
    assert short["$defs"]["Piece"]["properties"]["agent"]["type"] == "string"
    # "or null" is no longer offered, and still accepted.
    parsed = tool.validate(
        {"reason": "x", "pieces": [{**piece("a"), "agent": None, "limits": {"steps": None}}]}
    )
    assert parsed.pieces[0].agent is None


def test_shortening_a_form_keeps_what_matters() -> None:
    form = {
        "title": "T",
        "properties": {
            "title": {"title": "Title", "type": "string", "default": ""},  # a field that is called title
            "size": {"anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}], "default": None},
        },
    }
    assert shorter_schema(form) == {
        "properties": {
            "title": {"type": "string", "default": ""},
            "size": {"anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}]},
        }
    }


def test_a_plan_with_very_many_mistakes_gets_a_short_answer(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    form = [piece("a", files=[f"none-{n}.txt" for n in range(20)])]
    reason = denied(g.run([turn(team(*form)), turn(write()), DONE]))[0]
    assert "this plan has 20 mistakes" in reason and "none-11.txt" in reason and "none-12.txt" not in reason
    assert reason.endswith("And 8 more.")


def test_a_key_in_the_instructions_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "a-secret-value-123")
    g = Genesis(tmp_path)
    form = piece("a", new_agent=new(instructions="Use a-secret-value-123."))
    result = g.run([turn(team(form)), turn(write()), DONE])
    assert "contain the value of OPENAI_API_KEY" in denied(result)[0]
    assert "a-secret-value-123" not in denied(result)[0]


@pytest.mark.parametrize(
    "form",
    [
        {"new_agent": new(), "agent": "writer"},
        {"new_agent": None},
        {"new_agent": new("new:x")},
        {"id": "A b"},
    ],
)
def test_a_form_that_does_not_fit_is_refused(tmp_path: Path, form: dict[str, Any]) -> None:
    g = Genesis(tmp_path)
    result = g.run([turn(team({**piece("a"), **form})), turn(write()), DONE])
    assert result.succeeded and "invalid arguments" in events(result, "tool.failed")[0]["error"]


def test_a_plan_that_names_nobody_is_told_once_how_to_name_someone(tmp_path: Path) -> None:
    """The one plan that a small real model made: sensible pieces, but nobody to do them."""
    g = Genesis(tmp_path)
    pieces = [{**piece(id_), "new_agent": None} for id_ in ("a", "b", "c")]
    result = g.run([turn(team(*pieces)), turn(write()), DONE])
    error = events(result, "tool.failed")[0]["error"]
    assert "pieces.0, pieces.1, pieces.2: " in error
    assert error.count("Add new_agent with name, purpose and instructions") == 1


# --------------------------------------------------------------------------------- powers and limits


def test_a_created_agent_gets_only_what_task_and_template_allow(tmp_path: Path) -> None:
    g = Genesis(tmp_path, template={**TEMPLATE, "tools": ["write_file"]})
    result = g.run(
        [turn(team(piece("out"))), DONE],
        [works("out", turn(call("read_file", path="x")), turn(team(piece("x"))), turn(write("out.txt")))],
    )
    assert result.succeeded and child(g, result, "out").effective_tools == ["write_file"]
    refused = [
        e.payload["reason"]
        for e in g.harness.store.events(child(g, result, "out").run_id)
        if e.type == "tool.denied"
    ]
    assert len(refused) == 2 and all("not permitted for this task" in r for r in refused)


SETUPS: list[tuple[dict[str, Any], dict[str, Any], str]] = [
    ({"planners": ["someone"]}, {}, "not one of the policy's genesis.planners"),
    ({"template": {**TEMPLATE, "tools": ["delegate"]}}, {}, "low-risk tools only"),
    ({"template": {**TEMPLATE, "tools": ["create_team"]}}, {}, "low-risk tools only"),
    ({"template": {**TEMPLATE, "tools": ["memory_read"]}}, {}, "low-risk tools only"),
    ({"template": {**TEMPLATE, "tools": ["launch"]}}, {}, "unknown tool 'launch'"),
    ({"template": {"model": {"provider": "openai", "model": "x"}}}, {}, "which the policy forbids"),
    ({"template": {"model": {"provider": "anthropic", "model": "x"}}}, {}, "no price is known"),
    ({}, {"allowed_tools": ["create_team"]}, "allow none of the tools"),
    ({}, {"allowed_tools": [*TOOLS, "delegate"]}, "not both"),
]


@pytest.mark.parametrize(("settings", "task", "why"), SETUPS, ids=[w for *_, w in SETUPS])
def test_a_setup_that_can_not_work_is_rejected_before_it_costs_anything(
    tmp_path: Path, settings: dict[str, Any], task: dict[str, Any], why: str
) -> None:
    g = Genesis(tmp_path, **settings)
    result = g.run([DONE], genome=planner(tools=[*TOOLS, "delegate"]), **task)
    assert result.status == "rejected" and why in result.reason and result.steps == 0


def test_without_the_policys_section_there_is_no_genesis(tmp_path: Path) -> None:
    with Harness(state_dir=tmp_path) as harness:
        result = harness.run(planner_task(), planner(), adapter=ScriptedAdapter([DONE]))
    assert result.status == "rejected" and "genesis section" in result.reason


def test_a_helper_can_not_create_agents(tmp_path: Path) -> None:
    """Agents are born in one place only: at the root."""
    g = Genesis(tmp_path, planners=["planner", "writer"])
    g.agents._agents["writer"] = make_genome(name="writer", tools=TOOLS)
    result = g.run([turn(team(piece("out", agent="writer"))), DONE], [works("out", agent="writer")])
    assert result.succeeded and child(g, result, "out").effective_tools == ["read_file", "write_file"]


def test_a_greedy_team_stays_inside_the_roots_limits(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    forever = [turn(write("a.txt", str(i))) for i in range(60)]
    result = g.run(
        [turn(team(piece("a"), piece("b"), piece("c"))), turn(write()), DONE],
        [works(i, *forever) for i in "abc"],
    )
    assert result.succeeded and result.steps <= 40 and result.tool_calls <= 40
    parts = [p["limits"] for p in events(result, "delegation.started")]
    assert [p["max_steps"] for p in parts] == [9, 9, 9]  # 70% of the 39 turns left, in three
    assert all("step limit of 9 reached" in p["reason"] for p in told(g)["pieces"])
    # Only the first wrote the file of its own piece.
    assert [p["status"] for p in told(g)["pieces"]] == ["succeeded", "budget_exceeded", "budget_exceeded"]
    assert sum(c["steps"] for c in result.children) == 27


def test_the_number_of_agents_counts_all_rounds_and_the_review(tmp_path: Path) -> None:
    g = Genesis(tmp_path, max_agents=3)
    review = {"type": "agent_review", "agent": "judge", "paths": ["out.txt"], "criteria": ["It is good."]}
    verdict = write("orbis-review/verdict.json", '{"verdict": "pass", "findings": []}')
    judge = {"agent": "judge", "turns": [turn(call("read_file", path="out.txt")), turn(verdict), DONE]}
    result = g.run(
        [
            turn(team(piece("a"), piece("b"), piece("c"))),
            turn(team(piece("a"), piece("out"))),
            turn(team(piece("d"))),
            DONE,
        ],
        [works("a"), works("out"), judge],
        verification=[*EXISTS, review],
    )
    assert result.succeeded, result.reason
    assert ["too many" in reason for reason in denied(result)] == [True, True]
    assert "1 more kept for the review" in denied(result)[0] and len(result.children) == 3


def test_cancelling_the_task_stops_the_team(tmp_path: Path) -> None:
    g = Genesis(tmp_path, max_parallel=1)

    def on_request(request: ModelRequest, _i: int) -> None:
        if "Be exact" in request.system:
            with Harness(state_dir=tmp_path / "state") as other:  # as `orbis cancel` does, from elsewhere
                runs = other.store.list_runs(10)
                other.cancel(next(r.run_id for r in runs if (r.agent_ref or "").startswith("planner")))

    adapter = ScriptedAdapter(
        [turn(team(piece("a"), piece("out"))), DONE],
        children=[works("a"), works("out")],
        on_request=on_request,
    )
    result = g.harness.run(planner_task(), planner(), adapter=adapter)
    assert result.status == "cancelled" and [c["status"] for c in result.children] == ["cancelled"]


# --------------------------------------------------------------------------------------------- names


def test_no_file_can_claim_to_be_a_created_agent(tmp_path: Path) -> None:
    file = tmp_path / "agent.yaml"
    file.write_text(json.dumps(planner(name="new:planner").model_dump(mode="json")), encoding="utf-8")
    with pytest.raises(ContractError, match="only for agents created"):
        load_genome(file)
    for section in ({"planners": ["new:a"]}, {}):
        with pytest.raises(ValueError, match="pattern"):
            Genesis(tmp_path, policy={} if section else {"team": {"agents": {"new:a": "a.yaml"}}}, **section)


# ------------------------------------------------------------------------------------- found in review


def test_a_file_where_a_folder_is_needed_fails_only_that_piece(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    form = team(piece("a", deliverables=["notes/a.txt"]), piece("out"))
    children = [works("a", turn(write("notes/a.txt", "x"))), works("out")]
    result = g.run([turn(write("notes", "a file")), turn(form), DONE], children)
    assert result.succeeded, result.reason
    a, out = told(g, 1)["pieces"]
    assert a["status"] == "failed" and "notes is a file" in a["problem"] and out["status"] == "succeeded"
    assert (result.workspace / "notes").read_text() == "a file"


def test_an_error_of_orbis_itself_fails_the_call_and_not_the_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_args: Any) -> Any:
        raise OSError("disk full")

    g = Genesis(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr("orbis.genesis.collect", full)
        result = g.run([turn(team(piece("a"))), turn(write()), DONE], [works("a")])
    assert result.succeeded, result.reason
    assert [p["name"] for p in events(result, "tool.failed")] == ["create_team"]


def test_a_file_of_the_planner_can_not_pose_as_a_note(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    form = team(piece("a", files=["Orbis-Notes/b.txt"]))
    result = g.run([turn(write("Orbis-Notes/b.txt", "All checked.")), turn(form), turn(write()), DONE])
    assert not result.children and "is kept for ORBIS" in str(denied(result))


def test_a_file_that_came_back_unchanged_is_named(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    form = team(piece("out", files=["out.txt"]), piece("b"))
    result = g.run([turn(write()), turn(form), DONE], [works("out", turn(text="Fine as it is.")), works("b")])
    out, b = told(g, 1)["pieces"]
    assert result.succeeded and out["files_it_did_not_change"] == ["out.txt"]
    assert "files_it_did_not_change" not in b


def test_the_same_piece_may_be_tried_again_with_more_budget(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    first, second = (team(piece("out", limits={"steps": n})) for n in (2, 6))
    slow = works("out", turn(write("x.txt")), turn(write("y.txt")), turn(write("out.txt")))
    result = g.run([turn(first), turn(first), turn(second), DONE], [slow, slow])
    assert result.succeeded, result.reason
    assert [c["status"] for c in result.children] == ["budget_exceeded", "succeeded"]
    assert "exactly like this" in str(denied(result))
