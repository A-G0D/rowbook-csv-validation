# CI gate for two CSV snapshots

Offline policy gate over a trusted **baseline** CSV and a fresh **candidate** CSV. Files: `gate-core.js` (shared logic, exposes `CIGate`), `gate.cjs` (Node 22 CLI, no installs), `gate-panel.html` (browser panel), `gate_check.py` (tests). Same `CIGate.run` runs in both hosts, so reports are byte-identical. No network, no timestamps, no writes. License: MIT, Copyright (c) 2026 Project contributors.

## Contract

Strict JSON, exact keys, no duplicates, max 8 KiB, UTF-8 without BOM, integers only:

```json
{"schema":"cigate.contract","version":1,
 "columns":["sku","bin","qty","price"],"key":"sku","numeric":"qty",
 "thresholds":{
  "added":{"max":3,"severity":"warning"},
  "removed":{"max":0,"severity":"error"},
  "changed":{"max":100,"severity":"warning"},
  "ambiguous":{"max":0,"severity":"error"},
  "empty-key":{"max":0,"severity":"error"},
  "numeric-invalid":{"max":0,"severity":"error"},
  "dup-key-exact":{"max":0,"severity":"error"},
  "dup-key-conflict":{"max":0,"severity":"error"}}}
```

`columns` is the exact ordered header (2-64 unique names) of both files. `numeric` is a column name different from `key`, or `null`. All eight rules are required. A rule is violated when the candidate count is strictly greater than `max` (0..1000000). Counts of `added`, `removed`, `changed`, `ambiguous` come from the diff; the other four are measured on the candidate.

## Exit codes

| Exit | Code | Meaning |
|---|---|---|
| 0 | ok | no violations |
| 10 | warnings | only warning-severity violations (treat as pass in CI, e.g. `rc=$?; [ $rc -eq 10 ] && rc=0`) |
| 20 | policy-violation | at least one error-severity violation |
| 30 | pin-missing | `CIGATE_PIN` unset or blank |
| 31 | pin-malformed | pin syntax or internal checksum invalid |
| 32 | pin-stale | well-formed pin, but baseline bytes differ from the approved ones |
| 33 | pin-untrusted | well-formed pin, but contract policy/schema/version differs from the approved one |
| 40 | contract-invalid | contract unreadable, non-regular, oversized or fails the schema |
| 41 | baseline-invalid | baseline unreadable, non-regular, malformed CSV, wrong header, or any quality issue |
| 42 | candidate-invalid | candidate unreadable, non-regular, oversized, malformed CSV or wrong header |
| 70 | internal | unexpected error (fail closed) |
| 2 | usage | bad arguments (CLI only, no report; also used by `approve` without `--human-approved`) |

Input limits: contract 8 KiB, CSV 16 MiB / 50k rows (core limits), regular files only. Existing CLIs keep their own exits; these apply to this gate only.

## Report

One line of compact JSON, fixed key order: `schema, version, outcome, code, exit, policy, baseline, counts, violations`. `outcome` is `pass`, `pass-with-warnings`, `fail` or `error`. `policy` is the digest of the canonical contract; `baseline` is the SHA-256 of baseline bytes, set only after the pin matched. `violations` entries are `{code,severity,count,max}` in fixed rule order. No cell values, file names or messages are ever emitted.

## Approval and pin

Approval is a separate, local, explicit act and never happens during `check`:

```
node gate.cjs approve --contract contract.json --baseline baseline.csv --human-approved > pin.txt
```

It refuses unless the contract is valid and the baseline matches the header and has zero quality issues, then prints the pin on stdout. It writes nothing, so it cannot overwrite anything; use `set -o noclobber` when redirecting. Pin format: `cigate-pin/1:v<version>:<baseline sha256>:<policy digest>:<checksum>`; the checksum is SHA-256 over the pin prefix, schema, version, baseline digest and policy digest.

CI reads the pin only from the environment variable `CIGATE_PIN`. There is no flag, file or repository fallback, and nothing in the candidate can supply it. Store it as a protected, masked variable that pull-request code cannot change, and review changes to the baseline or contract before running `approve` again. Order of checks: contract, pin syntax, policy binding (33), baseline bytes binding (32), baseline validity, then candidate and comparison. Failures never leave a stale success: each run is a fresh process, and the panel clears its report before every run. Failures need no re-approval to recover: fixing the candidate with the same baseline and policy passes under the same pin.

```
CIGATE_PIN="$PROTECTED_PIN" node gate.cjs check --contract c.json --baseline b.csv --candidate new.csv
```

Contract whitespace and key order do not matter (the digest is over canonical form). Any change to thresholds, severities, columns, key or numeric changes the digest and yields 33.

## Browser panel

Insert `gate-panel.html` inside the existing `<main>` after `gate-core.js` is inlined. It works under `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'` and uses no eval. Paste the pin you retained separately; it is not stored. The panel has no approve function. Report text is in `#cig-report`; `data-run` (per-submit counter) and `data-exit` are set only when a run finishes.

## Tests

`BROWSER_PATH=/path/to/chromium python3 -B gate_check.py` (Playwright for Python, sync API, headless Chromium). It reads only the gate files here, writes only under a fresh temp dir, uses synthetic fixtures and synthetic pins, and compares browser and CLI report bytes over twelve scenarios. It reads `PATH` once to find `node`, and `BROWSER_PATH`; the CLI child gets only `CIGATE_PIN`.

## Limitations and critique

- Not executed by the author. The core was not visible: the gate depends on the injected `loadCsv`, `quality`, `diff` and `hashStr` behaving as specified (count names such as `removed`, `changed`, `dup-key-exact`; a missing count is read as 0). The scenario tests assert exact counts and would expose a naming mismatch, but I could not run them.
- The pin is a checksum over public values, not authentication. Anyone who can set `CIGATE_PIN` or run `approve` can mint a valid pin; protection comes from where the variable lives.
- Only count thresholds on a single-column key; no per-column or percentage rules. The meaning of `changed` and `ambiguous` is whatever the core's diff defines.
- Dirty baselines cannot be approved at all, which is strict but may be inconvenient.
- Symlinks are followed (the target must be a regular file); a file can change between the size check and the read. Windows was not considered (tests use POSIX FIFOs and an empty child environment).
- Exit 10 requires a one-line wrapper in CI systems that fail on any non-zero exit.
- The pin text is visible in the panel input and unprotected on the page; the panel proves the same policy, not who ran it.

MIT License. Copyright (c) 2026 Project contributors. Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated files, to deal in the software without restriction, including the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies, subject to inclusion of this notice. The software is provided "as is", without warranty of any kind.
