[CI gating and local approval](GATING.md)

[Batch validation, comparison and recovery CLI](CLI.md)

[Large CSV comparison and detached pin verification](LARGE.md)

# Rowbook

Offline tabular data quality and dataset versioning in one HTML file. No server, network, third-party code or persistence. Everything stays in the tab until you export JSON.

## Quick walkthrough
1. Open `index.html` from disk in Chromium (`file://`).
2. **Import**: choose a CSV (UTF-8, up to 2 MB and 20,000 rows) or paste text and press *Parse text* (Ctrl+Enter).
3. **Schema**: types are inferred. Edit type, required, min/max, unique, key (composite primary key) and group per column, then press *Validate*. Edits mark results stale and cancel in-flight work.
4. **Quality**: issues are grouped by kind and column with source references (`row N (line M)`). If a group column is set, errors are also counted per group value. The row list is capped.
5. **Snapshot** is enabled only for fully valid data. **Compare** two versions by primary key (added, removed, changed, with field diffs). **Export** writes `rowbook-history.json`. **Restore** replaces the history, and only if the whole file passes all checks.

Trying the fixture: `seeds.csv` has no key. Add an `id` column (1..210), mark it as the key, and set `variety` as the group.

## Verify
`BROWSER_PATH=/path/to/chromium python3 -B verify.py` (Python Playwright, headless Chromium, only `file:`/`blob:` requests allowed). It drives the real DOM and compares results with an independent Python oracle. It also runs a light benchmark and exits nonzero on any failure. **The suite was written without the ability to run it, so no pass/fail results are claimed here. Run it yourself.**

## Architecture (index.html)
- **Parser**: a strict state machine over chunks of 20k characters, yielding to the event loop between chunks. It handles quotes, escaped quotes, commas and newlines in quoted fields, and CRLF/LF. It rejects bare CR, stray quotes, text after a closing quote, unterminated quotes, empty or duplicate headers, and over-limit input. Ragged rows are row errors.
- **Validator**: batches of 200 rows with a progress bar. A run id guards against stale results. Rules per row: ragged, required, type (finite numbers only; `NaN`, `Infinity` and `1e999` are rejected), range, unique, composite key.
- **History**: each version stores schema and raw string cells. Its SHA-256 (own implementation) covers `[parent, label, created, schema, rows]` as JSON. Restore checks exact shape and bounds, parent links, recomputed hashes, and re-validates every version against its schema. Nothing is assigned until all of this passes.
- **Rendering**: only `textContent` and `setAttribute`; there is no `innerHTML`. A CSP forbids network access.
- Tests use `window.Rowbook` (parse, validate, run) only for benchmarking. The E2E flow uses real inputs and clicks.

## Limits
2 MB input, 20,000 rows, 64 columns, 10,000 characters per field, 100 characters per name, 20 versions, 8 MB total history, 9 MB restore file, 200 listed row errors and diff entries, 20 field diffs per row, 100 distinct groups (others pooled), 5 source samples per issue group.
Diffs compare raw text (`1` vs `1.0` is a change) and need identical non-empty key column sets. Other columns may differ. Unique compares raw text. Whitespace is not trimmed for typing (` 5` is an invalid integer); whitespace-only cells count as null. Memory use is roughly several times the input size.

## Security notes
Exports contain raw data in plain text, unencrypted. The hash chain detects accidental edits, partial tampering and reordering. It is **not authentication**: anyone can rewrite a file and recompute every hash, and verify.py shows this on purpose. The `created` time is self-reported.

## Critical self-review
- Not executed here: selectors and timing assumptions are untested, and a Chromium version difference could break a check. Check `verify.py` output first.
- Own SHA-256 was written from the algorithm (constants derived from primes). The suite compares it with `hashlib`, but treat that as a check, not a proof.
- Validation yields per 200 rows, but parsing and restore validation of large histories are synchronous in places, so the UI can pause briefly near the limits.
- Schema edits restart validation manually; auto-validate would be friendlier but noisier.
- Strictness may reject real-world CSV (blank lines, bare CR, loose quotes) rather than guess.
- Only type, range, uniqueness and key rules exist; there are no cross-column or regex rules by design.
- Restore replaces the current history without a confirmation dialog; the button label says so.
- Whether the browser permits programmatic downloads under the CSP is assumed from Chromium behaviour; if blocked, remove the CSP line.

## Data attribution (separate from code license)
`seeds.csv` is derived from the UCI Seeds dataset: Charytanowicz et al., UCI Machine Learning Repository, DOI 10.24432/C5H30K, licensed CC BY 4.0. It was converted from whitespace-separated text to CSV with a header. The synthetic `id` column is added only by `verify.py`, in memory. The MIT license covers the code only.

## License
MIT, see LICENSE.
