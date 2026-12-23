"""Record and replay (M2 step 2): a recorded run replays identically, for free, and any difference in what
the harness asks the model is caught and explained."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import orbis
from orbis import Harness, HarnessPolicy, ReplayAdapter, ScriptedAdapter
from orbis.cli import main
from orbis.contracts import content_hash
from orbis.errors import ContractError, ModelError
from orbis.models import ModelAdapter, ModelRequest, ModelResponse
from orbis.models.recording import FORMAT
from orbis.trace import comparable

from .conftest import EXAMPLES, make_genome, make_task

QWEN = EXAMPLES / "local" / "recordings" / "hello-file-qwen3.5-2b.jsonl"
QWEN_TASK = EXAMPLES / "local" / "recordings" / "hello-file-qwen3.5-2b.task.yaml"  # frozen: as recorded


def _example(name: str) -> tuple[Any, Any, ScriptedAdapter]:
    return (
        orbis.load_task(EXAMPLES / name / "task.yaml"),
        orbis.load_genome(EXAMPLES / name / "agent.yaml"),
        ScriptedAdapter.from_file(EXAMPLES / name / "script.yaml"),
    )


@pytest.mark.parametrize("name", ["hello-file", "injection-guard"])
def test_recorded_run_replays_identically(tmp_path: Path, name: str) -> None:
    task, genome, scripted = _example(name)
    with Harness(state_dir=tmp_path / "state") as h:
        original = h.run(task, genome, adapter=scripted, record=True)
        assert original.recording is not None and original.recording.exists()
        replay = h.run(task, genome, adapter=ReplayAdapter.from_file(original.recording))
        assert replay.status == original.status == "succeeded"
        assert comparable(replay.events()) == comparable(original.events())
        assert replay.events()[0].payload["replayed_from"] == original.run_id
        for f in original.workspace.iterdir():
            assert (replay.workspace / f.name).read_bytes() == f.read_bytes()


def test_the_saved_local_model_run_replays_for_free(tmp_path: Path) -> None:
    """The first real local run (qwen3.5:2b via Ollama, 2026-12-13). The model is no longer installed:
    this proves anyone can rerun it without a model, a network or money."""
    task = orbis.load_task(QWEN_TASK)
    genome = orbis.load_genome(EXAMPLES / "local" / "agent.yaml")
    policy = orbis.load_policy(EXAMPLES / "local" / "policy.yaml")
    with Harness(state_dir=tmp_path / "state", policy=policy) as h:
        result = h.run(task, genome, adapter=ReplayAdapter.from_file(QWEN))
        types = [e.type for e in result.events()]
    assert result.status == "budget_exceeded" and result.reason == "tool call limit of 4 reached"
    assert (result.steps, result.tool_calls, result.total_tokens) == (6, 4, 7625)
    assert types.count("model.request") == 6 and types.count("verification.result") == 1
    assert len([t for t in types if t != "checkpoint.saved"]) == 27  # as recorded, before checkpoints
    # Its last write had every entry right but no final newline; the verifier compares exact bytes.
    assert (result.workspace / "fizzbuzz.txt").read_text() == (
        "1\n2\nFizz\n4\nBuzz\nFizz\n7\n8\nFizz\nBuzz\n11\nFizz\n13\n14\nFizzBuzz"
    )


def test_the_frozen_task_is_the_one_the_recording_was_made_with() -> None:
    header = json.loads(QWEN.read_text(encoding="utf-8").splitlines()[0])
    assert content_hash(orbis.load_task(QWEN_TASK)) == header["document_hashes"]["task"]
    # The live example has moved on (it now asks for a final newline), which is why the copy exists.
    assert (
        content_hash(orbis.load_task(EXAMPLES / "hello-file" / "task.yaml"))
        != header["document_hashes"]["task"]
    )


def test_the_saved_run_diverges_against_the_updated_task(tmp_path: Path) -> None:
    """Strict replay notices that the live task's wording changed since the recording was made."""
    task = orbis.load_task(EXAMPLES / "hello-file" / "task.yaml")
    genome = orbis.load_genome(EXAMPLES / "local" / "agent.yaml")
    policy = orbis.load_policy(EXAMPLES / "local" / "policy.yaml")
    with Harness(state_dir=tmp_path / "state", policy=policy) as h:
        result = h.run(task, genome, adapter=ReplayAdapter.from_file(QWEN))
    assert result.status == "failed" and "replay diverged at turn 1" in result.reason


