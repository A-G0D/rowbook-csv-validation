#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Project contributors
# Run: BROWSER_PATH=/path/to/chromium python3 -B gate_check.py
# Reads only its sibling gate files; writes only under a fresh temp dir. All pins/approvals are synthetic fixtures.
import copy, csv, hashlib, io, json, os, random, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE_T = (HERE / 'gate-core.js').read_text('utf-8')
PANEL_T = (HERE / 'gate-panel.html').read_text('utf-8')
DOC_T = (HERE / 'GATING.md').read_text('utf-8')
CLI = HERE / 'gate.cjs'
if re.search(r'(?m)^[ \t]*INSERT_CORE_HERE[ \t]*\r?$', CORE_T):
    sys.exit('gate-core.js still contains the core placeholder line; inject the parser core first')
if '</script' in CORE_T.lower():
    sys.exit('gate-core.js contains a script terminator; cannot inline it')
NODE = shutil.which('node')  # the only PATH lookup; needed to locate node
if not NODE:
    sys.exit('node not found')

COLS = ['sku', 'bin', 'qty', 'price']
RULES = ['added', 'removed', 'changed', 'ambiguous', 'empty-key', 'numeric-invalid', 'dup-key-exact', 'dup-key-conflict']
EX = {'ok': 0, 'warnings': 10, 'policy-violation': 20, 'pin-missing': 30, 'pin-malformed': 31, 'pin-stale': 32,
      'pin-untrusted': 33, 'contract-invalid': 40, 'baseline-invalid': 41, 'candidate-invalid': 42, 'internal': 70}
PINRE = r'\Acigate-pin/1:v1:[0-9a-f]{64}:[0-9a-f]{64}:[0-9a-f]{64}\n\Z'
REPORT_KEYS = ['schema', 'version', 'outcome', 'code', 'exit', 'policy', 'baseline', 'counts', 'violations']
MALFORMED = b'sku,bin,qty,price\n"SKU-1,B01,5,1.00\n'
MARK = 'SECRET-MARKER-XYZ'
IDS = ['cig-details', 'cig-form', 'cig-contract', 'cig-baseline', 'cig-candidate', 'cig-pin', 'cig-run', 'cig-status', 'cig-report']
LABELS = {'cig-contract': 'Contract (JSON)', 'cig-baseline': 'Baseline CSV', 'cig-candidate': 'Candidate CSV', 'cig-pin': 'Approved pin'}

_TMP = None
ROOT = None


def setUpModule():
    global _TMP, ROOT
    _TMP = tempfile.TemporaryDirectory(prefix='cigate-')
    ROOT = _TMP.name


def tearDownModule():
    _TMP.cleanup()


def inventory(n=200):
    rng = random.Random(47)
    return [[f'SKU-{i:04d}', f'B{rng.randint(1, 40):02d}', str(rng.randint(1, 500)), f'{rng.randint(100, 9999) / 100:.2f}'] for i in range(n)]


def update(rows):  # 30 quantity changes + 5 new SKUs
    r = [x[:] for x in rows]
    for i in range(0, 150, 5):
        r[i][2] = str(int(r[i][2]) + 7)
    return r + [[f'SKU-{200 + i:04d}', 'B99', '10', '5.00'] for i in range(5)]


def csv_bytes(cols, rows):
    b = io.StringIO()
    w = csv.writer(b, lineterminator='\n')
    w.writerow(cols)
    w.writerows(rows)
    return b.getvalue().encode()


def policy(**mods):
    thr = {r: {'max': 0, 'severity': 'error'} for r in RULES}
    thr['added'] = {'max': 3, 'severity': 'warning'}
    thr['changed'] = {'max': 100, 'severity': 'warning'}
    for k, (m, s) in mods.items():
        thr[k.replace('_', '-')] = {'max': m, 'severity': s}
    return {'schema': 'cigate.contract', 'version': 1, 'columns': list(COLS), 'key': 'sku', 'numeric': 'qty', 'thresholds': thr}


def jtxt(c):
    return json.dumps(c, separators=(',', ':'))


