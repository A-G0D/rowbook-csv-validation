MIT License - Copyright (c) 2026 Project contributors

# Large CSV check and version pin (panel.html)

`panel.html` is an inline fragment. Paste it as the first child of the host `<main>`. It adds one `<details id="lv-root">` with a scoped `<style>` and one IIFE script. All DOM ids, classes and data attributes use the `lv-` prefix, and JS identifiers are local to the IIFE. It does not touch the host's small-data editor or legacy JSON restore. It uses no storage, network or dependencies, and works under `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'` from `file://`.

## Workflow
1. Choose a baseline CSV and a revision CSV. Enter the key column (revision naming) and, optionally, a required numeric column.
2. **Validate & diff** streams each file in 128 KiB `File.slice` chunks.
   - Each chunk goes through a fatal incremental `TextDecoder`, an incremental SHA-256 of the original bytes, and a strict CSV state machine.
   - The state machine keeps its state across chunks, so embedded newlines, split quotes, CRLF and split UTF-8 sequences are handled.
   - Structural problems are fatal and keep nothing: ragged widths, stray or unterminated quotes, data after a closing quote, bare CR, blank lines, duplicate or empty headers, invalid or truncated UTF-8, and any bound exceeded.
3. If the header sets differ, the migration box appears. Enter `baselineName=>revisionName` lines, tick the confirmation, and press **Re-analyze loaded files**.
   - The mapping must be one-to-one with known names and no collisions.
   - After mapping, the baseline column set must equal the revision column set exactly.
   - There is no auto-pairing. The audit table shows original and mapped names.
4. Quality findings are grouped: `empty-key`, `numeric-invalid`, `dup-key-exact` and `dup-key-conflict`, each with a count and at most 5 samples.
   - Empty keys and invalid numerics block pin issuance.
   - Duplicate keys do not block a pin.
5. The diff is deterministic and keyed:
   - identical rows, changed rows (counted per field), added and removed rows;
   - duplicate-key groups that are identical multisets on both sides;
   - ambiguous keys, which are reported and never paired.
   - Samples are capped at 20 per category.
6. A pin is issued as plain text, with copy and download buttons.
   - To verify, paste the expected pin and re-run on the re-imported files, again choosing baseline and revision and re-entering key, numeric column and migration.
   - A malformed, self-inconsistent or mismatching pin fails closed: state `fail`, no pin shown, mismatching fields named.
   - Pins are never replaced silently. Each run clears the previous pin, and the status notes when a new pin differs from the last one shown.

**Cancel:** Escape or the button stops further reads at the next chunk boundary. Partial results are discarded, and late async work is ignored through a per-operation token. Changing a file also invalidates everything.

## Limits (constants in the script, exposed as `data-lv-limits`)
| Bound | Value |
|---|---|
| bytes per file | 16 MiB |
| data rows per input | 50,000 |
| columns | 64 |
| cells per input | 1,000,000 |
| field length | 8,192 UTF-16 units |
| inputs held in memory | 2 (baseline and revision) |
| samples | 20 per diff category, 5 per quality group |
| pin text accepted | 2,000 chars |

Only counts and bounded samples are rendered. No raw-data export and no JSON copy of the data are produced.

## Pin format (`LVPIN1`)
The pin lines are `rev-sha256`, `rev-bytes`, `rev-rows`, `base-sha256`, `base-bytes`, `base-rows`, `contract-sha256`, `migration-sha256`, `lineage-sha256`, then `pin-sha256`.
- `contract` is the JSON `{v,columns(revision),key,numeric,limits}`.
- `migration` is the JSON `{base:originalHeader,pairs:sortedRenames}`.
- `lineage` is the SHA-256 of `lvlineage1\n<base>\n<rev>\n<contract>\n<migration>`.
- `pin-sha256` is the SHA-256 of all preceding lines, each ending in `\n`.