def test_strict_replay_stops_and_explains_a_divergence(tmp_path: Path) -> None:
    task, genome, scripted = _example("hello-file")
    with Harness(state_dir=tmp_path / "state") as h:
        recording = h.run(task, genome, adapter=scripted, record=True).recording
        assert recording is not None
        changed = task.model_copy(update={"objective": "Create fizzbuzz.txt for 1 to 20."})
        result = h.run(changed, genome, adapter=ReplayAdapter.from_file(recording))
    assert result.status == "failed"
    assert "replay diverged at turn 1" in result.reason
    assert "request.messages[0].text differs" in result.reason


def test_lenient_replay_reports_the_divergence_and_continues(tmp_path: Path) -> None:
    task, genome, scripted = _example("hello-file")
    with Harness(state_dir=tmp_path / "state") as h:
        recording = h.run(task, genome, adapter=scripted, record=True).recording
        assert recording is not None
        changed = task.model_copy(update={"objective": "Create fizzbuzz.txt for 1 to 20."})
        result = h.run(changed, genome, adapter=ReplayAdapter.from_file(recording, mode="lenient"))
        diverged = [e for e in result.events() if e.type == "replay.diverged"]
    assert result.status == "succeeded"
    assert diverged and "turn 1" in diverged[0].payload["detail"]


def test_replay_beyond_the_recording_is_a_divergence(tmp_path: Path) -> None:
    task, genome, _ = _example("hello-file")
    with Harness(state_dir=tmp_path / "state") as h:
        short = ScriptedAdapter(
            [{"tool_calls": [{"name": "write_file", "arguments": {"path": "fizzbuzz.txt", "content": "x"}}]}]
        )
        recording = h.run(task, genome, adapter=short, record=True).recording  # ends with a model error
        assert recording is not None
        result = h.run(task, genome, adapter=ReplayAdapter.from_file(recording))
    assert result.status == "failed" and "the script has no turn 2" in result.reason  # the recorded error
    assert "(replayed)" in result.reason


def test_replay_must_match_the_agents_model(tmp_path: Path) -> None:
    task = orbis.load_task(EXAMPLES / "hello-file" / "task.yaml")
    genome = orbis.load_genome(EXAMPLES / "hello-file" / "agent.yaml")  # asks for anthropic/claude-opus-5-5
    with Harness(state_dir=tmp_path / "state") as h:
        result = h.run(task, genome, adapter=ReplayAdapter.from_file(QWEN))
    assert result.status == "rejected"
    assert "recording was made with ollama/qwen3.5:2b" in result.reason


def test_damaged_recordings_are_refused(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"something": "else"}\n', encoding="utf-8")
    with pytest.raises(ContractError, match="not an ORBIS recording"):
        ReplayAdapter.from_file(bad)
    lines = QWEN.read_text(encoding="utf-8").splitlines()
    bad.write_text("\n".join([lines[0], lines[2]]) + "\n", encoding="utf-8")  # turn 2 where 1 belongs
    with pytest.raises(ContractError, match="damaged at turn 1"):
        ReplayAdapter.from_file(bad)
    bad.write_text("not json\n", encoding="utf-8")
    with pytest.raises(ContractError, match="JSON Lines"):
        ReplayAdapter.from_file(bad)
    with pytest.raises(ContractError, match="cannot read"):
        ReplayAdapter.from_file(tmp_path / "missing.jsonl")


