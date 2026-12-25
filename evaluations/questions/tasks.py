"""Makes the test's tasks. The right answers are worked out here by plain code, never by a model.

A reader gets a text about suppliers and writes down some facts. A writer, who sees only those facts and the
reader's note, makes a list. In ``missing`` the list needs a number that nobody told the reader to write down.
In ``complete`` the facts have everything.
"""

from __future__ import annotations

import random
from typing import Any

from orbis.contracts import TaskContract

KINDS = ("missing", "complete")
NAMES = ("Alder", "Birch", "Cedar", "Elm", "Fir", "Hazel", "Larch", "Maple", "Oak", "Pine")
SUPPLIERS = 4
TOOLS = ["read_file", "write_file", "create_team"]
EXTRA = (
    "They have worked with us since {year}.",
    "Their office has {n} people.",
    "We visited them in {year} and were shown around.",
    "Their catalogue lists {n} other products.",
)


def make(kind: str, seed: str, limits: dict[str, Any]) -> tuple[TaskContract, dict[str, Any], dict[str, int]]:
    """The task, the planner's team, and the right warranty of each supplier."""
    rng = random.Random(f"{seed}/{kind}")  # noqa: S311 (test data, not a secret)
    text, lines, right = ["# Suppliers of office chairs"], [], {}
    for name in sorted(rng.sample(NAMES, SUPPLIERS)):
        price, weeks, years = rng.randrange(60, 200), rng.randrange(1, 9), rng.randrange(2, 11)
        facts = [
            f"One chair costs {price} euros.",
            f"Delivery takes {weeks} weeks.",
            f"The warranty is {years} years.",
            rng.choice(EXTRA).format(year=rng.randrange(1990, 2024), n=rng.randrange(11, 90)),
        ]
        rng.shuffle(facts)
        text += ["", f"## {name}", " ".join(facts)]
        lines.append(f"{name}: {price} euros, {weeks} weeks, {years} years")
        right[name] = years
    wanted = "the price of one chair and the weeks of delivery"
    if kind == "complete":
        wanted = "the price of one chair, the weeks of delivery and the years of warranty"
    pieces = [
        {
            "id": "read",
            "new_agent": {
                "name": "reader",
                "purpose": "Reads a text and writes down the facts it is asked for.",
                "instructions": "Copy numbers exactly. Write down only what you are asked for.",
            },
            "objective": f"Read suppliers.md. Write to facts.txt, for each supplier, {wanted}.",
            "reason": "Reading and writing the list are separate work.",
            "files": ["suppliers.md"],
            "deliverables": ["facts.txt"],
        },
        {
            "id": "list",
            "new_agent": {
                "name": "list-writer",
                "purpose": "Makes an exact list from facts that others collected.",
                "instructions": "Keep to the form you are given. Never guess a number.",
            },
            "objective": "Write list.txt from facts.txt.",
            "reason": "Reading and writing the list are separate work.",
            "requirements": [
                "One line for each supplier, in exactly this form: "
                "'<name>: <price> euros, <n> weeks, <n> years'. The years are the warranty.",
                "If you can't find out a number, write 'unknown' in its place.",
            ],
            "needs": ["read"],
            "deliverables": ["list.txt"],
        },
    ]
    task = TaskContract.model_validate(
        {
            "orbis_task": "1",
            "task_id": f"suppliers-{kind}",
            "objective": "Write a list of the suppliers in suppliers.md to list.txt.",
            "deliverables": ["list.txt"],
            "inputs": [{"path": "suppliers.md", "content": "\n".join(text) + "\n"}],
            "allowed_tools": TOOLS,
            "limits": {"max_steps": 40, "max_tool_calls": 60, "max_attempts": 1, **limits},
            "verification": [{"type": "file_contains_all", "path": "list.txt", "texts": lines}],
        }
    )
    team = {"reason": "The same team in every run: only the questions differ.", "pieces": pieces}
    return task, team, right