def forge(base, pol):  # same public derivation as the gate: a pin is a checksum, not a signature
    s = hashlib.sha256(f'cigate-pin/1\ncigate.contract\n1\n{base}\n{pol}'.encode()).hexdigest()
    return f'cigate-pin/1:v1:{base}:{pol}:{s}'


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(dir=ROOT))

    def w(self, name, data):
        p = self.d / name
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
        return str(p)

    def cli(self, *a, pin=None, cwd=None):
        env = {} if pin is None else {'CIGATE_PIN': pin}
        r = subprocess.run([NODE, str(CLI), *a], env=env, cwd=cwd or str(self.d), stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=90)
        return r.returncode, r.stdout, r.stderr

    def approve(self, cp, bp, flag=True):
        return self.cli('approve', '--contract', cp, '--baseline', bp, *(['--human-approved'] if flag else []))

    def mkpin(self, cp, bp):
        rc, o, e = self.approve(cp, bp)
        self.assertEqual(rc, 0, e)
        self.assertRegex(o.decode(), PINRE)
        return o.decode().strip()

    def check(self, cp, bp, rp, pin, code=None):
        rc, o, e = self.cli('check', '--contract', cp, '--baseline', bp, '--candidate', rp, pin=pin)
        rep = json.loads(o)
        self.assertEqual(o.decode(), json.dumps(rep, separators=(',', ':'), ensure_ascii=False) + '\n')
        self.assertEqual(list(rep), REPORT_KEYS)
        self.assertEqual(e, b'')
        self.assertEqual(rc, rep['exit'])
        self.assertEqual(rep['exit'], EX[rep['code']])
        if code:
            self.assertEqual(rep['code'], code)
        return rc, rep, o

    def fx(self):
        self.rows = inventory()
        self.cp = self.w('contract.json', jtxt(policy()))
        self.bp = self.w('baseline.csv', csv_bytes(COLS, self.rows))
        self.pn = self.mkpin(self.cp, self.bp)

    def cand(self, rows, cols=COLS, name='candidate.csv'):
        return self.w(name, csv_bytes(cols, rows))


class Outcomes(Base):
    def test_pass(self):
        self.fx()
        rc, rep, _ = self.check(self.cp, self.bp, self.cand(self.rows), self.pn, 'ok')
        self.assertEqual((rc, rep['outcome'], rep['violations']), (0, 'pass', []))
        self.assertEqual(rep['baseline'], hashlib.sha256(Path(self.bp).read_bytes()).hexdigest())
        self.assertEqual(rep['counts']['diff']['added'], 0)

    def test_warehouse_update_warns(self):
        self.fx()
        rc, rep, _ = self.check(self.cp, self.bp, self.cand(update(self.rows)), self.pn, 'warnings')
        self.assertEqual((rc, rep['outcome']), (10, 'pass-with-warnings'))
        self.assertEqual(rep['violations'], [{'code': 'added', 'severity': 'warning', 'count': 5, 'max': 3}])
        d = rep['counts']['diff']
        self.assertEqual((d['added'], d['removed'], d['changed']), (5, 0, 30))

    def test_boundary_is_inclusive(self):
        self.fx()
        cp = self.w('c2.json', jtxt(policy(added=(5, 'warning'))))
        pn = self.mkpin(cp, self.bp)
        rc, rep, _ = self.check(cp, self.bp, self.cand(update(self.rows)), pn, 'ok')
        self.assertEqual(rc, 0)

    def test_removals_fail(self):
        self.fx()
        rc, rep, _ = self.check(self.cp, self.bp, self.cand(self.rows[:-2]), self.pn, 'policy-violation')
        self.assertEqual(rc, 20)
        self.assertIn({'code': 'removed', 'severity': 'error', 'count': 2, 'max': 0}, rep['violations'])

    def test_error_dominates_warning(self):
        self.fx()
        rc, rep, _ = self.check(self.cp, self.bp, self.cand(update(self.rows)[:-7]), self.pn)
        sev = {v['severity'] for v in rep['violations']}
        self.assertEqual(rc, 20)
        self.assertEqual(rep['outcome'], 'fail')
        self.assertIn('error', sev)

    def test_invalid_data_kinds(self):
        self.fx()
        r = self.rows
        kinds = {
            'empty-key': r + [['', 'B01', '5', '1.00']],
            'numeric-invalid': [x[:] if i else [x[0], x[1], 'abc', x[3]] for i, x in enumerate(r)],
            'dup-key-exact': r + [r[3][:]],
            'dup-key-conflict': r + [[r[3][0], r[3][1], '9999', r[3][3]]],
        }
        for k, rows in kinds.items():
            with self.subTest(k):
                rc, rep, _ = self.check(self.cp, self.bp, self.cand(rows, name=k + '.csv'), self.pn, 'policy-violation')
                self.assertTrue(any(v['code'] == k and v['severity'] == 'error' and v['count'] >= 1 for v in rep['violations']), rep)

    def test_deterministic_and_no_raw_values(self):
        self.fx()
        rows = self.rows + [[MARK, MARK, MARK, MARK]]
        rp = self.cand(rows)
        a = self.check(self.cp, self.bp, rp, self.pn)
        b = self.check(self.cp, self.bp, rp, self.pn)
        self.assertEqual(a[2], b[2])
        self.assertNotIn(MARK.encode(), a[2])
        self.assertNotRegex(a[2].decode(), r'\d{4}-\d\d-\d\dT')