class _Failing(ModelAdapter):
    provider = "scripted"
    model = "scripted"

    def complete(self, request: ModelRequest, *, timeout: float) -> ModelResponse:
        raise ModelError("the server fell over")


def test_recorded_errors_replay_as_the_same_failure(tmp_path: Path) -> None:
    with Harness(state_dir=tmp_path / "state") as h:
        original = h.run(make_task(), make_genome(), adapter=_Failing(), record=True)
        assert original.recording is not None
        replay = h.run(make_task(), make_genome(), adapter=ReplayAdapter.from_file(original.recording))
    assert original.status == replay.status == "failed"
    assert "the server fell over" in replay.reason and "(replayed)" in replay.reason


def test_secrets_are_redacted_from_recordings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "recording-secret-value-777"
    monkeypatch.setenv("MY_RECORDING_KEY", secret)
    task = make_task(inputs=[{"path": "notes.txt", "content": f"the key is {secret}"}])
    policy = HarnessPolicy(secret_env_vars=["MY_RECORDING_KEY"])
    with Harness(state_dir=tmp_path / "state", policy=policy) as h:
        read = {"tool_calls": [{"name": "read_file", "arguments": {"path": "notes.txt"}}]}
        turns = [read, {"text": "Done."}]
        result = h.run(task, make_genome(), adapter=ScriptedAdapter(turns), record=True)
    assert result.recording is not None
    text = result.recording.read_text(encoding="utf-8")
    assert secret not in text and "[REDACTED:MY_RECORDING_KEY]" in text


def test_cli_record_and_replay(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = str(tmp_path / "state")
    base = [
        "--state-dir",
        state,
        "run",
        str(EXAMPLES / "hello-file" / "task.yaml"),
        "--agent",
        str(EXAMPLES / "hello-file" / "agent.yaml"),
    ]
    assert main([*base, "--script", str(EXAMPLES / "hello-file" / "script.yaml"), "--record", "--quiet"]) == 0
    out = capsys.readouterr().out
    recording = next(
        line.split("recording: ", 1)[1] for line in out.splitlines() if line.startswith("recording:")
    )
    assert Path(recording).exists() and json.loads(Path(recording).read_text().splitlines()[0])["run_id"]
    assert main([*base, "--replay", recording, "--quiet"]) == 0
    assert "nothing was spent" in capsys.readouterr().out
    assert main([*base, "--replay", recording, "--script", str(EXAMPLES / "hello-file" / "script.yaml")]) == 2


@pytest.mark.parametrize("fallbacks", [5, True, "text", {"a": 1}])
def test_a_recording_with_odd_fallback_models_is_refused(fallbacks: Any) -> None:
    header = {"orbis_recording": FORMAT, "provider": "p", "model": "m", "fallback_models": fallbacks}
    with pytest.raises(ContractError, match="fallback_models"):
        ReplayAdapter.from_records([header], mode="lenient", source="x")


@pytest.mark.parametrize("answer", [None, 5, "text", [], {}, {"tool_calls": 3}])
def test_a_recording_with_an_odd_answer_ends_the_run_not_the_program(tmp_path: Path, answer: Any) -> None:
    header = {"orbis_recording": FORMAT, "provider": "p", "model": "m"}
    turn = {"turn": 1, "request_hash": "x", "response": answer}
    adapter = ReplayAdapter.from_records([header, turn], mode="lenient", source="x")
    with pytest.raises(ModelError, match="invalid response"):
        adapter.complete(ModelRequest(system="", messages=(), tools=(), max_output_tokens=1), timeout=1)


def test_a_recording_with_an_odd_error_is_refused() -> None:
    header = {"orbis_recording": FORMAT, "provider": "p", "model": "m"}
    with pytest.raises(ContractError, match="damaged at turn 1"):
        ReplayAdapter.from_records([header, {"turn": 1, "request_hash": "x", "error": 5}], source="x")
