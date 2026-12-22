"""The memory store benchmark suite (M3 step 3, docs/milestone-3.md, "The honest benchmark plan").

Run it from a clone of this repository (it reads the git history):

    python -m orbis.memory.bench --machine my-laptop

It writes ``evaluations/memory/results/<date>-<machine>.json`` and a Markdown report made from it. ORBIS
quotes savings or speed numbers only from a committed results file.
"""
