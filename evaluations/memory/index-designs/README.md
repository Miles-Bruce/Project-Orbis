# Search index designs, measured before choosing (2026-12-23)

[measure.py](measure.py) compared three ways to search the memory store, all on the same data, before
the index round chose one. The data was the benchmark's notes corpus and ORBIS's own docs at `v0.3.0`,
stored at the shipped settings (`cdc-2k-z19`).

- **A**: the step 4 index (commit `ffc1960`). It kept one row per word and item, a packed list of units, and a word list per item.
- **B**: a compact index. It keeps one row per word covering many items (a "block" of at most 768 bytes), packs each item's entry as small numbers, keeps one row of packed units per item, and has no word list per item.
- **C**: no stored index. Search reads and splits every latest text item at search time.

Index cost is the whole file with the index minus the file without it (the base), after `VACUUM`.
Search time is the median of the questions in `search-questions.yaml`, run on one Windows 11 laptop.

| Data | Versions | Raw bytes | Latest text | Base file | A | B | C | Search ms A / B / C |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| all notes | 6,003 | 12,454,625 | 4,070,515 | 7,761,920 | +4,288,512 (55%; 714 B/version) | +847,872 (11%; 141 B/version) | 0 | 8.8 / 4.7 / 533 |
| notes 200 B to 1 KB | 2,714 | 1,272,804 | 408,863 | 1,314,816 | +643,072 (49%; 237 B/version) | +135,168 (10%; 50 B/version) | 0 | 1.7 / 0.9 / 102 |
| notes 200 to 300 B | 756 | 182,728 | 58,520 | 319,488 | +135,168 (42%; 179 B/version) | +53,248 (17%; 70 B/version) | 0 | 0.5 / 0.3 / 24 |
| docs at v0.3.0 | 16 | 229,018 | 229,018 | 229,376 | +233,472 (102%; 14592 B/version) | +118,784 (52%; 7424 B/version) | 0 | 0.9 / 0.6 / 25 |

## What was chosen

B on its own would miss the goal: notes under 1 KB would sit about 14% above their raw size, and the docs index would add 52%. C costs no space, but its search time grows with the text: about 100 ms per 0.4 MB here, and 533 ms for all the notes.

The store now uses both:

- a scope with less than 512 KiB of latest text is searched by reading it (C);
- above that, the scope gets a compact stored index (B);
- the index is dropped again below 256 KiB.

Both ways rank the same, because they use the same splitting and the same BM25 code. The tests and the search evaluation check this.

## Running it again

The script measures A through the store itself. Today's store no longer has the step 4 index, so the A column only comes out as above with the code of commit `ffc1960`, for example in a `git worktree` of that commit. B and C don't depend on the store's index code.
