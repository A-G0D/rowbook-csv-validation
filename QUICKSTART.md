# Rowbook Quickstart

Rowbook is an offline single page app. Open `index.html` in Chromium. No setup, no server, no network.

Further docs: `GATING.md`, `CLI.md`, `LARGE.md`.

## Gate files

In the project root: `contract.json`, `baseline.csv`, `candidate.csv`. The CSVs hold 4 invented stock records; the candidate has one addition and one quantity change. Requires Node 22+.

## Local review and test (two commands)

1. Review and approve the baseline. This is interactive and local only, **never in CI**. The PIN prints to stdout.

```sh
node gate.cjs approve --contract contract.json --baseline baseline.csv --human-approved
```

2. Run the wrapper from the root with that PIN:

```sh
CIGATE_PIN='<pin from step 1>' sh ci.sh
```

The wrapper runs `node gate.cjs check --contract contract.json --baseline baseline.csv --candidate candidate.csv` and writes the JSON to `cigate-report.json`.

## Keeping the PIN out of git

Never commit the PIN or put it in a tracked file. In CI, store it as a protected secret named `CIGATE_PIN`. Locally, avoid shell history if you can.

## ci.sh behavior

- Fails if `CIGATE_PIN` is missing or empty.
- Writes only the fixed `cigate-report.json`, using POSIX no-clobber (`set -C`). It refuses if the path exists, including as a symlink, and gives a clear error. There is no environment report path and no overwrite.
- Never runs approvals and never uses the network.
- Exit codes: gate `0` -> 0. Gate `10` (a warning stored in the report) -> 0, by explicit policy on 0 and 10 only. Gate `20` (violations) -> 20. Any other nonzero code is refused and passed through.
- Missing or empty output is never accepted.

## Trust boundary and stale reports

- The PIN only shows that a human approved the baseline. Anyone who can change `gate.cjs`, `ci.sh`, `contract.json` or the CI secret controls the result.
- The report is **not signed**. Do not trust a `cigate-report.json` you did not just produce in the same run.
- Because `ci.sh` will not overwrite, a leftover report makes the next run fail. Read it, then delete it deliberately. Never treat an old report as current evidence.
- Exit 10 passes the wrapper, so read the warning in the report.

## Optional maintainer tests

Python 3 with Playwright and a Chromium binary:

```sh
python3 -m pip install playwright
export BROWSER_PATH=/path/to/chromium
```

Scripts: `audit.py`, `verify.py`, `large_check.py`, `cli_check.py`, `gate_check.py`. Run them with `python3 <script>`. This document makes no claim that they have been run or pass.

## License

MIT. See `LICENSE`.
