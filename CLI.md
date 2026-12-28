# rowbook CLI guide

`rowbook.cjs` is a portable, dependency-free Node 22+ command line for validating and comparing CSV files with the same engine as the offline browser pipeline. It writes deterministic JSON reports containing a data pin, input hashes and provenance. Reports are saved create-only and are never overwritten.

Files: `engine.cjs` (template that receives the browser core, plus the adapter), `rowbook.cjs` (CLI), `cli_check.py` (independent checks), this guide.

License: MIT, Copyright (c) 2026 Project contributors.

## Requirements

- Node 22 or newer on `PATH`. No `npm install`. No network access at runtime.
- `engine.cjs` must have had its template marker line substituted with the browser core. If it has not, every engine-backed command exits 7 with `ENGINE_LOAD`.
- POSIX-like filesystem with hard links for saving reports. If hard links are unsupported, saving fails closed (exit 4). It does not fall back to a rename that could overwrite.

## Commands

```
rowbook compare  BASE.csv REV.csv --key NAME [--numeric NAME] [--migration FILE]
                 [--confirm-migration] [--expect-pin TEXT | --expect-pin-file FILE]
                 [--include-samples] [--max-bytes N] [--out REPORT.json]
rowbook validate FILE.csv --key NAME [--numeric NAME]
                 [--expect-pin TEXT | --expect-pin-file FILE]
                 [--include-samples] [--max-bytes N] [--out REPORT.json]
rowbook batch MANIFEST.json --out-dir DIR [--max-bytes N]
rowbook verify-pin REPORT.json (--expect-pin TEXT | --expect-pin-file FILE)
rowbook inspect REPORT.json
rowbook recover DIR [--apply] [--min-age SECONDS]
```

- `validate` is a compare of the file with itself. It still runs the quality gate and produces a pin, summary and hashes.
- `--key` and `--numeric` must be exact, case-sensitive header names in the revision (or in the file for `validate`). Missing or duplicated header names are refused.
- Baseline columns are located through the migration's `bmap`, so renamed or reordered columns map correctly. A key or numeric column with no baseline source is refused.
- `--migration` is a text file with one `old=>new` per line. Without it, an empty migration text is passed to the engine. Bad migrations are refused (`BAD_MIGRATION`, exit 1). `--confirm-migration` passes the confirmation flag through to the engine.
- Any blocking quality issue in either input is refused (`BLOCKING_QUALITY`, exit 1). Duplicate keys do not block.
- Without `--out`, the report is written to stdout and nothing is saved. With `--out`, the report is saved atomically and a one-line JSON status is printed.
- `--include-samples` adds the engine's samples to the report. Samples may contain raw cell values. By default no raw rows or samples are included.
- `--max-bytes` can lower the byte limit below the engine's limit (16,777,216 bytes). It cannot raise it.
- Output file names must match `[A-Za-z0-9_][A-Za-z0-9._-]{0,150}`. They cannot start with a dot, which keeps temp names unambiguous.

### Manifest (`batch`)

```json
{
  "version": 1,
  "jobs": [
    {"name": "q1", "op": "compare", "base": "q1_old.csv", "rev": "q1_new.csv",
     "key": "id", "numeric": "amount", "migration": "q1.mig", "confirmMigration": false,
     "expectPinFile": "q1.pin", "includeSamples": false},
    {"name": "q1-self", "op": "validate", "file": "q1_new.csv", "key": "id"}
  ]
}
```

- Paths are relative to the manifest's directory.
- The manifest is validated strictly (unknown keys, bad names, duplicate names) before any job runs. A bad manifest exits 2 and writes nothing.
- Jobs run sequentially, one worker, in manifest order. A failed job does not stop the others.
- Each report is saved as `DIR/<name>.report.json`. `DIR` must already exist.
- Per-job status is `created`, `identical` or `failed`, with the per-job exit code and error code.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success (`created` or `identical`) |
| 1 | Refused by the engine: bad CSV, bad key/numeric name, bad migration, blocking quality, pin invalid or mismatched |
| 2 | Usage error or invalid manifest |
| 3 | Input rejected: symlink, non-regular file (FIFO, device, directory), missing, over the byte limit, changed while reading, invalid UTF-8 text input |
| 4 | I/O error (output directory missing, write or link failure, hard links unsupported) |
| 5 | Report conflict: the target exists with different content or is not a regular file. `recover` also uses 5 when it finds a conflict. |
| 6 | Report corrupt: unparseable, wrong format, integrity hash mismatch |
| 7 | Internal error, including engine not loadable |
| 8 | `batch` finished with at least one failed job |

