# Memory store benchmark

The benchmark for the memory store (Milestone 3, [plan](../../docs/milestone-3.md)).

| File | What it is |
|---|---|
| [expectations.md](expectations.md) | What we expect for each corpus, written before any run |
| [search-questions.yaml](search-questions.yaml) | The keyword search questions, written before any search code |
| [results/](results/) | Results files: `<date>-<machine>.json` and the Markdown report made from it. First: [2026-12-22-win11-laptop.md](results/2026-12-22-win11-laptop.md) |

ORBIS quotes savings or speed numbers only from a committed results file, next to the corpus, the settings
and the baseline.

## Running it

From a clone of this repository (the corpora are read from its git history), with ORBIS installed:

```bash
python -m orbis.memory.bench --machine my-laptop
```

It downloads nothing and spends nothing. A full run takes a while (most of it is the timed runs, which go
one at a time); `--smoke` is a tiny version that checks the pipeline in seconds. The machine label goes into
the file name and the report; the host name, user name and paths are never written.