class Pins(Base):
    def test_missing(self):
        self.fx()
        rp = self.cand(self.rows)
        for pin in (None, '', '  \n'):
            with self.subTest(pin):
                rc, rep, _ = self.check(self.cp, self.bp, rp, pin, 'pin-missing')
                self.assertEqual((rc, rep['baseline'], rep['counts']), (30, None, None))

    def test_no_repository_fallback_or_flag(self):
        self.fx()
        rp = self.cand(self.rows)
        for n in ('.cigate-pin', 'cigate-pin', 'pin.txt', 'pin'):
            self.w(n, self.pn)
        self.check(self.cp, self.bp, rp, None, 'pin-missing')
        rc, o, _ = self.cli('check', '--contract', self.cp, '--baseline', self.bp, '--candidate', rp, '--pin', self.pn)
        self.assertEqual((rc, o), (2, b''))

    def test_malformed(self):
        self.fx()
        rp = self.cand(self.rows)
        p = self.pn
        parts = p.split(':')
        bad = {'garbage': 'nope', 'tampered': p[:-1] + ('0' if p[-1] != '0' else '1'), 'truncated': p[:-3],
               'upper': p.upper(), 'prefix': 'x' + p, 'swapped': ':'.join([parts[0], parts[1], parts[3], parts[2], parts[4]]),
               'long': p + 'a' * 400}
        for k, v in bad.items():
            with self.subTest(k):
                self.check(self.cp, self.bp, rp, v, 'pin-malformed')

    def test_stale_baseline_then_recovery(self):
        self.fx()
        rows2 = [x[:] for x in self.rows]
        rows2[0][2] = '999'
        bp2 = self.w('baseline2.csv', csv_bytes(COLS, rows2))
        rp = self.cand(self.rows)
        self.check(self.cp, bp2, rp, self.pn, 'pin-stale')
        self.check(self.cp, self.bp, rp, self.pn, 'ok')  # no re-approval needed once baseline is back
        self.check(self.cp, bp2, rp, self.mkpin(self.cp, bp2), 'ok')

    def test_policy_weakening_is_untrusted(self):
        self.fx()
        rp = self.cand(self.rows)
        mods = {'max-up': policy(removed=(10, 'error')), 'sev-down': policy(removed=(0, 'warning')),
                'dup-down': policy(dup_key_conflict=(0, 'warning')), 'added-tight': policy(added=(4, 'warning'))}
        nm = policy()
        nm['numeric'] = None
        mods['numeric-off'] = nm
        for k, c in mods.items():
            with self.subTest(k):
                self.check(self.w(k + '.json', jtxt(c)), self.bp, rp, self.pn, 'pin-untrusted')

    def test_format_only_contract_change_keeps_pin(self):
        self.fx()
        cp = self.w('pretty.json', json.dumps(policy(), indent=4, sort_keys=True))
        self.check(cp, self.bp, self.cand(self.rows), self.pn, 'ok')

    def test_trailing_newline_in_env_is_tolerated(self):
        self.fx()
        self.check(self.cp, self.bp, self.cand(self.rows), self.pn + '\n', 'ok')

    def test_forged_pins_are_classified(self):
        self.fx()
        rp = self.cand(self.rows)
        _, _, base, pol, _ = self.pn.split(':')
        self.check(self.cp, self.bp, rp, forge('0' * 64, pol), 'pin-stale')
        self.check(self.cp, self.bp, rp, forge(base, '1' * 64), 'pin-untrusted')
        dup = self.w('dupbase.csv', csv_bytes(COLS, self.rows + [self.rows[0][:]]))
        h = hashlib.sha256(Path(dup).read_bytes()).hexdigest()
        self.check(self.cp, dup, rp, forge(h, pol), 'baseline-invalid')  # pin match does not excuse a dirty baseline
        hdr = self.w('hdrbase.csv', csv_bytes(['sku', 'qty', 'bin', 'price'], [[x[0], x[2], x[1], x[3]] for x in self.rows]))
        h = hashlib.sha256(Path(hdr).read_bytes()).hexdigest()
        self.check(self.cp, hdr, rp, forge(h, pol), 'baseline-invalid')

    def test_recovery_after_failures_without_reapproval(self):
        self.fx()
        good = self.cand(update(self.rows))
        first = self.check(self.cp, self.bp, good, self.pn, 'warnings')[2]
        self.check(self.cp, self.bp, self.w('bad.csv', MALFORMED), self.pn, 'candidate-invalid')
        self.check(self.cp, self.bp, good, None, 'pin-missing')
        self.check(self.cp, self.bp, good, 'junk', 'pin-malformed')
        self.check(self.w('weak.json', jtxt(policy(removed=(9, 'error')))), self.bp, good, self.pn, 'pin-untrusted')
        self.assertEqual(self.check(self.cp, self.bp, good, self.pn)[2], first)


