# Memory keyword search results: 2026-12-22, win11-laptop-index

> Made from [2026-12-22-win11-laptop-index-search.json](2026-12-22-win11-laptop-index-search.json) by `python -m orbis.memory.bench --search`. Questions, committed before the search code: [search-questions.yaml](../search-questions.yaml). Expectations: [expectations.md](../expectations.md).

- **ORBIS** 0.4.0.dev0, commit `ca4d028`
- **Corpus:** 16 Markdown docs at `v0.3.0` (229,018 bytes), one item each.
- A result is a hit if its unit lies inside an answer section (a section includes its subsections). **Top 5** = the answer is among the first 5 results. **MRR** = mean reciprocal rank (1 for first place, 1/2 for second, 0 if never found).
- **Beats** means a higher top-5 share, or the same share and a higher mean reciprocal rank (fixed before the first run).
- **Index size:** the store file is 221,184 bytes with search off, 221,184 searched by reading the text (the default at this size; 0%), and 323,584 with a stored index (46%). Goal, the search index adds at most 50% to the docs' store file: met by default, met with a stored index.
- **Both ways give the same results:** every question was asked both ways, and the run stops if any result differs. The ranks below are the same for both.

## Results

| Ranking | Wording | Questions | Top 5 | MRR | Mean rank when found | Not found |
|---|---|---:|---:|---:|---:|---:|
| bm25 | same words | 15 | 14 (93%) | 0.78 | 1.8 | 0 |
| bm25 | different words | 15 | 7 (47%) | 0.22 | 6.0 | 5 |
| count | same words | 15 | 10 (67%) | 0.49 | 5.5 | 0 |
| count | different words | 15 | 5 (33%) | 0.23 | 30.3 | 5 |

## Expectations, checked

| Expectation | Measured | Held |
|---|---|---|
| Same-words questions: the answer is in the top 5 for at least 70% of them | 93% | yes |
| Different-words questions: at most 40% (the expected weakness of keyword search) | 47% | **no** |
| Keyword ranking (BM25) beats the naive word-count baseline on both kinds | same: BM25 14 vs count 10 in the top 5; different: BM25 7 vs count 5 in the top 5 | yes |

## Every question

| Id | Wording | Question | BM25 rank | Count rank |
|---|---|---|---:|---:|
| q01 | same | How do I install ORBIS? | 1 | 11 |
| q02 | same | How do I resume an interrupted run? | 2 | 22 |
| q03 | same | How do I record a run and replay it for free? | 1 | 14 |
| q04 | same | What is an evidence bundle and how do I check one? | 1 | 3 |
| q05 | same | How do I approve sensitive tool calls? | 4 | 9 |
| q06 | same | How do I run ORBIS on a free local model with Ollama? | 1 | 2 |
| q07 | same | What are the known limitations? | 3 | 2 |
| q08 | same | How do I report a vulnerability? | 1 | 1 |
| q09 | same | What is the Developer Certificate of Origin sign-off? | 1 | 1 |
| q10 | same | What are the seven harness layers? | 2 | 3 |
| q11 | same | Why SQLite now and PostgreSQL only later? | 1 | 1 |
| q12 | same | What autonomy modes are there? | 1 | 1 |
| q13 | same | What is the useful job in the exit test? | 1 | 5 |
| q14 | same | Why the Apache-2.0 license and not MIT? | 1 | 1 |
| q15 | same | How do tools from MCP servers work? | 6 | 6 |
| q16 | different | Can Claude Code hand work over to it? | 3 | 9 |
| q17 | different | My computer crashed in the middle of a job. Can it pick up where it stopped? | 5 | 26 |
| q18 | different | How can someone else check what the agent did without having to trust me? | 1 | 19 |
| q19 | different | Will the agent change my actual files directly? | 2 | 35 |
| q20 | different | What could go wrong, and what is done about each danger? | 17 | 2 |
| q21 | different | Can I try it without paying or signing up for anything? | not found | not found |
| q22 | different | How is spending kept under control? | not found | not found |
| q23 | different | Why was this programming language chosen? | 4 | 1 |
| q24 | different | What should it become in the long run? | 8 | 204 |
| q25 | different | Who is this aimed at? | not found | not found |
| q26 | different | Can a booby-trapped file trick the agent into doing something bad? | 14 | 4 |
| q27 | different | How do I call it from my own program instead of the terminal? | not found | not found |
| q28 | different | How does it stack up against other agent frameworks? | 4 | 1 |
| q29 | different | If something is deleted from the shared storage, is it really gone? | 2 | 2 |
| q30 | different | Would anyone notice if the history of what happened were secretly edited? | not found | not found |

## Limits of these numbers

- Thirty questions about one set of docs: a single question moves a share by 7 points.
- The questions were written by the same project that wrote the docs, before the search existed; they were not changed after the search was built.
- Keyword search finds words, not meaning. The different-words questions show how often that matters; it is the evidence for or against adding embeddings later (a later milestone, owner decision 3).