Errors are printed to stderr as `{"ok":false,"error":{"code":...,"exit":...,"message":...}}`. Failures never save a report.

## Report format

The file is canonical JSON (sorted keys, 2-space indent, trailing newline), format `rowbook-report/1`:

- `body.summary`: the engine's flat integer summary.
- `body.pin` and `body.pinCheck`: the pin text, and whether an expected pin was verified.
- `body.data`: for each input, the engine's `sha`, `size`, row count and column count.
- `body.contract`: operation, key, numeric, migration hash, `bmap`, limits, quality gate and issue counts.
- `body.provenance`: tool and engine versions, input base names with byte count and independent SHA-256, and options.
- `body.samples`: only with `--include-samples`.
- `integrity`: SHA-256 of the canonical body. It detects accidental corruption. It is not a signature and does not authenticate the author.

Reports contain no timestamps, hostnames, absolute paths or process ids. Identical inputs and options give byte-identical reports, which is what makes idempotent retry possible. The Node version is not recorded, so a different engine build with the same tool version could also produce the same bytes.

## Safe ingestion

- The final path component is checked with `lstat`. Symlinks and non-regular files are refused before any `open`, so a FIFO cannot block the process.
- The file is then opened with `O_NOFOLLOW` and `O_NONBLOCK` where available. The opened file's device and inode must match the checked one.
- The size limit is enforced before the buffer is allocated. Reads must return exactly the stat size, and any growth or shrinkage is refused.
- Side files are capped: migration and pin files at 64 KiB, manifest at 1 MiB, reports at 32 MiB.
- Only the last path component is checked. A symlinked parent directory is followed.

## Atomic create-only save

1. If the target already exists, classify it without writing: byte-identical is `identical` (exit 0), anything else is `conflict` (exit 5).
2. Create `.<name>.rb-<pid>-<16 hex>.tmp` in the same directory with exclusive create (`wx`). Write all bytes and `fsync` the file.
3. `link(temp, final)`. The link fails with `EEXIST` rather than replacing anything. This is the single atomic publish step.
4. `fsync` the directory (where supported), unlink the temp this process created, and `fsync` the directory again.

The final name only ever appears with complete, fsynced content. The tool never renames over, truncates, or deletes an existing report. It only removes the temp file it created itself, or recovery-eligible temps (below).

Fsync is best-effort where the platform or filesystem does not support it (`EINVAL`/`ENOTSUP` for files, directory fsync unsupported on some platforms). Durability then depends on the OS.

## Interruption recovery protocol

A crash can leave one of three states:

| State after crash | Meaning | What `recover --apply` does |
|---|---|---|
| Only a temp file, valid report | Died after fsync, before link | Roll forward: link it to the final name, then remove the temp |
| Final and temp both present (same content) | Died after link, before cleanup | Remove the redundant temp |
| Only a temp file, truncated or invalid | Died during write | Discard the temp |
| Temp valid, but the final exists with different content | Conflict | Touch nothing, exit 5 |

Procedure:

1. Re-run the original command. It is idempotent. Leftover temps never block it: a retry yields `created` or `identical`.
2. Optionally inspect leftovers first: `rowbook recover DIR`. This is a dry run and changes nothing.
3. Apply: `rowbook recover DIR --apply`. Add `--min-age 0` only if you know no writer is active.

Safeguards in `recover`:

- It considers only names matching the exact temp pattern above, and only regular files. Everything else in the directory is ignored.
- Temps younger than `--min-age` (default 300 s) are skipped, as are temps whose writer pid is still alive on this host.
- Removal re-checks that the file is still the same inode that was examined.
- Rolling forward publishes only content that passes the integrity check. It does not re-derive the report from the inputs.

## Idempotent retry and concurrency

- Same inputs and options to the same `--out` give `identical` (exit 0). Different content gives `conflict` (exit 5). A conflicting report is never replaced. Choose a new name or remove the old file yourself.
- Concurrent writers to the same name are safe: the hard link has exactly one winner. The loser re-reads the published file and reports `identical` or `conflict`. Writers to different names do not interact.

## Verifying a pin without the data

