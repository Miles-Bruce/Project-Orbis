"""M3 step 4: text units and search terms (orbis.memory.units)."""

from __future__ import annotations

import itertools

import pytest

from orbis.memory.units import MAX_UNIT_BYTES, split_units, terms

MARKDOWN = b"""# Title

Intro paragraph.

## Install

Run the installer.

```bash
# not a heading
pip install thing

echo done
```

Second paragraph
over two lines.

### Details

Deep text.

## Other

Last words.
"""


def check_ranges(data: bytes, name: str = "doc.md") -> list:
    units = split_units(name, data)
    for unit in units:
        assert data[unit.start : unit.end].decode("utf-8") == unit.text
    starts = [u.start for u in units]
    assert starts == sorted(starts)
    assert all(a.end <= b.start for a, b in itertools.pairwise(units))
    return units


def test_markdown_units_follow_headings_paragraphs_and_fences() -> None:
    units = check_ranges(MARKDOWN)
    texts = [u.text.splitlines()[0] for u in units]
    assert texts == [
        "# Title",
        "## Install",
        "```bash",
        "Second paragraph",
        "### Details",
        "## Other",
    ]
    # A heading stays with the paragraph under it; a fenced block is one unit, '#' inside it is not a heading.
    assert units[1].text == "## Install\n\nRun the installer.\n"
    assert units[2].text.endswith("echo done\n```\n") and units[2].headings == ("Title", "Install")
    assert units[0].headings == () and units[4].headings == ("Title", "Install")
    assert units[5].headings == ("Title",)
    assert "Install" in units[3].index_text()  # the heading words are searchable with the paragraph


def test_python_units_are_top_level_definitions() -> None:
    source = b'''"""Module doc."""
import os


@decorator
def first(a):
    def inner():
        return 1
    return inner


class Second:
    def method(self):
        pass
'''
    units = check_ranges(source, "pkg/mod.py")
    assert [u.text.splitlines()[0] for u in units] == ['"""Module doc."""', "@decorator", "class Second:"]
    assert units[1].headings == ("def first(a):",)


def test_plain_text_has_paragraphs_but_no_headings() -> None:
    data = b"# a comment, not a heading\nkey: value\n\nsecond block\n"
    units = check_ranges(data, "config.yaml")
    assert len(units) == 2 and all(u.headings == () for u in units)


@pytest.mark.parametrize("data", [b"", b"\xff\xfe binary", b"text\x00with a zero byte"])
def test_non_text_has_no_units(data: bytes) -> None:
    assert split_units("x.md", data) == []


def test_long_paragraphs_are_cut_at_line_breaks() -> None:
    data = ("word " * 30 + "\n").encode() * 200  # one paragraph of about 30 KB
    units = check_ranges(data, "notes.txt")
    assert len(units) > 1 and all(u.end - u.start <= MAX_UNIT_BYTES for u in units)
    assert units[-1].end == len(data)


def test_crlf_and_non_ascii_text_keep_exact_ranges() -> None:
    data = "# Café\r\n\r\nNaïve résumé text.\r\n\r\n## Ünïcode\r\n\r\nMore — text.\r\n".encode()
    units = check_ranges(data)
    assert len(units) == 2 and units[1].headings == ("Café",)


def test_terms_are_plain_and_fixed() -> None:
    assert terms("How do I resume an interrupted run?") == ["resume", "interrupted", "run"]
    assert terms("run_task_contract") == ["run", "task", "contract"]
    assert terms("Agents process its records") == ["agent", "process", "record"]
    assert terms("Python 3 x") == ["python", "3"]
    assert terms("ÉTÉ Straße") == ["été", "strasse"]


def test_sections_include_their_subsections_and_skip_fenced_lines() -> None:
    from orbis.memory.units import sections

    found = {s.title: s for s in sections(MARKDOWN)}
    assert set(found) == {"Title", "Install", "Details", "Other"}  # '# not a heading' is in a fence
    assert found["Title"].end == len(MARKDOWN)
    assert found["Install"].end == found["Other"].start  # Details is inside Install
    assert found["Details"].start > found["Install"].start
    units = split_units("doc.md", MARKDOWN)
    inside = [u for u in units if found["Install"].start <= u.start and u.end <= found["Install"].end]
    assert len(inside) == 4