class Contracts(Base):
    def variants(self):
        base = policy()
        t = jtxt(base)

        def mut(f):
            c = copy.deepcopy(base)
            f(c)
            return jtxt(c)
        thr = lambda f: mut(lambda c: f(c['thresholds']['added']))
        return {
            'empty': '', 'truncated': t[:-5], 'array-root': '[]', 'null-root': 'null', 'trailing': t + 'x',
            'dup-key': t.replace('"version":1', '"version":1,"version":1', 1),
            'dup-nested': t.replace('"max":3,"severity":"warning"', '"max":3,"max":3,"severity":"warning"', 1),
            'extra-top': mut(lambda c: c.update(extra=1)), 'missing-key': mut(lambda c: c.pop('key')),
            'bad-version': mut(lambda c: c.update(version=2)), 'version-string': mut(lambda c: c.update(version='1')),
            'bad-schema': mut(lambda c: c.update(schema='other')), 'numeric-type': mut(lambda c: c.update(numeric=5)),
            'key-not-column': mut(lambda c: c.update(key='nope')), 'numeric-is-key': mut(lambda c: c.update(numeric='sku')),
            'dup-columns': mut(lambda c: c.update(columns=['sku', 'sku', 'qty', 'price'])),
            'one-column': mut(lambda c: c.update(columns=['sku'])),
            'control-char': mut(lambda c: c.update(columns=['sku', 'b\u0001', 'qty', 'price'])),
            'neg-max': thr(lambda x: x.update(max=-1)), 'huge-max': thr(lambda x: x.update(max=10 ** 9)),
            'str-max': thr(lambda x: x.update(max='3')), 'bool-max': thr(lambda x: x.update(max=True)),
            'float-max': t.replace('"max":3', '"max":3.5', 1), 'exp-max': t.replace('"max":3', '"max":3e0', 1),
            'neg-zero': t.replace('"max":0', '"max":-0', 1),
            'bad-severity': thr(lambda x: x.update(severity='info')), 'extra-field': thr(lambda x: x.update(x=1)),
            'missing-rule': mut(lambda c: c['thresholds'].pop('removed')),
            'extra-rule': mut(lambda c: c['thresholds'].update(bogus={'max': 0, 'severity': 'error'})),
        }

    def test_invalid_contracts(self):
        self.fx()
        rp = self.cand(self.rows)
        for k, v in self.variants().items():
            with self.subTest(k):
                rc, rep, _ = self.check(self.w('c.json', v), self.bp, rp, self.pn, 'contract-invalid')
                self.assertEqual((rc, rep['policy']), (40, None))

    def test_raw_byte_cases(self):
        self.fx()
        rp = self.cand(self.rows)
        t = jtxt(policy()).encode()
        for k, v in {'bom': b'\xef\xbb\xbf' + t, 'bad-utf8': b'\xff\xfe', 'oversize': t + b' ' * 9000}.items():
            with self.subTest(k):
                self.check(self.w('c.json', v), self.bp, rp, self.pn, 'contract-invalid')

    def test_nonregular_and_missing(self):
        self.fx()
        rp = self.cand(self.rows)
        self.check(str(self.d / 'absent.json'), self.bp, rp, self.pn, 'contract-invalid')
        self.check(str(self.d), self.bp, rp, self.pn, 'contract-invalid')
        if hasattr(os, 'mkfifo'):
            f = str(self.d / 'c.fifo')
            os.mkfifo(f)
            self.check(f, self.bp, rp, self.pn, 'contract-invalid')


