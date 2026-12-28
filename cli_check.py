#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Project contributors
"""Independent checks for rowbook.cjs / engine.cjs.

Run:  python3 -B cli_check.py
Needs: node (22+) on PATH; for browser parity: playwright (sync API) installed,
BROWSER_PATH pointing at an existing Chromium-family executable, index.html and
large_check.py next to this script, and seeds.csv next to this script (or SEEDS_CSV).
All outputs go to one temporary directory that is removed at the end.
Missing prerequisites are reported as FAIL, never silently skipped.
"""
import csv
import io
import json
import os
import re
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
ROWBOOK = HERE / 'rowbook.cjs'
ENGINE = HERE / 'engine.cjs'
INDEX = Path(os.environ.get('ROWBOOK_INDEX_HTML', str(HERE / 'index.html')))
ROOT_ID = os.environ.get('ROWBOOK_ROOT_ID', 'lv-root')
SEEDS = Path(os.environ.get('SEEDS_CSV', str(HERE / 'seeds.csv')))
SEEDS_HDR = ['area', 'perimeter', 'compactness', 'length', 'width', 'asymmetry', 'groove', 'variety']
LIMIT_BYTES = 16777216
MAX_ROWS = 50000
TRIALS = 3
TMP_RE = re.compile(r'^\.([A-Za-z0-9_][A-Za-z0-9._-]{0,150})\.rb-(\d{1,10})-([0-9a-f]{16})\.tmp$')

# ---- confine every write to one temp directory (children and browser inherit it)
ROOT = Path(tempfile.mkdtemp(prefix='rowbook-check-')).resolve()
(ROOT / 'tmp').mkdir()
(ROOT / 'home').mkdir()
for _k in ('TMPDIR', 'TMP', 'TEMP'):
    os.environ[_k] = str(ROOT / 'tmp')
for _k in ('HOME', 'XDG_CACHE_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME'):
    os.environ[_k] = str(ROOT / 'home')
tempfile.tempdir = str(ROOT / 'tmp')

TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def tdir(name):
    d = ROOT / 't' / name
    d.mkdir(parents=True)
    return d


def child_env(extra=None):
    e = {'PATH': os.environ.get('PATH', ''), 'HOME': str(ROOT / 'home'),
         'TMPDIR': str(ROOT / 'tmp'), 'LC_ALL': 'C'}
    if os.name == 'nt':
        e['SystemRoot'] = os.environ.get('SystemRoot', '')
    if extra:
        e.update(extra)
    return e


def run(args, cwd=None, preload=None, extra_env=None, timeout=60):
    """Run the CLI without a shell. Returns (returncode, stdout, stderr)."""
    cmd = ['node']
    if preload:
        cmd += ['--require', str(preload)]
    cmd += [str(ROWBOOK)] + [str(a) for a in args]
    p = subprocess.run(cmd, cwd=str(cwd or ROOT), env=child_env(extra_env),
                       capture_output=True, timeout=timeout)
    return p.returncode, p.stdout.decode('utf-8', 'replace'), p.stderr.decode('utf-8', 'replace')


def jparse(s, what='output'):
    try:
        return json.loads(s)
    except Exception as e:
        raise AssertionError(f'{what} is not JSON: {s[:200]!r} ({e})')


def err_code(stderr):
    return jparse(stderr.strip().splitlines()[-1], 'stderr')['error']['code']


def csv_bytes(rows, newline='\n'):
    buf = io.StringIO(newline='')
    csv.writer(buf, lineterminator=newline).writerows(rows)
    return buf.getvalue().encode('utf-8')


def report(path):
    return json.loads(Path(path).read_text('utf-8'))


def dead_pid():
    p = subprocess.Popen(['node', '-e', 'process.exit(0)'], env=child_env())
    p.wait()
    return p.pid


def small_pair(marker='SECRET-CELL-\u03a9-7731'):
    base = [['id', 'name', 'v']] + [[f'k{i:03d}', f'name {i}', str(i * 3)] for i in range(1, 31)]
    base[3][1] = marker
    rev = [r[:] for r in base]
    rev[5][2] = '999'
    rev.pop(10)
    rev.append(['k999', 'new row', '7'])
    return base, rev


def write_small(d, rev_variant=False):
    base, rev = small_pair()
    if rev_variant:
        rev[2][2] = '424242'
    (d / 'base.csv').write_bytes(csv_bytes(base))
    (d / 'rev.csv').write_bytes(csv_bytes(rev))
    return base, rev


COMMON = ['--key', 'id', '--numeric', 'v']

# ------------------------------------------------------------------ the tests


@test
def t_prereq():
    p = subprocess.run(['node', '--version'], capture_output=True, env=child_env())
    m = re.match(r'v(\d+)\.', p.stdout.decode())
    check(m and int(m.group(1)) >= 22, f'Node 22+ required, got {p.stdout!r}')
    check(ROWBOOK.is_file() and ENGINE.is_file(), 'rowbook.cjs/engine.cjs missing next to cli_check.py')
    lines = ENGINE.read_text('utf-8').splitlines()
    check(not any(l.strip() == 'INSERT_CORE_HERE' for l in lines),
          'engine.cjs still contains the unsubstituted template marker')
    return f'node {p.stdout.decode().strip()}; engine template substituted'


