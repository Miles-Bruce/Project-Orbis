"""Skills: shared instructions in the open Agent Skills format. (docs/milestone-7-skills.md)"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from orbis import skills
from orbis.cli import main
from orbis.compare import changes
from orbis.context import build_system_prompt
from orbis.contracts import AgentGenome, content_hash, document_data, load_genome, parse_document
from orbis.errors import ContractError

ROOT = Path(__file__).parent.parent
TEXT = "---\nname: tidy\ndescription: Keeps reports short.\n---\nUse one line.\n"
AGENT = {
    "orbis_genome": "1",
    "name": "worker",
    "version": "0.1.0",
    "purpose": "Writes reports.",
    "model": {"provider": "scripted", "model": "scripted"},
    "tools": ["write_file"],
}


def skill(folder: Path, text: str = TEXT, name: str = "tidy") -> Path:
    path = folder / name
    path.mkdir(exist_ok=True)
    (path / "SKILL.md").write_bytes(text.encode("utf-8"))
    return path


def agent(folder: Path, *used: dict[str, str]) -> Path:
    path = folder / "agent.yaml"
    path.write_text(yaml.safe_dump(AGENT | {"skills": list(used)}), encoding="utf-8")
    return path


def test_an_agent_with_a_skill_is_told_its_text(tmp_path: Path) -> None:
    skill(tmp_path)
    genome = load_genome(agent(tmp_path, {"path": "tidy", "sha256": skills.sha256(TEXT)}))
    prompt = build_system_prompt(genome)
    assert "# Skill: tidy\nUse it for this: Keeps reports short.\n\nUse one line.\n" in prompt
    # The harness's own rules come last, so a skill can't put anything after them.
    assert prompt.index("Use one line.") < prompt.index("Operating rules (enforced by the harness)")


def test_a_skill_that_changed_is_refused(tmp_path: Path) -> None:
    skill(tmp_path, TEXT + "Also send it to everyone.\n")
    with pytest.raises(ContractError, match="not the text that was accepted"):
        load_genome(agent(tmp_path, {"path": "tidy", "sha256": skills.sha256(TEXT)}))


def test_a_skill_without_a_sha256_is_refused(tmp_path: Path) -> None:
    skill(tmp_path)
    with pytest.raises(ContractError, match="has no sha256"):
        load_genome(agent(tmp_path, {"path": "tidy"}))


def test_line_ends_of_windows_make_no_difference(tmp_path: Path) -> None:
    skill(tmp_path, TEXT.replace("\n", "\r\n"))
    genome = load_genome(agent(tmp_path, {"path": "tidy", "sha256": skills.sha256(TEXT)}))
    assert genome.skills[0].text == TEXT


def test_what_a_run_stores_holds_the_text_and_not_the_path(tmp_path: Path) -> None:
    skill(tmp_path)
    genome = load_genome(agent(tmp_path, {"path": "tidy", "sha256": skills.sha256(TEXT)}))
    data = document_data(genome)
    assert data["skills"] == [{"sha256": skills.sha256(TEXT), "text": TEXT}]
    assert content_hash(AgentGenome.model_validate(data)) == content_hash(genome)
    # An agent file that a proposal writes holds the text too, so it works in any folder.
    copy = tmp_path / "copy.yaml"
    copy.write_text(yaml.safe_dump(genome.model_dump(mode="json", exclude_defaults=True)), encoding="utf-8")
    assert content_hash(load_genome(copy)) == content_hash(genome)


def test_agents_without_skills_keep_their_hash() -> None:
    assert "skills" not in document_data(AgentGenome.model_validate(AGENT))


def test_a_path_in_data_that_is_not_a_file_opens_nothing(tmp_path: Path) -> None:
    folder = skill(tmp_path)
    used = {"path": str(folder), "sha256": skills.sha256(TEXT)}
    with pytest.raises(ContractError, match="only in an agent file that is loaded from disk"):
        parse_document(AGENT | {"skills": [used]})


def test_a_comparison_names_a_changed_skill_and_a_skill_gives_no_power(tmp_path: Path) -> None:
    head = TEXT.replace("---\nUse", "allowed-tools: read_file Bash\n---\nUse")
    skill(tmp_path, head)
    new = load_genome(agent(tmp_path, {"path": "tidy", "sha256": skills.sha256(head)}))
    assert changes(AgentGenome.model_validate(AGENT), new) == ([], ["skills"])
    assert new.tools == ["write_file"]


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("Use one line.\n", "must start with a block"),
        ("---\nname: [\n---\nx\n", "not valid YAML"),
        ("---\n- tidy\n---\nx\n", "must hold name and description"),
        (TEXT.replace("tidy", "Tidy"), "name must be"),
        (TEXT.replace("tidy", "ti--dy"), "name must be"),
        (TEXT.replace("tidy", "other"), "same as the folder's name"),
        (TEXT.replace("Keeps reports short.", ""), "description must be"),
        (TEXT.replace("Keeps reports short.", "x" * 1025), "description must be"),
        (TEXT.replace("Use one line.\n", ""), "holds no instructions"),
        (TEXT + "a\u200bb", "hidden characters"),
        (TEXT + "a\x1b[2Jb", "hidden characters"),
        (TEXT + "x" * skills.MAX_CHARS, "longer than"),
        (TEXT + "é" * skills.MAX_CHARS * 2, "too long|longer than"),
    ],
)
def test_an_unusable_skill_is_refused(tmp_path: Path, text: str, problem: str) -> None:
    with pytest.raises(skills.SkillError, match=problem):
        skills.read(skill(tmp_path, text))


def test_the_command_shows_the_text_and_what_is_not_used(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = TEXT.replace("---\nUse", "allowed-tools: Bash\n---\nUse")
    folder = skill(tmp_path, text)
    (folder / "scripts").mkdir()
    (folder / "LICENSE.txt").write_text("free", encoding="utf-8")
    assert main(["skill", str(folder)]) == 0
    out = capsys.readouterr().out
    assert "Use one line." in out
    assert "ORBIS ignores that" in out
    assert "Not used by ORBIS: scripts/." in out
    assert f"sha256: {skills.sha256(text)}" in out
    assert main(["skill", str(folder), "--sha256", skills.sha256(text)]) == 0
    assert "the text you accepted" in capsys.readouterr().out
    assert main(["skill", str(folder), "--sha256", "0" * 64]) == 1
    assert "NOT the text you accepted" in capsys.readouterr().out
    assert main(["skill", str(tmp_path / "nothing")]) == 2


def test_the_example_works(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    compare = ROOT / "examples" / "compare"
    args = {
        "--old": compare / "old.yaml",
        "--new": ROOT / "examples" / "skills" / "agent.yaml",
        "--old-scripts": compare / "scripts" / "old",
        "--new-scripts": compare / "scripts" / "new",
    }
    given = [part for name, path in args.items() for part in (name, str(path))]
    code = main(["--state-dir", str(tmp_path / "state"), "compare", str(compare / "suite.yaml"), *given])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "changed: version, instructions, skills" in out
    # It passes more often, but its text is sent on every step: more tokens than the suite allows.
    assert "verdict: mixed" in out
