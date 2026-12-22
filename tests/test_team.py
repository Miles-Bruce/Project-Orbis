"""M4: agent teams. The policy section, the registry, who may use whom, and what is refused up front."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from orbis.contracts import HarnessPolicy, content_hash
from orbis.errors import ContractError, PolicyViolation
from orbis.governance import RunPlan, resolve_plan
from orbis.team import AgentRegistry, Lineage, resolve_team
from orbis.tools import default_registry

from .conftest import make_genome, make_task

TEAM = {
    "agents": {"builder": "builder.yaml", "reviewer": "reviewer.yaml"},
    "delegates": {"coordinator": ["builder"], "builder": ["reviewer"]},
}
REVIEW = {"type": "agent_review", "agent": "reviewer", "paths": ["out.txt"], "criteria": ["It says hello."]}
EXISTS = {"type": "file_exists", "path": "out.txt"}


def team_policy(**changes: Any) -> HarnessPolicy:
    return HarnessPolicy.model_validate({"team": {**TEAM, **changes}})


def registry(*names: str) -> AgentRegistry:
    return AgentRegistry({n: make_genome(name=n, purpose=f"I am {n}.") for n in names})


def plan(task: dict[str, Any], agent: str = "coordinator", **kwargs: Any) -> RunPlan:
    return resolve_plan(
        make_task(**task),
        make_genome(name=agent),
        kwargs.pop("policy", team_policy()),
        default_registry(),
        provider="scripted",
        model="scripted",
        agents=kwargs.pop("agents", registry("builder", "reviewer")),
        **kwargs,
    )


# ------------------------------------------------------------------------------------- settings


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"agents": {}}, "at least 1 item"),
        ({"agents": {"builder": " "}, "delegates": {}}, "needs a genome file path"),
        ({"delegates": {"coordinator": ["stranger"]}}, "not in team.agents"),
        ({"delegates": {"builder": ["builder"]}}, "can't be its own helper"),
        ({"delegates": {"coordinator": ["builder", "builder"]}}, "more than once"),
        ({"max_runs": 0}, "greater than or equal to 1"),
        ({"max_depth": 6}, "less than or equal to 5"),
        ({"max_share": 1.0}, "less than 1"),
        ({"max_dept": 1}, "Extra inputs"),
    ],
)
def test_bad_team_settings_are_refused(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        team_policy(**changes)


def test_a_policy_without_a_team_keeps_its_hash() -> None:
    assert "team" not in HarnessPolicy().model_dump(mode="json")
    assert content_hash(HarnessPolicy()) != content_hash(team_policy())


def test_a_review_can_never_be_the_only_check() -> None:
    with pytest.raises(ContractError, match="can't be the only check"):
        make_task(verification=[REVIEW])
    with pytest.raises(ContractError, match="can't be the only check"):
        make_task(verification=[REVIEW, REVIEW])
    assert len(make_task(verification=[EXISTS, REVIEW]).verification) == 2


@pytest.mark.parametrize("bad", [{"paths": []}, {"criteria": []}, {"paths": ["../x"]}, {"paths": ["a", "A"]}])
def test_bad_reviews_are_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ContractError):
        make_task(verification=[EXISTS, {**REVIEW, **bad}])


# ------------------------------------------------------------------------------------- registry


def test_the_registry_loads_files_next_to_the_policy_and_checks_names(tmp_path: Path) -> None:
    text = (
        'orbis_genome: "1"\nname: builder\nversion: 0.1.0\npurpose: Builds.\n'
        "model: {provider: scripted, model: scripted}\n"
    )
    (tmp_path / "builder.yaml").write_text(text, encoding="utf-8")
    policy = team_policy(agents={"builder": "builder.yaml"}, delegates={})
    loaded = AgentRegistry.load(policy, tmp_path)
    genome = loaded.get("builder")
    assert loaded.names() == ["builder"] and genome is not None and genome.ref == "builder@0.1.0"
    assert loaded.get("other") is None
    with pytest.raises(ContractError, match=r"team agent 'helper'.*called 'builder'"):
        AgentRegistry.load(team_policy(agents={"helper": "builder.yaml"}, delegates={}), tmp_path)
    with pytest.raises(ContractError, match="team agent 'gone'"):
        AgentRegistry.load(team_policy(agents={"gone": "gone.yaml"}, delegates={}), tmp_path)
    assert AgentRegistry.load(HarnessPolicy(), tmp_path).names() == []


# ----------------------------------------------------------------------------------- who may use whom


def test_helpers_are_the_ones_the_policy_lists_for_that_agent() -> None:
    task = make_task()
    access, problems = resolve_team(
        task, make_genome(name="coordinator"), team_policy(), registry("builder", "reviewer"), ["delegate"]
    )
    assert access is not None and access.helpers == (("builder", "I am builder."),) and problems == []
    access, problems = resolve_team(
        task, make_genome(name="stranger"), team_policy(), registry("builder", "reviewer"), ["delegate"]
    )
    assert "has no helper" in problems[0]
    access, problems = resolve_team(
        task, make_genome(name="coordinator"), HarnessPolicy(), None, ["delegate"]
    )
    assert access is None and "team section" in problems[0]
    access, problems = resolve_team(
        task, make_genome(name="coordinator"), team_policy(), registry("reviewer"), ["delegate"]
    )
    assert "'builder' is not loaded" in problems[0]
    assert resolve_team(task, make_genome(name="stranger"), HarnessPolicy(), None, []) == (None, [])


def test_depth_and_agents_above_limit_who_can_be_used() -> None:
    builder = make_genome(name="builder")
    child = Lineage("r1", "r1", 1, ("coordinator",), "delegate", "why")
    agents = registry("builder", "reviewer", "coordinator")
    access, problems = resolve_team(make_task(), builder, team_policy(), agents, ["delegate"], child)
    assert access is None and "team.max_depth is 1" in problems[0]
    deep = team_policy(
        max_depth=2,
        agents={**TEAM["agents"], "coordinator": "c.yaml"},
        delegates={"builder": ["coordinator", "reviewer"]},
    )
    access, problems = resolve_team(make_task(), builder, deep, agents, ["delegate"], child)
    assert access is not None and access.names() == ["reviewer"] and problems == []  # never back up the chain


# --------------------------------------------------------------------------------------- reviews


def test_a_review_needs_a_registered_agent_other_than_the_worker() -> None:
    reviewed = {"verification": [EXISTS, REVIEW]}
    assert plan(reviewed).team is None  # a review alone doesn't let the agent delegate
    with pytest.raises(PolicyViolation, match=r"not in the policy's team\.agents"):
        plan(reviewed, policy=HarnessPolicy())
    with pytest.raises(PolicyViolation, match="can't review its own work"):
        plan(reviewed, agent="reviewer")
    with pytest.raises(PolicyViolation, match="'reviewer' is not loaded"):
        plan(reviewed, agents=registry("builder"))
    with pytest.raises(PolicyViolation, match="only the root task can"):
        plan(reviewed, lineage=Lineage("r1", "r1", 1, ("coordinator",), "delegate", "why"))


def test_a_tasks_reviewer_cannot_also_be_its_helper() -> None:
    policy = team_policy(delegates={"coordinator": ["builder", "reviewer"]})
    task = make_task(verification=[EXISTS, REVIEW])
    access, problems = resolve_team(
        task, make_genome(name="coordinator"), policy, registry("builder", "reviewer"), ["delegate"]
    )
    assert access is not None and access.names() == ["builder"] and problems == []


def test_a_review_never_passes_by_itself(tmp_path: Path) -> None:
    from orbis.verify import run_verifiers
    from orbis.workspace import Workspace

    ws = Workspace(tmp_path, quota_bytes=1000, max_file_bytes=1000)
    ws.write_text("out.txt", "hello")
    done = run_verifiers(make_task(verification=[EXISTS, REVIEW]).verification, ws)
    assert [c.passed for c in done] == [True, False]


def test_only_commands_that_run_agents_need_the_agent_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from orbis.cli import main

    policy = tmp_path / "policy.yaml"
    policy.write_text('orbis_policy: "1"\nteam: {agents: {builder: gone.yaml}}\n', encoding="utf-8")
    state = ["--state-dir", str(tmp_path / "state")]
    assert main([*state, "resume", "--policy", str(policy), "x"]) == 2
    assert "team agent 'builder'" in capsys.readouterr().err
    main([*state, "diff", "--policy", str(policy), "x"])
    assert "team agent" not in capsys.readouterr().err


def test_callers_of_the_mcp_server_get_no_team(tmp_path: Path) -> None:
    from orbis.serve import load_serve_config

    (tmp_path / "a.yaml").write_text(
        'orbis_genome: "1"\nname: a\nversion: 0.1.0\npurpose: p\n'
        "model: {provider: scripted, model: scripted}\n",
        encoding="utf-8",
    )
    policy = HarnessPolicy.model_validate({"team": TEAM, "mcp_server": {"agents": {"a": "a.yaml"}}})
    assert load_serve_config(policy, tmp_path, tmp_path).policy.team is None
