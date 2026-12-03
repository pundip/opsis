"""SQL that people write: transforms, SQL Lab and the agent (ADR-032, ADR-040).

- `functions`: the allow-lists of functions, by the names sqlglot and DuckDB give them.
- `gates`: gate 1 (sqlglot) and gate 3 (DuckDB's own parser). Gate 2 is in
  `compile` (the names become CTEs over snapshot files) and gate 4 is the locked
  connection (`opsis.query.locked`).
- `compile`: a transform's definition as one query: its steps become a chain of
  CTEs, `prev` is the step before.
- `lineage`: which input columns reach the output unchanged, and what mixes rows:
  how a rule of an input can be carried onto the transform's table (R3).
"""
