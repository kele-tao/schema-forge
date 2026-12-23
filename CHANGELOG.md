# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.0.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [1.1.0] - 2026-12-23

### Added

- `validate --write-baseline FILE` and `--baseline FILE`: record the violations a
  file has today as `(column, rule) -> count` pairs and afterwards fail only on
  new ones, so a contract can be adopted on data that is already dirty.
- Every violation carries a rule code (`type`, `enum`, `pattern`, `format`,
  `required-empty`, `required-missing`, `unknown-column`). Reports, baselines and
  `--json` (`by_column`, `by_code`, `baseline`, `violations[].code`) key on it.
- `validate` prints a "where they fail" table: violations per column, their
  share of the total and the dominant rule, computed over the whole file rather
  than over the `--max-errors` sample.
- Redesigned terminal reports (`style.py`): colour-coded type families, a
  confidence bar per column, an `attention` summary line, aligned section rules
  and coloured verdicts. `explain --schema` renders through the same renderer as
  `explain`, so both paths look identical.
- `--no-color` is accepted after the subcommand as well as before it.

### Security

- Evidence rows baked into the schema, and the mismatch notes, mask PII values.
  v1.0.0 wrote the raw card number of the sampled rows into the `x-schema-forge`
  evidence of the schema it told you to commit — the opposite of its own masking
  advice. The contract hash is unchanged, because evidence is not part of the
  enforced projection.

### Fixed

- Redirected output on a Windows console with a legacy code page (cp936 and
  friends) no longer raises `UnicodeEncodeError` on the box-drawing glyphs.
- `benchmarks/work/` is git-ignored; `.gitignore` previously named a path the
  benchmark script never writes.

## [1.0.0] - 2026-11-23

### Added

- `schema-forge infer` streams CSV, TSV, JSON Lines and JSON arrays and infers a
  per-column contract: type, confidence, null ratio, numeric and length stats,
  enum detection, regex pattern induction, PII detection and masking advice.
- Emits JSON Schema draft 2020-12, a human-readable Markdown contract and a
  `schema.lock.json` with stable SHA-256 fingerprints for drift detection.
- `schema-forge validate` with row-level locators, `--max-errors`, `--sample`,
  strict/lenient handling of unknown columns, lock verification and JSON output.
- `schema-forge diff` classifies every change as breaking or compatible and prints
  migration guidance; exits 1 when the contract breaks.
- `schema-forge explain` shows the confidence decomposition and the evidence rows
  behind one column's inferred type.
- Constant-memory streaming inference; deterministic byte-identical output.
