# Historical-data reconciliation · 2026-12-22

This checkpoint branch preserves the complete local V2 dataset.

- Local: 19 finished quarters, 9,500 unique accessions (0 duplicates), 47 marks.
- Remote `historical-data` @ 089d806: 2022Q1 and 2022Q2, 100 rows each (unfinished), 1 mark.
- Verified: every remote accession and the single remote mark are present and
  identical locally. There is no content conflict; the local dataset is a
  strict superset.
- `historical-data` was deliberately left untouched to avoid rewriting shared
  history. A maintainer can fast-forward or cherry-pick this checkpoint.
- SHA-256 sums for every JSON checkpoint are in `INTEGRITY.sha256`.