`verify-pin` checks the report's integrity hash and compares the pin text byte-for-byte with an expected pin. It needs neither the CSVs nor the engine. To verify against the data, rerun `compare` or `validate` with `--expect-pin` or `--expect-pin-file`, or paste the pin into the browser UI.

## Limitations

- Everything is held in memory. Each CSV is read into a buffer, copied into a `Blob`, then parsed by the engine. Peak memory is a multiple of input size, up to 16 MiB per file and 50,000 rows per file (the engine's limits).
- The CLI is single-process and sequential. Batch jobs are not parallelised.
- Windows has not been designed or tested for: no-follow open flags, directory fsync and pid liveness checks behave differently there.
- Hard links are required. Some network and FAT-style filesystems do not support them.
- `recover` cannot tell a dead writer from a live one on another host or in another pid namespace. The age check is the only protection there. pid reuse can cause a stale temp to be skipped (safe), never wrongly removed while the real writer is alive on the same host.
- The report integrity hash is not tamper-proof. Anyone who can edit the file can recompute it.
- `--include-samples` can write raw cell values into reports. Treat such reports as sensitive.

## Assumptions about the injected core

The adapter was written against the interface description only, without running it against the real core. These are the assumptions most worth checking first:

- `mkPin` and `diff` receive the object returned by `lvMig` (and its `bmap`). Passing the migration text instead would require a one-line change in `engine.cjs`.
- With identical headers and no `--migration`, an empty migration text is acceptable to `lvMig` and maps columns by name.
- `loadCsv(...).rows` has one entry per data row (excluding the header), so `rows.length` is compared against `LIM.rows`.
- A blocking-free `quality` result has `blocking === 0`. Any other value, or a non-number, is refused.
- `verifyPin` returns `{mism: []}` on success. A result with neither `bad` nor an array `mism` is refused.
- The core defines `LIM`, `LvErr`, `loadCsv`, `lvMig`, `quality`, `diff`, `mkPin` and `verifyPin` at module scope, so they are visible to the adapter.

## Checks

`python3 -B cli_check.py` runs the independent checks. It uses one temporary directory, makes no network requests and installs nothing. It needs Node on `PATH`. The browser-parity check also needs Playwright (sync), `BROWSER_PATH`, `index.html`, `large_check.py` and `seeds.csv`. Missing prerequisites are reported as FAIL rather than skipped.

What it covers: determinism, privacy of default reports, idempotent retry and conflict, two genuinely concurrent writers synchronised at the link step, deterministic crash injection through a child-process preload (before and after the link), recovery including decoy files, corruption, refusals (symlink, FIFO, directory, oversize), malformed CSV, duplicate keys, multiline and unicode content, migrations and `bmap`, batch, browser-versus-CLI summary and pin parity with a negative control, and a bounded benchmark (50,000 rows, at most 3 trials, single worker).

What it does not cover:

- Row-limit refusal (it never generates more than 50,000 rows).
- Windows.
- Non-hard-link filesystems.
- Real power-loss durability. fsync behaviour cannot be verified from user space.

This guide contains no measured results. Run the checks to obtain them.

## Risk and critique

- **Unexecuted code.** The adapter, CLI and checks were written without access to the core and without running anything. Assume there are defects until `cli_check.py` passes on your machine. Failures in the checks may be fixture assumptions (for example, what the core treats as blocking) rather than CLI bugs. The check output says which.
- **Interface guesses.** See the assumptions above. A wrong guess fails closed (refusal or exit 7) but may block valid use.
- **Hard-link publish is conservative but unusual.** It trades portability (some filesystems) for a hard no-overwrite guarantee. A rename-based scheme would be more portable but cannot provide create-only semantics.
- **Recovery is heuristic.** The age and pid checks reduce, but cannot eliminate, the chance of acting on another writer's in-progress temp. Run `recover` in dry-run mode first, and do not run it while jobs are active against the same directory if you can avoid it.
- **Integrity is not authenticity.** Pins and hashes show the data and report match each other, not who produced them.
- **Determinism depends on the core.** If the core's pin or summary is not deterministic across versions, the same inputs can produce different reports, and idempotent retry will report a conflict.
- **Browser parity is only as strong as the shared core.** If the browser and CLI used the same flawed logic, matching results would not reveal it.

## License

MIT License

Copyright (c) 2026 Project contributors

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
