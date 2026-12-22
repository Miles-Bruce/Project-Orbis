from __future__ import annotations

from pathlib import Path

import pytest

from orbis.contracts import (
    AgentGenome,
    HarnessPolicy,
    TaskContract,
    content_hash,
    json_schema,
    load_document,
    load_genome,
    load_policy,
    load_task,
    parse_document,
)
from orbis.errors import ContractError

from .conftest import EXAMPLES, make_genome, make_task


@pytest.mark.parametrize("folder", ["hello-file", "injection-guard"])
def test_example_files_are_valid(folder: str) -> None:
    assert isinstance(load_task(EXAMPLES / folder / "task.yaml"), TaskContract)
    assert isinstance(load_genome(EXAMPLES / folder / "agent.yaml"), AgentGenome)


def test_unknown_field_is_rejected_with_field_name() -> None:
    with pytest.raises(ContractError, match="max_stpes"):
        make_task(limits={"max_stpes": 3})


def test_task_requires_at_least_one_verifier() -> None:
    with pytest.raises(ContractError, match="verification"):
        make_task(verification=[])


def test_unknown_verifier_type_is_rejected() -> None:
    with pytest.raises(ContractError):
        make_task(verification=[{"type": "trust_me", "path": "out.txt"}])


@pytest.mark.parametrize("bad", ["/etc/passwd", "../x.txt", "C:/x.txt", "a\\b.txt", "a//b", "NUL"])
def test_unsafe_paths_rejected_in_contracts(bad: str) -> None:
    with pytest.raises(ContractError):
        make_task(verification=[{"type": "file_exists", "path": bad}])


def test_negative_limits_rejected() -> None:
    with pytest.raises(ContractError):
        make_task(limits={"max_steps": 0})
    with pytest.raises(ContractError):
        make_task(limits={"max_cost_usd": -1})


def test_integer_version_key_is_accepted() -> None:
    assert make_task(orbis_task=1).orbis_task == "1"


def test_wrong_version_rejected() -> None:
    with pytest.raises(ContractError):
        make_task(orbis_task="2")


@pytest.mark.parametrize(
    "scope", ["project", "private:writer", ["project"], ["Project:x"], ["private", "private"], [], "all"]
)
def test_genome_memory_scope_must_be_none_or_valid_scopes(scope: object) -> None:
    with pytest.raises(ContractError, match="memory_scope"):
        make_genome(memory_scope=scope)


def test_genome_memory_scope_lists_scopes_and_none_keeps_the_old_hash() -> None:
    assert make_genome(memory_scope=["private", "project:orbis-docs"]).memory_scope == [
        "private",
        "project:orbis-docs",
    ]
    # Leaving it out, or writing 'none', gives the same document (and hash) as before M3.
    assert content_hash(make_genome()) == content_hash(make_genome(memory_scope="none"))
    assert make_genome().model_dump(mode="json")["memory_scope"] == "none"


def test_genome_bad_version_rejected() -> None:
    with pytest.raises(ContractError, match="version"):
        make_genome(version="one")


def test_duplicate_input_paths_rejected() -> None:
    with pytest.raises(ContractError, match="same path"):
        make_task(inputs=[{"path": "a.txt", "content": "1"}, {"path": "./a.txt", "content": "2"}])


def test_unknown_document_kind() -> None:
    with pytest.raises(ContractError, match="unknown document"):
        parse_document({"hello": "world"})
    with pytest.raises(ContractError, match="mapping"):
        parse_document(["a", "list"])


def test_policy_defaults_must_be_within_ceilings() -> None:
    with pytest.raises(ValueError, match="max_steps"):
        HarnessPolicy.model_validate(
            {
                "ceilings": {
                    "max_steps": 5,
                    "max_tool_calls": 5,
                    "max_tokens": 5,
                    "max_cost_usd": 1,
                    "timeout_seconds": 5,
                    "max_attempts": 1,
                },
            }
        )


def test_policy_prices_extend_builtin_table() -> None:
    policy = HarnessPolicy.model_validate(
        {"prices": {"acme/model-x": {"input_per_mtok": 1, "output_per_mtok": 2}}}
    )
    assert "acme/model-x" in policy.prices
    assert "anthropic/claude-opus-5-5" in policy.prices


def test_content_hash_is_stable_and_sensitive() -> None:
    assert content_hash(make_task()) == content_hash(make_task())
    assert content_hash(make_task()) != content_hash(make_task(objective="Something else"))


def test_json_schema_export() -> None:
    for kind in ("task", "genome", "policy"):
        schema = json_schema(kind)  # type: ignore[arg-type]
        assert schema["$schema"].startswith("https://json-schema.org/")
        assert schema["additionalProperties"] is False


