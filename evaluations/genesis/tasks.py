"""Makes the test's tasks. The right answers are worked out here by plain code, never by a model.

A task is about project diaries. Entries come in order. Each order's units and due date are changed several times,
and some changes are withdrawn, so a careful reader has to follow the whole diary.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

from orbis.contracts import TaskContract

KINDS = ("small", "many", "chain")
NAMES = ("Alder", "Birch", "Cedar", "Elm", "Fir", "Hazel", "Larch", "Maple", "Oak", "Pine")
TALK = (
    "Phone call about parking near the warehouse. Nothing was decided.",
    "The team asked for new gloves. Someone will look at the catalogue.",
    "Short meeting. Everyone read the old plan again and agreed with it.",
    "A visitor asked how large orders usually are. We said about {n} units. It was not about this order.",
    "Another customer wants {n} units of something else. That is a separate order.",
    "Rain in the yard. Two pallets were moved inside.",
)
MAX_STEPS = 50


@dataclass(frozen=True)
class Diary:
    name: str
    text: str
    units: int
    due: str


def _day(rng: random.Random) -> str:
    return f"2026-{rng.randrange(7, 13):02d}-{rng.randrange(1, 29):02d}"


def diary(name: str, entries: int, seed: str) -> Diary:
    """Always the same diary for the same name, length and seed."""
    rng = random.Random(f"{seed}/{name}/{entries}")  # noqa: S311 (test data, not a secret)
    units, due = rng.randrange(20, 400), _day(rng)
    before: tuple[str, int, str] | None = None  # the last change, if it can still be withdrawn
    lines = [f"Diary of the order {name}", f"1. New order: {units} units, due {due}."]
    for n in range(2, entries + 1):
        what = rng.random()
        if what < 0.2:
            before = ("units", units, due)
            units = rng.randrange(20, 400)
            text = f"The customer changed the order to {units} units."
        elif what < 0.35:
            before = ("units", units, due)
            more = rng.randrange(5, 60)
            units += more
            text = f"The customer wants {more} units more than agreed so far."
        elif what < 0.5:
            before = ("due date", units, due)
            due = _day(rng)
            text = f"The due date is now {due}."
        elif what < 0.65 and before is not None:
            kind, units, due = before
            before = None
            text = (
                f"The last change of the {kind} was a mistake and is withdrawn. What was agreed before holds."
            )
        else:
            text = rng.choice(TALK).format(n=rng.randrange(20, 400))
        lines.append(f"{n}. {text}")
    return Diary(name, "\n".join(lines) + "\n", units, due)


def _contract(kind: str, limits: dict[str, Any], inputs: dict[str, str], **rest: Any) -> TaskContract:
    return TaskContract.model_validate(
        {
            "orbis_task": "1",
            "task_id": f"diaries-{kind}",
            "inputs": [{"path": p, "content": t} for p, t in inputs.items()],
            "allowed_tools": ["read_file", "write_file", "delegate", "create_team"],
            "limits": {"max_steps": MAX_STEPS, "max_tool_calls": 100, "max_attempts": 1, **limits},
            **rest,
        }
    )


def make(
    kind: str, entries: int, seed: str, limits: dict[str, Any]
) -> tuple[TaskContract, dict[str, list[str]]]:
    """The task, and the lines each deliverable must contain."""
    names = {"small": NAMES[:1], "many": NAMES, "chain": NAMES[:4]}[kind]
    diaries = [diary(name, 8 if kind == "small" else entries, seed) for name in names]
    inputs = {f"diaries/{d.name}.txt": d.text for d in diaries}
    if kind != "chain":
        right = {"answers.txt": [f"{d.name}: {d.units} units, due {d.due}" for d in diaries]}
        objective = "For each diary in diaries/, write what is finally agreed to answers.txt."
        requirements = [
            "One line for each order, in exactly this form: '<name>: <units> units, due <YYYY-MM-DD>'."
        ]
    else:
        rng = random.Random(f"{seed}/stock/{entries}")  # noqa: S311 (test data, not a secret)
        stock = {d.name: rng.randrange(0, 60) for d in diaries}
        price = {d.name: rng.randrange(3, 30) for d in diaries}
        inputs["stock.csv"] = "order,in_stock\n" + "".join(f"{n},{s}\n" for n, s in stock.items())
        inputs["prices.csv"] = "order,euros_per_unit\n" + "".join(f"{n},{p}\n" for n, p in price.items())
        buy = {d.name: max(0, d.units - stock[d.name]) for d in diaries}
        cost = {n: b * price[n] - (100 if b >= 150 else 0) for n, b in buy.items()}
        dates = sorted(diaries, key=lambda d: (d.due, d.name))
        right = {
            "buy.txt": [f"{n}: buy {b} units" for n, b in buy.items()],
            "cost.txt": [*(f"{n}: {c} euros" for n, c in cost.items()), f"Total: {sum(cost.values())} euros"],
            "order.txt": ["First to last: " + ", ".join(d.name for d in dates)],
        }
        objective = (
            "Plan the buying for the orders in diaries/: how much to buy, what it costs, and in which order."
        )
        requirements = [
            "buy.txt: for each order a line '<name>: buy <n> units'. It is the units finally agreed minus the "
            "units in stock.csv, and never below 0.",
            "cost.txt: for each order a line '<name>: <n> euros'. It is the units to buy times the price in "
            "prices.csv, minus 100 euros if 150 or more units are bought. Then a line 'Total: <n> euros'.",
            "order.txt: one line, 'First to last: <name>, <name>, ...', by the due date finally agreed.",
        ]
    return (
        _contract(
            kind,
            limits,
            inputs,
            objective=objective,
            requirements=requirements,
            deliverables=list(right),
            verification=[{"type": "file_contains_all", "path": p, "texts": t} for p, t in right.items()],
        ),
        right,
    )
