# Memory between runs

Two separate runs of one agent, `note-keeper` ([agent.yaml](agent.yaml)):

1. **Store** ([store/task.yaml](store/task.yaml)): the agent stores a note in the memory scope
   `project:demo` with `memory_store`. A person approves it first.
2. **Recall** ([recall/task.yaml](recall/task.yaml)): a new run finds the launch budget with `memory_search`,
   reads the passage with `memory_read`, and writes it to `budget.txt`.

| Rule | How |
|---|---|
| Three-way grant | The agent asks for `project:demo` (`memory_scope`), each task narrows to it, and [policy.yaml](policy.yaml) grants it under `memory.agents.note-keeper` |
| A scope that isn't granted looks empty | Listing, searching or reading it answers exactly as for an empty scope |
| A person approves each store | `memory_store` is sensitive unless the policy sets `memory.store_risk: low` (memory poisoning, threat T40) |
| Recalled text is data, not instructions | Every result says where it came from (scope, item, version, who stored it, which run, when) and reaches the model labelled untrusted |
| No forgetting by agents | There is no tool for it; the owner runs `orbis memory forget` |
| Secrets are refused | Named secrets and common API-key shapes, in the text and the name |

## Try it (free, offline)

Run these from the repository's top folder, **in a terminal**, so you can answer the approval prompt for
the store. The model is scripted: it makes the same calls every time and spends nothing.

```bash
orbis run examples/memory/store/task.yaml --agent examples/memory/agent.yaml \
  --policy examples/memory/policy.yaml --script examples/memory/store/script.yaml
# answer y when asked about memory_store

orbis memory list project:demo        # the note, stored by agent:note-keeper@0.1.0 in that run

orbis run examples/memory/recall/task.yaml --agent examples/memory/agent.yaml \
  --policy examples/memory/policy.yaml --script examples/memory/recall/script.yaml
orbis trace <run id>                  # memory_search and memory_read, with the item and its hash
```

**What a scripted run does not prove:** a scripted model writes its files whatever memory returned, so both
runs pass their verifiers even if you answer no, or run them without a terminal (then nobody can approve
and the store is refused). `orbis memory list` and `orbis trace` show what really happened. The tests check
what memory returned in every call: [tests/test_memory_tools.py](../../tests/test_memory_tools.py).

To remove the note afterwards: `orbis memory forget project:demo notes/launch.md`. That cleans the memory
file only; it lists the runs above, whose own files and history still hold copies of the note.

## Replay

Add `--record` to either run, then replay it with `--replay <recording>`. Replay serves the memory results
from the recording and never opens the memory store, so it gives the same answers after the note is
forgotten, and it never changes memory.