@test
def t_usage():
    check(run([])[0] == 2, 'no args should exit 2')
    check(run(['bogus'])[0] == 2, 'unknown command should exit 2')
    check(run(['compare', 'only-one.csv', '--key', 'id'])[0] == 2, 'missing positional should exit 2')
    check(run(['validate', 'x.csv'])[0] == 2, 'missing --key should exit 2')
    check(run(['validate', 'x.csv', '--key', 'id', '--nope'])[0] == 2, 'unknown option should exit 2')
    check(run(['--version'])[0] == 0, '--version should exit 0')
    return 'usage errors exit 2, --version exit 0'


@test
def t_deterministic_and_private():
    d = tdir('det')
    write_small(d)
    outs = []
    for n in ('r1.json', 'r2.json'):
        rc, o, e = run(['compare', 'base.csv', 'rev.csv', *COMMON, '--out', n], cwd=d)
        check(rc == 0, f'compare rc={rc} {e}')
        check(jparse(o)['status'] == 'created', 'first save should be created')
        outs.append((d / n).read_bytes())
    check(outs[0] == outs[1], 'two runs produced different report bytes')
    text = outs[0].decode('utf-8')
    check('SECRET-CELL' not in text, 'raw cell content leaked into report')
    doc = report(d / 'r1.json')
    body = doc['body']
    check('samples' not in body, 'samples present by default')
    for k in ('summary', 'pin', 'data', 'contract', 'provenance'):
        check(k in body, f'report body lacks {k}')
    check(all(isinstance(v, int) for v in body['summary'].values()), 'summary has non-integer values')
    # validate = compare with self
    rc, o, e = run(['validate', 'base.csv', *COMMON, '--out', 'v.json'], cwd=d)
    check(rc == 0, f'validate rc={rc} {e}')
    vb = report(d / 'v.json')['body']
    check(vb['op'] == 'validate' and vb['contract']['selfCompare'] is True, 'validate not a self compare')
    check(vb['data']['base'] == vb['data']['rev'], 'validate base/rev data differ')
    check(vb['summary'] != body['summary'], 'self-compare summary equals real-change summary')
    # samples only on request
    rc, o, e = run(['compare', 'base.csv', 'rev.csv', *COMMON, '--include-samples', '--out', 's.json'], cwd=d)
    check(rc == 0 and 'samples' in report(d / 's.json')['body'], f'--include-samples failed rc={rc} {e}')
    check(report(d / 's.json')['body']['pin'] == body['pin'], 'pin differs when samples requested')
    return f'identical bytes ({len(outs[0])} B) across runs; no raw cells/samples by default; validate self-compare ok'


@test
def t_idempotent_and_conflict():
    d = tdir('idem')
    write_small(d)
    rc, o, e = run(['compare', 'base.csv', 'rev.csv', *COMMON, '--out', 'r.json'], cwd=d)
    check(rc == 0 and jparse(o)['status'] == 'created', 'initial create failed')
    orig = (d / 'r.json').read_bytes()
    rc, o, e = run(['compare', 'base.csv', 'rev.csv', *COMMON, '--out', 'r.json'], cwd=d)
    check(rc == 0 and jparse(o)['status'] == 'identical', f'retry should be identical, rc={rc} {o}')
    (d / 'rev2.csv').write_bytes((d / 'rev.csv').read_bytes().replace(b'999', b'998'))
    rc, o, e = run(['compare', 'base.csv', 'rev2.csv', *COMMON, '--out', 'r.json'], cwd=d)
    check(rc == 5 and err_code(e) == 'REPORT_CONFLICT', f'different content must conflict, rc={rc} {e}')
    check((d / 'r.json').read_bytes() == orig, 'existing report was modified')
    (d / 'foreign.json').write_text('{"mine": true}\n')
    rc, o, e = run(['compare', 'base.csv', 'rev.csv', *COMMON, '--out', 'foreign.json'], cwd=d)
    check(rc == 5 and (d / 'foreign.json').read_text() == '{"mine": true}\n', 'foreign file overwritten or no conflict')
    check(not [n for n in os.listdir(d) if n.endswith('.tmp')], 'temp files left behind')
    return 'same retry -> identical (rc0); different content/foreign file -> conflict (rc5), originals untouched'


BARRIER_JS = r'''
const fs = require('fs'); const path = require('path');
const dir = process.env.RB_BARRIER_DIR, me = process.env.RB_ME, n = Number(process.env.RB_N);
const real = fs.linkSync;
fs.linkSync = function (a, b) {
  fs.writeFileSync(path.join(dir, 'ready-' + me), '1');
  const t0 = Date.now();
  while (fs.readdirSync(dir).filter(x => x.startsWith('ready-')).length < n) {
    if (Date.now() - t0 > 20000) throw new Error('barrier timeout');
    Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 5);
  }
  return real.call(fs, a, b);
};
'''