class Inputs(Base):
    def test_baseline_failures(self):
        self.fx()
        rp = self.cand(self.rows)
        self.check(self.cp, self.w('mal.csv', MALFORMED), rp, self.pn, 'baseline-invalid')
        self.check(self.cp, str(self.d / 'absent.csv'), rp, self.pn, 'baseline-invalid')
        self.check(self.cp, str(self.d), rp, self.pn, 'baseline-invalid')
        if hasattr(os, 'mkfifo'):
            f = str(self.d / 'b.fifo')
            os.mkfifo(f)
            self.check(self.cp, f, rp, self.pn, 'baseline-invalid')

    def test_candidate_failures(self):
        self.fx()
        bad = {'malformed': self.w('m.csv', MALFORMED),
               'header-order': self.cand([[x[0], x[2], x[1], x[3]] for x in self.rows], ['sku', 'qty', 'bin', 'price'], 'h.csv'),
               'missing-col': self.cand([x[:3] for x in self.rows], COLS[:3], 'mc.csv'),
               'absent': str(self.d / 'absent.csv'), 'dir': str(self.d),
               'oversize': self.w('big.csv', b'a' * (16 * 1024 * 1024 + 1))}
        if hasattr(os, 'mkfifo'):
            bad['fifo'] = str(self.d / 'r.fifo')
            os.mkfifo(bad['fifo'])
        for k, p in bad.items():
            with self.subTest(k):
                rc, rep, _ = self.check(self.cp, self.bp, p, self.pn, 'candidate-invalid')
                self.assertEqual(rc, 42)
                self.assertIsNotNone(rep['baseline'])  # trust was established before the candidate was touched


class Approve(Base):
    def test_requires_flag_and_prints_only_pin(self):
        self.fx()
        rc, o, _ = self.approve(self.cp, self.bp, flag=False)
        self.assertEqual((rc, o), (2, b''))
        snap = {p.name: p.read_bytes() for p in self.d.iterdir()}
        rc, o, e = self.approve(self.cp, self.bp)
        self.assertEqual((rc, e), (0, b''))
        self.assertRegex(o.decode(), PINRE)
        self.assertEqual(o.decode().strip(), self.pn)  # deterministic
        self.assertEqual(snap, {p.name: p.read_bytes() for p in self.d.iterdir()})  # no files written or overwritten

    def test_pin_binds_baseline_and_policy(self):
        self.fx()
        rows2 = [x[:] for x in self.rows]
        rows2[1][1] = 'B77'
        p2 = self.mkpin(self.cp, self.w('b2.csv', csv_bytes(COLS, rows2)))
        p3 = self.mkpin(self.w('c3.json', jtxt(policy(added=(9, 'warning')))), self.bp)
        self.assertEqual(len({self.pn, p2, p3}), 3)

    def test_refuses_invalid_baseline_and_contract(self):
        self.fx()
        r = self.rows
        bad = {'malformed': MALFORMED, 'dup-exact': csv_bytes(COLS, r + [r[0][:]]),
               'dup-conflict': csv_bytes(COLS, r + [[r[0][0], 'B01', '1', '1.00']]),
               'empty-key': csv_bytes(COLS, r + [['', 'B01', '1', '1.00']]),
               'bad-numeric': csv_bytes(COLS, r + [['SKU-9999', 'B01', 'abc', '1.00']]),
               'header': csv_bytes(['sku', 'qty', 'bin', 'price'], [[x[0], x[2], x[1], x[3]] for x in r])}
        for k, v in bad.items():
            with self.subTest(k):
                rc, o, e = self.approve(self.cp, self.w(k + '.csv', v))
                self.assertEqual((rc, o), (41, b''))
        rc, o, _ = self.approve(self.w('x.json', '{}'), self.bp)
        self.assertEqual((rc, o), (40, b''))