def test_loading_files(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("orbis_task: '1'\nobjective: [unclosed\n", encoding="utf-8")
    with pytest.raises(ContractError, match="not valid YAML"):
        load_document(bad)
    with pytest.raises(ContractError, match="cannot read"):
        load_document(tmp_path / "missing.yaml")
    # A genome passed where a task is expected is a clear error.
    with pytest.raises(ContractError, match="not a task contract"):
        load_task(EXAMPLES / "hello-file" / "agent.yaml")
    policy_file = tmp_path / "policy.yaml"
    policy_file.write_text("orbis_policy: 1\nmax_file_bytes: 1000\n", encoding="utf-8")
    assert load_policy(policy_file).max_file_bytes == 1000


def test_yaml_python_tags_are_not_executed(tmp_path: Path) -> None:
    evil = tmp_path / "evil.yaml"
    evil.write_text("orbis_task: !!python/object/apply:os.system ['echo hi']\n", encoding="utf-8")
    with pytest.raises(ContractError, match="not valid YAML"):
        load_document(evil)


def test_local_example_files_are_valid() -> None:
    from orbis.contracts import load_policy

    policy = load_policy(EXAMPLES / "local" / "policy.yaml")
    genome = load_genome(EXAMPLES / "local" / "agent.yaml")
    assert genome.model.provider in policy.endpoints
    assert policy.endpoints["ollama"].base_url == "http://localhost:11434/v1"
    assert policy.price_table()["ollama/*"] == (0.0, 0.0)


# ------------------------------------------------------------------- mcp_server section (M2.5 step 0)


def test_mcp_server_section_is_optional_and_leaves_existing_policy_hashes_alone() -> None:
    policy = HarnessPolicy()
    assert policy.mcp_server is None
    assert "mcp_server" not in policy.model_dump(mode="json")


def test_mcp_server_defaults_are_the_owners_choice() -> None:
    policy = HarnessPolicy.model_validate({"mcp_server": {"agents": {"writer": "agents/writer.yaml"}}})
    settings = policy.mcp_server
    assert settings is not None
    assert (settings.max_runs, settings.max_total_cost_usd) == (20, 1.0)  # D-018
    assert settings.project_roots == []  # no project folder for callers unless listed
    assert settings.max_result_chars == 50_000


@pytest.mark.parametrize(
    ("section", "message"),
    [
        ({"agents": {}}, "at least 1"),
        ({"agents": {"writer": "  "}}, "needs a genome file path"),
        ({"agents": {"Bad Name": "a.yaml"}}, "pattern"),
        ({"agents": {"writer": "a.yaml"}, "max_runs": 0}, "greater than or equal to 1"),
        ({"agents": {"writer": "a.yaml"}, "max_total_cost_usd": -1}, "greater than or equal to 0"),
        ({"agents": {"writer": "a.yaml"}, "allow_apply": True}, "Extra inputs"),
        ({"agents": {"writer": "a.yaml"}, "project_roots": ["docs"]}, "not in project_roots"),
    ],
)
def test_bad_mcp_server_settings_are_refused(section: dict[str, object], message: str) -> None:
    with pytest.raises(ContractError, match=message):
        parse_document({"orbis_policy": "1", "mcp_server": section})


def test_mcp_server_may_list_a_configured_project_root(tmp_path: Path) -> None:
    policy = HarnessPolicy.model_validate(
        {
            "project_roots": {"docs": str(tmp_path)},
            "mcp_server": {"agents": {"writer": "a.yaml"}, "project_roots": ["docs"]},
        }
    )
    assert policy.mcp_server is not None and policy.mcp_server.project_roots == ["docs"]


# ------------------------------------------------------------------------- memory section (M3 step 0)


def test_memory_section_is_optional_and_leaves_existing_policy_hashes_alone() -> None:
    policy = HarnessPolicy()
    assert policy.memory is None
    assert "memory" not in policy.model_dump(mode="json")


def test_memory_defaults_are_the_owners_choice() -> None:
    settings = HarnessPolicy.model_validate({"memory": {}}).memory
    assert settings is not None
    assert settings.store_risk == "sensitive"  # D-020: saving needs approval by default
    assert settings.agents == {}  # no agent gets memory unless the operator grants it
    assert (settings.max_scope_bytes, settings.max_item_bytes, settings.max_read_chars) == (
        200_000_000,
        10_000_000,
        20_000,
    )


def test_memory_grants_are_checked() -> None:
    policy = HarnessPolicy.model_validate(
        {"memory": {"agents": {"writer": {"read": ["private", "project:docs"], "write": ["private"]}}}}
    )
    assert policy.memory is not None and policy.memory.agents["writer"].write == ["private"]


@pytest.mark.parametrize(
    ("memory", "message"),
    [
        ({"agents": {"writer": {"write": ["private"]}}}, "must also be in read"),
        ({"agents": {"writer": {"read": ["private", "private"]}}}, "more than once"),
        ({"agents": {"writer": {"read": ["private:writer"]}}}, "read"),
        ({"agents": {"writer": {"read": ["collective"]}}}, "read"),
        ({"agents": {"Writer": {"read": ["private"]}}}, "agents"),
        ({"agents": {"writer": {"read": ["private"], "delete": ["private"]}}}, "delete"),
        ({"store_risk": "none"}, "store_risk"),
        ({"max_item_bytes": 2000, "max_scope_bytes": 1000}, "larger than"),
        ({"max_scope_bytes": 0}, "max_scope_bytes"),
        ({"max_read_chars": 2_000_000}, "max_read_chars"),
        ({"quota": 5}, "quota"),
    ],
)
def test_bad_memory_settings_are_refused(memory: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        HarnessPolicy.model_validate({"memory": memory})


def test_memory_section_is_in_the_policy_schema() -> None:
    schema = json_schema("policy")
    assert "memory" in schema["properties"]
