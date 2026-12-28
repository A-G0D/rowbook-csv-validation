#!/bin/sh
# Rowbook CI wrapper: runs the gate check only. No approvals, no network.
# Exit policy: gate 0 and 10 -> 0; gate 20 -> 20; anything else -> refused.
set -u
set -C
unset CDPATH
cd "$(dirname "$0")" || exit 64

out=cigate-report.json

if [ -z "${CIGATE_PIN:-}" ]; then
  echo "ci.sh: CIGATE_PIN is missing or empty; refusing to run." >&2
  exit 64
fi

if [ -e "$out" ] || [ -L "$out" ]; then
  echo "ci.sh: $out already exists (file or symlink); refusing to overwrite. Review and remove it yourself." >&2
  exit 64
fi

export CIGATE_PIN
node gate.cjs check --contract contract.json --baseline baseline.csv --candidate candidate.csv > "$out"
rc=$?

case "$rc" in
  0|10)
    if [ ! -f "$out" ] || [ -L "$out" ] || [ ! -s "$out" ]; then
      echo "ci.sh: report $out is missing or empty; refusing." >&2
      exit 65
    fi
    if [ "$rc" -eq 10 ]; then
      echo "ci.sh: gate exit 10 (warning, stored in $out); exiting 0 by explicit policy." >&2
    fi
    exit 0
    ;;
  20)
    echo "ci.sh: gate reported violations (exit 20); see $out." >&2
    exit 20
    ;;
  *)
    echo "ci.sh: gate exited $rc; refusing." >&2
    exit "$rc"
    ;;
esac