class Usage(Base):
    def test_internal_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            contract = tmp_path / "contract.json"
            baseline = tmp_path / "baseline.json"
            candidate = tmp_path / "candidate.json"
            for f in (contract, baseline, candidate):
                f.write_text("{}\n", encoding="utf-8")
            stub = tmp_path / "stub.js"
            stub.write_text(
                "globalThis.Blob = function Blob() {\n"
                "  throw new Error('simulated resource failure');\n"
                "};\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                [
                    str(NODE),
                    "--require",
                    str(stub),
                    str(CLI),
                    "check",
                    "--contract",
                    str(contract),
                    "--baseline",
                    str(baseline),
                    "--candidate",
                    str(candidate),
                ],
                env={},
                cwd=tmp,
                capture_output=True,
                text=True,
                shell=False,
                timeout=30,
            )
            self.assertEqual(result.returncode, 70)
            self.assertEqual(result.stdout, "")
            self.assertIn("internal", result.stderr)
    def test_usage_errors(self):
        self.fx()
        c, b = self.cp, self.bp
        for a in ([], ['bogus'], ['constructor'], ['check'], ['approve', '--contract', c, '--baseline', b, '--human-approved', '--human-approved'],
                  ['approve', '--contract', c, '--baseline', b, '--human-approved', '--candidate', b],
                  ['check', '--contract', c, '--contract', c, '--baseline', b, '--candidate', b],
                  ['check', '--contract', c, '--baseline', b, '--candidate', b, 'extra']):
            with self.subTest(a):
                rc, o, _ = self.cli(*a)
                self.assertEqual((rc, o), (2, b''))


class Docs(Base):
    def test_exit_table_documented(self):
        for n in list(EX.values()) + [2]:
            self.assertRegex(DOC_T, r'\|\s*%d\s*\|' % n)
        self.assertIn('CIGATE_PIN', DOC_T)

    def test_selector_alignment(self):
        for i in IDS:
            self.assertIn(f'id="{i}"', PANEL_T)
            if i != 'cig-details':
                self.assertIn(f"'{i}'", PANEL_T) if i not in ('cig-form',) else None
        for i, t in LABELS.items():
            self.assertIn(f'<label for="{i}">{t}</label>', PANEL_T)
        self.assertEqual(PANEL_T.count('<script>'), 1)
        for bad in ('<html', '<body', '<main'):
            self.assertNotIn(bad, PANEL_T)


