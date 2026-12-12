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


def test_genome_memory_scope_only_none_in_m1() -> None:
    with pytest.raises(ContractError, match="memory_scope"):
        make_genome(memory_scope="project")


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