### Trust assumptions and limitations
- The pin is **detached and unauthenticated**. It detects corruption and tampering only if the pin travels over a channel the attacker cannot alter. Whoever can change both the file and the pin can forge a match. There are no signatures or keys.
- The self-checksum catches accidental edits only.
- SHA-256 collision resistance is assumed.
- The pin covers bytes, header contract and lineage. It does not cover quality findings or diff content.
- The pin does not cover the host page code itself.

## Test
`BROWSER_PATH=/path/to/chromium python3 -B large_check.py` runs one headless Chromium process, sequentially, against `index.html` next to the script (opened via `Path.as_uri()`). The page must be the host with `panel.html` inserted.
- Inputs go through `set_input_files` memory payloads, so nothing is written. External requests are aborted and none is expected.
- Interaction is by keyboard: Enter on buttons, Space on Cancel, and Escape.
- Waiting is by Python polling on `data-seq` and `data-state`, never `wait_for_function`.
- The test installs an init script (not subject to the page CSP) that holds the second chunk read until F9 is pressed, so mid-parse cancel is deterministic. F8 arms the gate and F7 disarms it. This depends on the page using `Blob.prototype.arrayBuffer`.
- Coverage:
  - Interface ids and limits.
  - Multiline, quoted, CRLF and Unicode data, plus a UTF-8 sequence and a quote pair that straddle the chunk boundary.
  - Eleven malformed or over-limit inputs.
  - Progress, then cancel via Escape and via the button, stale-work check, and a successful retry.
  - Duplicate keys and quality gates.
  - Five unsafe migrations and one good migration, with an audit check.
  - Pin recomputation with `hashlib` and `json`, a verified re-import, and four tamper cases.
  - A 50,000-row benchmark that is timed from file input through validation, diff and pin.
- All diffs are compared with a `csv` + `Counter` oracle.
- Heap is reported as `JSHeapUsedSize` from CDP `Performance.getMetrics` (baseline, sampled peak, after). This is a JS-heap proxy only, not process RSS, and the sampled peak is a lower bound. There are no fixed speed assertions, only a 180 s timeout.
- The output is PASS/FAIL lines with a nonzero exit code on failure.

## Self-critique
- The 50,000-row rejection path is **not exercised**, because the brief forbids inputs over 50k rows. The field-length and column-count bounds are tested instead. The row and cell checks are simple comparisons but untested.
- The SHA-256 is hand-written to allow streaming. It is checked against `hashlib` in the tests but is not constant-time and not a vetted library.
- Both inputs are held as arrays of strings (up to about 100k rows). This is bounded but not small. Cancellation granularity is one chunk, and a single long chunk blocks the UI briefly.
- Comparison is exact string equality, with no numeric or Unicode normalisation. A BOM is stripped by `TextDecoder` but still hashed. Sorting of mapping pairs uses UTF-16 order, which differs from Python only for astral versus high-BMP names.
- Header names containing `=>` or newlines cannot be mapped.
- The key and numeric columns use revision naming. Edits to them apply on re-analyze, not on file load.
- A file modified on disk mid-read could yield inconsistent bytes. The size is read once and is not re-verified.
- The clipboard API may be refused on `file://`. The fallback selects the text. Download uses a blob anchor.
- Focus moves to Cancel while running. The panel's `<style>` is scoped by id, but host CSS with `!important` could still leak in.
- The test's gate and F-key hooks, the oracle's leniency (Python's `csv` is more permissive than the strict page parser), and the use of status text substrings ("unknown", "collision", "confirm") are mild coupling to my own wording. The data attributes (`data-state`, `data-seq`, `data-lv-k`, `data-lv-pin`, `data-lv-limits`) are the stable interface.
- Not tested: a very large (16 MiB) file, visual layout, and screen-reader behaviour.
- Test-first run was impossible here, because I had no tool access. Neither the page nor the tests have been run, so some assertions may need adjustment on a first execution.