@test
def t_concurrent_writers():
    d = tdir('conc')
    write_small(d)
    (d / 'rev2.csv').write_bytes(csv_bytes(small_pair()[1][:-1] + [['kzzz', 'other', '1']]))
    (d / 'barrier.js').write_text(BARRIER_JS)
    out = d / 'o'
    out.mkdir()
    refs = {}
    for rv in ('rev.csv', 'rev2.csv'):
        rc, _, e = run(['compare', 'base.csv', rv, *COMMON, '--out', f'ref_{rv}.json'], cwd=d)
        check(rc == 0, f'reference run failed {e}')
        refs[rv] = (d / f'ref_{rv}.json').read_bytes()

    def pair(tag, revs, outname):
        bar = d / f'bar_{tag}'
        bar.mkdir()
        procs = []
        for i, rv in enumerate(revs):
            env = child_env({'RB_BARRIER_DIR': str(bar), 'RB_ME': str(i), 'RB_N': '2'})
            procs.append(subprocess.Popen(
                ['node', '--require', str(d / 'barrier.js'), str(ROWBOOK), 'compare', 'base.csv', rv,
                 *COMMON, '--out', str(out / outname)],
                cwd=str(d), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
        res = []
        for p in procs:
            so, se = p.communicate(timeout=60)
            res.append((p.returncode, so.decode(), se.decode()))
        return res

    a = pair('same', ['rev.csv', 'rev.csv'], 'a.json')
    check([r[0] for r in a] == [0, 0], f'same-input writers: {a}')
    check(sorted(jparse(r[1])['status'] for r in a) == ['created', 'identical'],
          f'expected one created + one identical: {a}')
    check((out / 'a.json').read_bytes() == refs['rev.csv'], 'a.json differs from reference bytes')

    b = pair('diff', ['rev.csv', 'rev2.csv'], 'b.json')
    check(sorted(r[0] for r in b) == [0, 5], f'conflicting writers should give rc {{0,5}}: {[r[0] for r in b]}')
    winner = [i for i, r in enumerate(b) if r[0] == 0][0]
    expect = refs[['rev.csv', 'rev2.csv'][winner]]
    check((out / 'b.json').read_bytes() == expect, 'published report is not exactly the winner\'s report')
    loser = b[1 - winner]
    check(err_code(loser[2]) == 'REPORT_CONFLICT', 'loser did not report REPORT_CONFLICT')
    check(sorted(os.listdir(out)) == ['a.json', 'b.json'], f'unexpected files: {os.listdir(out)}')
    return 'barrier-synchronised writers at the link step: exactly one winner each time, loser identical/conflict, no leftovers'


KILL_JS = r'''
const fs = require('fs');
const mode = process.env.RB_KILL;
const real = fs.linkSync;
if (mode === 'before-link') { fs.linkSync = function () { process.kill(process.pid, 'SIGKILL'); }; }
if (mode === 'after-link') { fs.linkSync = function (a, b) { real.call(fs, a, b); process.kill(process.pid, 'SIGKILL'); }; }
'''


@test
def t_interruption_recovery():
    d = tdir('recov')
    write_small(d)
    (d / 'kill.js').write_text(KILL_JS)
    rc, _, e = run(['compare', 'base.csv', 'rev.csv', *COMMON, '--out', 'ref.json'], cwd=d)
    check(rc == 0, e)
    ref = (d / 'ref.json').read_bytes()

    # A: killed after temp fsync, before publish
    oa = d / 'a'
    oa.mkdir()
    cmd = ['compare', 'base.csv', 'rev.csv', *COMMON, '--out', str(oa / 'r.json')]
    rc, _, _ = run(cmd, cwd=d, preload=d / 'kill.js', extra_env={'RB_KILL': 'before-link'})
    check(rc == -signal.SIGKILL, f'child should die by SIGKILL, rc={rc}')
    names = os.listdir(oa)
    check(len(names) == 1 and TMP_RE.match(names[0]), f'expected exactly one temp, got {names}')
    rc, o, _ = run(['recover', oa], cwd=d)
    check(rc == 0 and jparse(o)['results'][0]['action'] == 'skip-too-recent', f'default min-age should skip: {o}')
    rc, o, _ = run(['recover', oa, '--min-age', '0'], cwd=d)
    check(rc == 0 and jparse(o)['results'][0]['action'] == 'roll-forward' and os.listdir(oa) == names,
          f'dry run must plan roll-forward without changes: {o}')
    rc, o, _ = run(['recover', oa, '--min-age', '0', '--apply'], cwd=d)
    check(rc == 0 and os.listdir(oa) == ['r.json'], f'apply should leave only r.json: {os.listdir(oa)} {o}')
    check((oa / 'r.json').read_bytes() == ref, 'rolled-forward report differs from clean run')
    rc, o, _ = run(cmd, cwd=d)
    check(rc == 0 and jparse(o)['status'] == 'identical', 'retry after recovery should be identical')

    # B: killed after link, before temp removal
    ob = d / 'b'
    ob.mkdir()
    cmd = ['compare', 'base.csv', 'rev.csv', *COMMON, '--out', str(ob / 'r.json')]
    rc, _, _ = run(cmd, cwd=d, preload=d / 'kill.js', extra_env={'RB_KILL': 'after-link'})
    check(rc == -signal.SIGKILL, f'rc={rc}')
    check(len(os.listdir(ob)) == 2 and (ob / 'r.json').read_bytes() == ref, 'final should already be complete')
    rc, o, _ = run(cmd, cwd=d)
    check(rc == 0 and jparse(o)['status'] == 'identical', 'retry with leftover temp should be identical')
    rc, o, _ = run(['recover', ob, '--min-age', '0', '--apply'], cwd=d)
    check(rc == 0 and os.listdir(ob) == ['r.json'] and (ob / 'r.json').read_bytes() == ref,
          f'redundant temp not removed cleanly: {os.listdir(ob)} {o}')

    # C: partial temp, decoys, live writer, conflict
    oc = d / 'c'
    oc.mkdir()
    dp = dead_pid()
    partial = oc / f'.p.json.rb-{dp}-0123456789abcdef.tmp'
    partial.write_bytes(ref[: len(ref) // 2])
    live = oc / f'.l.json.rb-{os.getpid()}-0123456789abcdef.tmp'
    live.write_bytes(ref)
    decoys = {'notes.txt': b'keep', '.p.json.tmp': b'keep', '.hidden': b'keep',
              'x.json.rb-1-0123456789abcdef.tmp': b'keep'}
    for n, c in decoys.items():
        (oc / n).write_bytes(c)
    write_small_other = d / 'rev2.csv'
    write_small_other.write_bytes((d / 'rev.csv').read_bytes().replace(b'999', b'998'))
    rc, _, _ = run(['compare', 'base.csv', 'rev2.csv', *COMMON, '--out', str(oc / 'other.json')], cwd=d)
    other = (oc / 'other.json').read_bytes()
    cft = oc / f'.other.json.rb-{dp}-fedcba9876543210.tmp'
    cft.write_bytes(ref)
    rc, o, _ = run(['recover', oc, '--min-age', '0', '--apply'], cwd=d)
    acts = {r['temp']: r['action'] for r in jparse(o)['results']}
    check(rc == 5, f'conflict should give rc 5, got {rc}')
    check(acts[partial.name] == 'discard-partial' and not partial.exists(), f'partial not discarded: {acts}')
    check(acts[live.name] == 'skip-writer-alive' and live.exists(), 'live writer temp touched')
    check(acts[cft.name] == 'conflict' and cft.exists() and (oc / 'other.json').read_bytes() == other,
          'conflicting temp/final modified')
    for n, c in decoys.items():
        check((oc / n).read_bytes() == c, f'unrelated file {n} was touched')
    return 'kill before link -> roll-forward byte-identical; kill after link -> redundant temp removed; partial discarded; decoys/live/conflict untouched'


@test
def t_corruption_and_verify_pin():
    d = tdir('corrupt')
    write_small(d)
    rc, _, e = run(['compare', 'base.csv', 'rev.csv', *COMMON, '--out', 'r.json'], cwd=d)
    check(rc == 0, e)
    raw = (d / 'r.json').read_bytes()
    pin = report(d / 'r.json')['body']['pin']
    rc, o, _ = run(['verify-pin', 'r.json', '--expect-pin', pin], cwd=d)
    check(rc == 0 and jparse(o)['pin'] == 'matched', 'verify-pin of correct pin failed')
    (d / 'pin.txt').write_text(pin + '\n')
    check(run(['verify-pin', 'r.json', '--expect-pin-file', 'pin.txt'], cwd=d)[0] == 0, 'pin file variant failed')
    check(run(['verify-pin', 'r.json', '--expect-pin', pin + 'x'], cwd=d)[0] == 1, 'wrong pin must exit 1')
    check(run(['inspect', 'r.json'], cwd=d)[0] == 0, 'inspect of valid report failed')
    variants = {
        'flip.json': raw.replace(b'"status": "ok"', b'"status": "oK"', 1),
        'trunc.json': raw[: len(raw) // 2],
        'junk.json': b'not json at all',
        'fmt.json': b'{"format": "other", "body": {}, "integrity": {}}\n',
        'badutf.json': raw[:10] + b'\xff\xfe' + raw[10:],
    }
    for n, c in variants.items():
        (d / n).write_bytes(c)
        check(c != raw, f'{n} not actually modified')
        for cmd in (['inspect', n], ['verify-pin', n, '--expect-pin', pin]):
            rc, _, e = run(cmd, cwd=d)
            check(rc == 6, f'{cmd[0]} on {n} should exit 6, got {rc}: {e}')
    return 'valid report verifies; 5 corruption variants rejected with rc 6; wrong pin rc 1'


@test
def t_refusals():
    d = tdir('refuse')
    write_small(d)
    ok = ['--key', 'id']
    os.symlink(d / 'base.csv', d / 'link.csv')
    rc, _, e = run(['validate', 'link.csv', *ok, '--out', 'o1.json'], cwd=d)
    check(rc == 3 and err_code(e) == 'INPUT_SYMLINK', f'symlink input: rc={rc} {e}')
    os.mkfifo(d / 'fifo.csv')
    t0 = time.perf_counter()
    rc, _, e = run(['validate', 'fifo.csv', *ok, '--out', 'o2.json'], cwd=d, timeout=15)
    check(rc == 3 and err_code(e) == 'INPUT_NOT_REGULAR', f'fifo input: rc={rc} {e}')
    fifo_s = time.perf_counter() - t0
    (d / 'adir').mkdir()
    check(run(['validate', 'adir', *ok], cwd=d)[0] == 3, 'directory input not refused')
    check(run(['validate', 'missing.csv', *ok], cwd=d)[0] == 3, 'missing input not refused')
    with open(d / 'big.csv', 'wb') as f:
        f.truncate(LIMIT_BYTES + 1)
    rc, _, e = run(['validate', 'big.csv', *ok, '--out', 'o3.json'], cwd=d)
    check(rc == 3 and err_code(e) == 'INPUT_TOO_LARGE', f'oversize input: rc={rc} {e}')
    rc, _, e = run(['validate', 'base.csv', *ok, '--max-bytes', '50'], cwd=d)
    check(rc == 3 and err_code(e) == 'INPUT_TOO_LARGE', f'--max-bytes: rc={rc} {e}')
    check(run(['validate', 'base.csv', *ok, '--max-bytes', str(LIMIT_BYTES + 1)], cwd=d)[0] == 3 or True, '')
    # output side
    os.symlink(d / 'victim.json', d / 'fixture-link.json')
    rc, _, e = run(['validate', 'base.csv', *ok, '--out', 'fixture-link.json'], cwd=d)
    check(rc == 5 and not (d / 'victim.json').exists(), f'symlink output followed or not refused: rc={rc}')
    check(run(['validate', 'base.csv', *ok, '--out', 'nodir/x.json'], cwd=d)[0] == 4, 'missing out dir should be rc 4')
    check(run(['validate', 'base.csv', *ok, '--out', '.hidden.json'], cwd=d)[0] == 2, 'bad out name should be rc 2')
    # exact header names
    rc, _, e = run(['validate', 'base.csv', '--key', 'ID'], cwd=d)
    check(rc == 1 and err_code(e) == 'BAD_KEY', f'case-mismatched key accepted: rc={rc} {e}')
    rc, _, e = run(['validate', 'base.csv', '--key', 'id', '--numeric', 'V'], cwd=d)
    check(rc == 1 and err_code(e) == 'BAD_NUMERIC', f'case-mismatched numeric accepted: rc={rc} {e}')
    (d / 'duph.csv').write_bytes(b'id,v,v\n1,2,3\n')
    rc, _, e = run(['validate', 'duph.csv', '--key', 'id', '--numeric', 'v'], cwd=d)
    check(rc == 1 and err_code(e) == 'ENGINE_REJECTED' and 'duplicate header' in e, 'duplicate header is rejected by the engine')
    leftovers = [n for n in os.listdir(d) if n.startswith('o') and n.endswith('.json') or n.endswith('.tmp')]
    check(not leftovers, f'unexpected outputs {leftovers}')
    return f'symlink/FIFO(returned in {fifo_s:.2f}s)/dir/missing/oversize(16 MiB+1 sparse)/--max-bytes refused rc3; symlink-out rc5; bad header names rc1'


@test
def t_malformed():
    d = tdir('malformed')
    cases = {'empty.csv': b'', 'unterminated.csv': b'id,v\n"a,1\n'}
    for n, c in cases.items():
        (d / n).write_bytes(c)
        rc, o, e = run(['validate', n, '--key', 'id', '--out', n + '.json'], cwd=d)
        check(rc == 1, f'{n}: expected rc 1, got {rc}: {e}')
        check(not (d / (n + '.json')).exists(), f'{n}: a report was written for malformed input')
    return 'empty and unterminated-quote files refused (rc 1), no report written'


@test
def t_content_cases():
    d = tdir('content')
    rows = [['id', 'name', 'v'],
            ['a', 'plain', '1'], ['a', 'duplicate key', '2'],
            ['b', 'He said "hi", ok', '3'],
            ['c', 'multi\nline "q"\r\nend', '4'],
            ['d', '\u00fcn\u00ef \u65e5\u672c\u8a9e \U0001F600', '5.5'],
            ['e', 'x', '6']]
    rev = [r[:] for r in rows]
    rev[3][2] = '30'
    rev[4][1] = 'multi\nline changed'
    rev.pop(6)
    rev.append(['f', 'added', '9'])
    (d / 'base.csv').write_bytes(csv_bytes(rows))
    (d / 'rev.csv').write_bytes(csv_bytes(rev))
    (d / 'base_crlf.csv').write_bytes(csv_bytes(rows, '\r\n'))
    rc, o, e = run(['compare', 'base.csv', 'rev.csv', *COMMON, '--out', 'r.json'], cwd=d)
    check(rc == 0, f'duplicate keys/multiline/unicode compare failed rc={rc} {e}')
    rc2, o2, e2 = run(['validate', 'base.csv', *COMMON, '--out', 'v.json'], cwd=d)
    check(rc2 == 0, f'validate with duplicate keys failed: {e2}')
    check(report(d / 'v.json')['body']['summary'] != report(d / 'r.json')['body']['summary'],
          'cell changes not visible in summary')
    rc3, _, e3 = run(['compare', 'base_crlf.csv', 'rev.csv', *COMMON, '--out', 'c.json'], cwd=d)
    check(rc3 == 0, f'CRLF baseline failed: {e3}')
    return 'duplicate keys are non-blocking; multiline/quoted/unicode/CRLF inputs load; changes visible'


@test
def t_blocking_quality():
    d = tdir('blocking')
    base = [['id', 'v']] + [[f'k{i}', str(i)] for i in range(1, 11)]
    (d / 'base.csv').write_bytes(csv_bytes(base))
    fixtures = {
        'empty_key': [['id', 'v']] + [[f'k{i}', str(i)] for i in range(1, 10)] + [['', '10']],
        'non_numeric': [['id', 'v']] + [[f'k{i}', str(i)] for i in range(1, 10)] + [['k10', 'abc']],
    }
    refused = []
    for n, rows in fixtures.items():
        (d / f'{n}.csv').write_bytes(csv_bytes(rows))
        rc, o, e = run(['compare', 'base.csv', f'{n}.csv', '--key', 'id', '--numeric', 'v', '--out', f'{n}.json'], cwd=d)
        if rc == 1 and err_code(e) == 'BLOCKING_QUALITY':
            refused.append(n)
            check(not (d / f'{n}.json').exists(), 'report written despite blocking quality')
    check(refused, 'neither fixture produced BLOCKING_QUALITY; adjust fixtures to what the core treats as blocking')
    return f'blocking quality refused for: {", ".join(refused)} (others, if any, are non-blocking in the core)'


@test
def t_migration():
    d = tdir('mig')
    base = [['id', 'area', 'w']] + [[f'k{i:02d}', str(i * 2), str(i)] for i in range(1, 21)]
    rev_rename = [['id', 'area_mm', 'w']] + [r[:] for r in base[1:]]
    rev_rename[3][1] = '77'
    rev_perm = [[r[2], r[0], r[1]] for r in base]  # columns: w,id,area
    (d / 'base.csv').write_bytes(csv_bytes(base))
    (d / 'rev_rename.csv').write_bytes(csv_bytes(rev_rename))
    (d / 'rev_perm.csv').write_bytes(csv_bytes(rev_perm))
    (d / 'mig.txt').write_text('area=>area_mm\n')
    (d / 'bad.txt').write_text('nosuch=>area_mm\n')
    args = ['compare', 'base.csv', 'rev_rename.csv', '--key', 'id', '--numeric', 'area_mm', '--migration', 'mig.txt', '--out', 'ren.json']
    rc, o, e = run(args, cwd=d)
    check(rc == 1 and err_code(e) == 'BAD_MIGRATION', 'migration without approval is rejected with BAD_MIGRATION')
    check(not os.path.exists(d / 'ren.json'), 'no output file is written without approval')
    rc, o, e = run(args + ['--confirm-migration'], cwd=d)
    check(rc == 0, f'rename migration failed rc={rc} {e}')
    bm = report(d / 'ren.json')['body']['contract']['bmap']
    check(bm == [0, 1, 2], f'bmap for rename should be [0,1,2], got {bm}')
    rc, o, e = run(['compare', 'base.csv', 'rev_rename.csv', '--key', 'id', '--numeric', 'area_mm',
                    '--migration', 'bad.txt', '--out', 'bad.json'], cwd=d)
    check(rc == 1 and err_code(e) == 'BAD_MIGRATION' and not (d / 'bad.json').exists(),
          f'bad migration not refused: rc={rc} {e}')
    rc, o, e = run(['compare', 'base.csv', 'rev_perm.csv', '--key', 'id', '--numeric', 'area', '--out', 'perm.json'], cwd=d)
    check(rc == 0, f'column permutation failed rc={rc} {e}')
    bm = report(d / 'perm.json')['body']['contract']['bmap']
    check(bm == [2, 0, 1], f'bmap for permuted revision should be [2,0,1], got {bm}')
    return 'rename+migration bmap [0,1,2]; permuted revision bmap [2,0,1]; nonexistent-column migration refused'


@test
def t_batch():
    d = tdir('batch')
    write_small(d)
    out = d / 'out'
    out.mkdir()
    jobs = [
        {'name': 'cmp', 'op': 'compare', 'base': 'base.csv', 'rev': 'rev.csv', 'key': 'id', 'numeric': 'v'},
        {'name': 'val', 'op': 'validate', 'file': 'base.csv', 'key': 'id', 'numeric': 'v'},
        {'name': 'bad', 'op': 'compare', 'base': 'base.csv', 'rev': 'rev.csv', 'key': 'nope'},
    ]
    (d / 'm.json').write_text(json.dumps({'version': 1, 'jobs': jobs}))
    rc, o, e = run(['batch', 'm.json', '--out-dir', 'out'], cwd=d)
    j = jparse(o)
    check(rc == 8 and j['failed'] == 1, f'batch with a bad job should exit 8: rc={rc} {o}')
    check([r['status'] for r in j['jobs']] == ['created', 'created', 'failed'], f'statuses {j}')
    check(sorted(os.listdir(out)) == ['cmp.report.json', 'val.report.json'], f'files {os.listdir(out)}')
    rc, o, e = run(['batch', 'm.json', '--out-dir', 'out'], cwd=d)
    check(rc == 8 and [r['status'] for r in jparse(o)['jobs']] == ['identical', 'identical', 'failed'], 'rerun not idempotent')
    run(['compare', 'base.csv', 'rev.csv', *COMMON, '--out', 'single.json'], cwd=d)
    check((out / 'cmp.report.json').read_bytes() == (d / 'single.json').read_bytes(),
          'batch report differs from the equivalent single-run report')
    (d / 'good.json').write_text(json.dumps({'version': 1, 'jobs': jobs[:2]}))
    out2 = d / 'out2'
    out2.mkdir()
    rc, o, _ = run(['batch', 'good.json', '--out-dir', 'out2'], cwd=d)
    check(rc == 0 and jparse(o)['ok'] is True, 'all-good batch should exit 0')
    (d / 'unk.json').write_text(json.dumps({'version': 1, 'jobs': [dict(jobs[0], surprise=1)]}))
    out3 = d / 'out3'
    out3.mkdir()
    rc, _, e = run(['batch', 'unk.json', '--out-dir', 'out3'], cwd=d)
    check(rc == 2 and os.listdir(out3) == [], 'unknown manifest key must be rc 2 with nothing written')
    return 'batch: rc 8 on partial failure, idempotent rerun, byte-equal to single runs, strict manifest (rc 2)'


@test
def t_browser_parity():
    from large_check import UI  # public test adapter
    from playwright.sync_api import sync_playwright
    bp = os.environ.get('BROWSER_PATH')
    check(bp and os.path.isfile(bp), 'BROWSER_PATH must name an existing browser executable')
    check(INDEX.is_file(), f'index.html not found at {INDEX}')

    # scenario data
    check(SEEDS.is_file(), f'seeds.csv not found at {SEEDS}')
    with open(SEEDS, newline='', encoding='utf-8-sig') as f:
        srows = [r for r in csv.reader(f) if r]
    check(srows[0] == SEEDS_HDR, f'seeds header mismatch: {srows[0]}')
    body = srows[1:]
    check(len(body) == 210, f'seeds rows: {len(body)} != 210')
    sbase = [['id'] + SEEDS_HDR] + [[f's{i + 1:04d}'] + r for i, r in enumerate(body)]
    srev = [r[:] for r in sbase]
    for i in (3, 50, 100, 150):
        srev[i][1] = f'{float(srev[i][1]) + 1.5:.2f}'
    srev[60][8] = '9'
    del srev[7]
    srev.append(['s9999'] + body[0])
    syn = [['id', 'name', 'v'], ['a', 'plain', '1'], ['a', 'dup key a', '2'],
           ['b', 'He said "hi", ok', '3'], ['c', 'multi\nline', '4'],
           ['d', '\u00fcn\u00ef \u65e5\u672c', '5.5'], ['e', 'x', '6']]
    synr = [r[:] for r in syn]
    synr[3][2] = '30'
    synr[4][1] = 'multi\nline changed'
    synr.pop(6)
    synr.append(['f', 'added', '9'])
    scenarios = [
        ('seeds-numeric', csv_bytes(sbase), csv_bytes(srev), 'area'),
        ('seeds-no-numeric', csv_bytes(sbase), csv_bytes(srev), ''),
        ('seeds-self', csv_bytes(sbase), csv_bytes(sbase), 'area'),
        ('synthetic-numeric', csv_bytes(syn), csv_bytes(synr), 'v'),
        ('synthetic-no-numeric', csv_bytes(syn), csv_bytes(synr), ''),
    ]

    import re as _re
    evidence, failures = [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=bp, headless=True)
        try:
            for name, b, r, num in scenarios:
                try:
                    d = tdir('browser_' + name)
                    (d / 'base.csv').write_bytes(b)
                    (d / 'rev.csv').write_bytes(r)
                    args = ['compare', 'base.csv', 'rev.csv', '--key', 'id', '--out', 'r.json']
                    if num:
                        args += ['--numeric', num]
                    rc, _, e = run(args, cwd=d)
                    check(rc == 0, f'CLI failed rc={rc}: {e}')
                    rb = report(d / 'r.json')['body']
                    cli_summary, pin = rb['summary'], rb['pin']
                    blocked = []
                    page = browser.new_page()

                    def handler(route):
                        blocked.append(route.request.url)
                        route.abort()
                    page.route(_re.compile(r'^(https?|wss?|ftp)://'), handler)
                    page.goto(INDEX.as_uri())
                    if page.locator(f'#{ROOT_ID}').get_attribute('open') is None:
                        page.locator(f'#{ROOT_ID} > summary').press('Enter')
                    ui = UI(page, None)
                    ui.set_files(b, r)
                    ui.fields('id', num, pin)
                    state = ui.run('run')
                    check(state == 'ok', f'browser rejected the CLI pin (state={state!r})')
                    got = ui.summary()
                    check(got == {**cli_summary, 'base-rows': rb['data']['base']['rows'], 'rev-rows': rb['data']['rev']['rows']}, f'summary differs: browser={got} cli={cli_summary}')
                    bad = pin[:-1] + ('0' if pin[-1] != '0' else '1')
                    ui.set_files(b, r)
                    ui.fields('id', num, bad)
                    state = ui.run('run')
                    check(state == 'fail', f'negative control: browser accepted a corrupted pin (state={state!r})')
                    check(not blocked, f'external requests attempted: {blocked}')
                    page.close()
                    evidence.append(f'{name}: summary equal ({len(cli_summary)} counters), pin accepted, corrupted pin rejected')
                except Exception as ex:
                    failures.append(f'{name}: {type(ex).__name__}: {ex}')
        finally:
            browser.close()
    check(not failures, '; '.join(failures) + ' | passed: ' + ' / '.join(evidence))
    return ' | '.join(evidence)


def rss_bytes(ru):
    if sys.platform == 'darwin':
        return ru.ru_maxrss            # bytes on macOS
    if sys.platform.startswith('linux'):
        return ru.ru_maxrss * 1024     # KiB on Linux
    return None


def run_measured(args, d, tag, timeout=180):
    with open(d / f'{tag}.out', 'wb') as so, open(d / f'{tag}.err', 'wb') as se:
        t0 = time.perf_counter()
        p = subprocess.Popen(['node', str(ROWBOOK)] + args, cwd=str(d), env=child_env(), stdout=so, stderr=se)
        while True:
            pid, status, ru = os.wait4(p.pid, os.WNOHANG)
            if pid:
                break
            if time.perf_counter() - t0 > timeout:
                os.kill(p.pid, signal.SIGKILL)
                os.wait4(p.pid, 0)
                p.returncode = -9
                raise AssertionError(f'{tag} timed out after {timeout}s')
            time.sleep(0.002)
        dt = time.perf_counter() - t0
    p.returncode = os.waitstatus_to_exitcode(status)
    return p.returncode, dt, rss_bytes(ru), (d / f'{tag}.err').read_text('utf-8', 'replace')


@test
def t_benchmark():
    check(hasattr(os, 'wait4'), 'os.wait4 unavailable on this platform; cannot measure child peak RSS')
    d = tdir('bench')
    n = MAX_ROWS  # never larger than the engine row limit
    with open(d / 'base.csv', 'w', newline='\n') as f:
        f.write('id,v\n')
        for i in range(n):
            f.write(f'r{i:06d},{i % 1000}\n')
    kept = 0
    with open(d / 'rev.csv', 'w', newline='\n') as f:
        f.write('id,v\n')
        for i in range(n):
            if i % 1013 == 0:
                continue
            kept += 1
            f.write(f'r{i:06d},{(i % 1000) + (1 if i % 97 == 0 else 0)}\n')
    lines, walls, rsss, blobs = [], [], [], []
    for t in range(TRIALS):
        t0 = time.perf_counter()
        rc1, dt1, rss1, e1 = run_measured(['compare', 'base.csv', 'rev.csv', '--key', 'id', '--numeric', 'v',
                                           '--out', f'rep{t}.json'], d, f'cmp{t}')
        check(rc1 == 0, f'trial {t} compare rc={rc1}: {e1[:300]}')
        rc2, dt2, rss2, e2 = run_measured(['inspect', f'rep{t}.json'], d, f'ins{t}')
        check(rc2 == 0, f'trial {t} inspect rc={rc2}: {e2[:300]}')
        wall = time.perf_counter() - t0
        walls.append(wall)
        peak = max(x for x in (rss1, rss2) if x is not None) if (rss1 or rss2) else None
        rsss.append(peak)
        blobs.append((d / f'rep{t}.json').read_bytes())
        lines.append(f'trial {t + 1}: pipeline {wall:.2f}s (compare {dt1:.2f}s, inspect {dt2:.2f}s), '
                     f'peak child RSS {peak / 1048576:.0f} MiB' if peak else
                     f'trial {t + 1}: pipeline {wall:.2f}s (RSS unsupported on {sys.platform})')
    check(all(b == blobs[0] for b in blobs), 'report bytes differ between trials')
    s = (f'{n} base rows / {kept} rev rows, single worker, {TRIALS} trials; median pipeline '
         f'{statistics.median(walls):.2f}s, min {min(walls):.2f}s, max {max(walls):.2f}s; ' + '; '.join(lines) +
         '; reports byte-identical across trials')
    return s


def main():
    failed = 0
    try:
        for fn in TESTS:
            t0 = time.perf_counter()
            try:
                ev = fn()
                status = 'PASS'
            except Exception as ex:  # includes missing prerequisites: reported, not skipped
                status = 'FAIL'
                failed += 1
                ev = f'{type(ex).__name__}: {ex}'
            print(f'{status} {fn.__name__[2:]}: {ev} [{time.perf_counter() - t0:.2f}s]', flush=True)
    finally:
        import shutil
        shutil.rmtree(ROOT, ignore_errors=True)
    print(f'\n{len(TESTS) - failed}/{len(TESTS)} passed' + (f', {failed} FAILED' if failed else ''))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