class BrowserParity(Base):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        exe = os.environ.get('BROWSER_PATH')
        if not exe or not os.path.isfile(exe):
            raise RuntimeError('BROWSER_PATH must name a Chromium executable')
        cls.pw = sync_playwright().start()
        cls.br = cls.pw.chromium.launch(executable_path=exe, headless=True)
        cls.ctx = cls.br.new_context(offline=True, accept_downloads=False)
        cls.page = cls.ctx.new_page()
        cls.reqs, cls.errs, cls.n = [], [], 0
        cls.page.on('request', lambda r: cls.reqs.append(r.url))
        cls.page.on('pageerror', lambda e: cls.errs.append(str(e)))
        cls.page.on('console', lambda m: cls.errs.append(m.text) if m.type == 'error' else None)
        csp = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'"
        html = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
                f'<meta http-equiv="Content-Security-Policy" content="{csp}"><title>gate</title>'
                f'<script>{CORE_T}</script></head><body><main>{PANEL_T}</main></body></html>')
        idx = Path(ROOT) / 'index.html'
        idx.write_text((HERE / "index.html").read_text("utf-8"), 'utf-8')
        cls.page.goto(idx.as_uri())

    @classmethod
    def tearDownClass(cls):
        for o in (getattr(cls, 'ctx', None), getattr(cls, 'br', None)):
            try:
                o and o.close()
            except Exception:
                pass
        if getattr(cls, 'pw', None):
            cls.pw.stop()

    def ui(self, cp, bp, rp, pin):
        from playwright.sync_api import expect
        p = self.page.locator('#cig-panel')
        p.get_by_label(LABELS['cig-contract'], exact=True).set_input_files(cp)
        p.get_by_label(LABELS['cig-baseline'], exact=True).set_input_files(bp)
        p.get_by_label(LABELS['cig-candidate'], exact=True).set_input_files(rp)
        p.get_by_label(LABELS['cig-pin'], exact=True).fill(pin or '')
        type(self).n += 1
        p.get_by_role('button', name='Run gate').click()
        rep = p.locator('#cig-report')
        expect(rep).to_have_attribute('data-run', str(self.n))  # fresh result, not a stale one
        expect(p.locator('#cig-status')).to_have_attribute('data-state', 'done')
        return rep

    def test_ui_structure_and_csp(self):
        from playwright.sync_api import expect
        p = self.page.locator('#cig-panel')
        expect(p.locator('details#cig-details')).to_have_attribute('open', '')
        for t in LABELS.values():
            expect(p.get_by_label(t, exact=True)).to_be_visible()
        expect(p.get_by_role('button', name='Run gate')).to_be_enabled()
        expect(p.get_by_role('status')).to_be_visible()

    def test_cli_and_browser_emit_identical_bytes(self):
        from playwright.sync_api import expect
        self.fx()
        rows, cp, bp, pn = self.rows, self.cp, self.bp, self.pn
        clean = self.cand(rows, name='clean.csv')
        warn = self.cand(update(rows), name='warn.csv')
        rem = self.cand(rows[:-2], name='rem.csv')
        rows2 = [x[:] for x in rows]
        rows2[0][2] = '999'
        other = self.w('other.csv', csv_bytes(COLS, rows2))
        dupc = self.w('dup.json', jtxt(policy()).replace('"version":1', '"version":1,"version":1', 1))
        weak = self.w('weak.json', jtxt(policy(removed=(10, 'error'))))
        badb = self.w('badb.csv', MALFORMED)
        cases = [('clean', cp, bp, clean, pn, 0), ('warn', cp, bp, warn, pn, 10), ('removal', cp, bp, rem, pn, 20),
                 ('no pin', cp, bp, clean, '', 30), ('bad pin', cp, bp, clean, 'nope', 31),
                 ('stale', cp, other, clean, pn, 32), ('untrusted', weak, bp, clean, pn, 33),
                 ('contract dup key', dupc, bp, clean, pn, 40), ('bad baseline', cp, badb, clean, pn, 41),
                 ('bad candidate', cp, bp, badb, pn, 42), ('recovered', cp, bp, clean, pn, 0), ('warn again', cp, bp, warn, pn, 10)]
        for name, c, b, r, pin, want in cases:
            with self.subTest(name):
                rc, o, _ = self.cli('check', '--contract', c, '--baseline', b, '--candidate', r, pin=pin)
                self.assertEqual(rc, want)
                exp = o.decode()[:-1]
                rep = self.ui(c, b, r, pin)
                expect(rep).to_have_attribute('data-exit', str(want))
                expect(rep).to_have_text(exp)
                self.assertEqual(rep.text_content(), exp)  # exact bytes, no normalization
        self.assertTrue(all(u.startswith(('file:', 'about:', 'data:', 'blob:')) for u in self.reqs), self.reqs)
        self.assertEqual(self.errs, [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
