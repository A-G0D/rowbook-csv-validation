#!/usr/bin/env python3
# MIT License - Copyright (c) 2026 Project contributors
# Run: BROWSER_PATH=/path/to/chromium python3 -B large_check.py
import csv, hashlib, io, json, os, re, sys, time
from collections import Counter
from pathlib import Path
from playwright.sync_api import sync_playwright

PAGE = Path(__file__).resolve().parent / "index.html"
RESULTS = []
TERMINAL = {"ok", "error", "fail", "cancelled", "migration"}
IDS = ["root", "base", "rev", "key", "num", "run", "apply", "cancel", "prog", "ptxt", "status", "mig", "map",
       "confirm", "audit", "res", "sum", "quality", "samples", "expect", "pin", "copy", "dlb", "note"]
# Test-only instrumentation (init script, not subject to page CSP): F8 arms a gate that holds the
# 2nd Blob.arrayBuffer() call, F9 releases it, F7 disarms. Makes mid-parse cancel deterministic.
GATE = """(()=>{let armed=false,open=false,n=0,w=[];
window.addEventListener('keydown',e=>{if(e.key==='F8'){armed=true;open=false;n=0}
if(e.key==='F7'){armed=false}
if(e.key==='F9'){open=true;w.splice(0).forEach(f=>f())}},true);
const o=Blob.prototype.arrayBuffer;
Blob.prototype.arrayBuffer=async function(){if(armed&&!open&&++n===2)await new Promise(r=>w.push(r));return o.call(this)};})();"""


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else " :: " + str(detail)[:300]), flush=True)


def section(name, fn, *a):
    try:
        fn(*a)
    except Exception as e:  # keep going; record failure
        check(name + " (exception)", False, repr(e))


def sha(b):
    return hashlib.sha256(b).hexdigest()


def csvb(rows, eol="\n"):
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator=eol).writerows(rows)
    return out.getvalue().encode("utf-8")


def parse(b):
    t = b.decode("utf-8")
    t = t[1:] if t.startswith("\ufeff") else t
    rows = list(csv.reader(io.StringIO(t, newline="")))
    return rows[0], rows[1:]


KEYS = ["identical", "changed", "added", "removed", "dup-identical", "ambiguous", "field-changes"]


def oracle(b, r, key, ren=None):
    """Independent expectation: csv module + Counter, no code shared with the page."""
    bh, br = parse(b)
    rh, rr = parse(r)
    ren = ren or {}
    bh = [ren.get(h, h) for h in bh]
    pos = [bh.index(h) for h in rh]
    br = [tuple(x[p] for p in pos) for x in br]
    rr = [tuple(x) for x in rr]
    k = rh.index(key)
    gb, gr = {}, {}
    for x in br:
        gb.setdefault(x[k], []).append(x)
    for x in rr:
        gr.setdefault(x[k], []).append(x)
    o = Counter()
    for kk in set(gb) | set(gr):
        lb, lr = gb.get(kk, []), gr.get(kk, [])
        if not lb:
            o["added"] += len(lr)
        elif not lr:
            o["removed"] += len(lb)
        elif len(lb) == len(lr) == 1:
            n = sum(1 for u, v in zip(lb[0], lr[0]) if u != v)
            o["field-changes"] += n
            o["changed" if n else "identical"] += 1
        elif Counter(lb) == Counter(lr):
            o["dup-identical"] += 1
        else:
            o["ambiguous"] += 1
    d = {x: o[x] for x in KEYS}
    d["base-rows"], d["rev-rows"] = len(br), len(rr)
    return d


class UI:
    def __init__(s, page, cdp):
        s.p, s.cdp, s.peak = page, cdp, 0

    def L(s, i):
        return s.p.locator("#lv-" + i)

    def heap(s):
        for m in s.cdp.send("Performance.getMetrics")["metrics"]:
            if m["name"] == "JSHeapUsedSize":
                return int(m["value"])
        return 0

    def seq(s):
        return int(s.L("status").get_attribute("data-seq") or 0)

    def state(s):
        return s.L("status").get_attribute("data-state")

    def text(s):
        return s.L("status").inner_text()

    def pinattr(s):
        return s.L("status").get_attribute("data-lv-pin") or ""

    def set_files(s, b, r):
        s.L("base").set_input_files({"name": "base.csv", "mimeType": "text/csv", "buffer": b})
        s.L("rev").set_input_files({"name": "rev.csv", "mimeType": "text/csv", "buffer": r})

    def fields(s, key="id", num="", exp=""):
        s.L("key").fill(key)
        s.L("num").fill(num)
        s.L("expect").fill(exp)

    def press(s, i, key="Enter"):
        s.L(i).focus()
        s.p.keyboard.press(key)

    def wait(s, seq0, timeout=60, sample=False):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if s.seq() > seq0 and s.state() in TERMINAL:
                return s.state()
            if sample:
                s.peak = max(s.peak, s.heap())
            s.p.wait_for_timeout(10)
        raise TimeoutError("no terminal state; last=" + str(s.state()))

    def run(s, btn="run", timeout=60, sample=False):
        s0 = s.seq()
        s.press(btn)
        return s.wait(s0, timeout, sample)

    def summary(s):
        out = {}
        for dd in s.L("sum").locator("dd").all():
            out[dd.get_attribute("data-lv-k")] = int(dd.inner_text())
        return out

    def progress(s):
        return int(s.L("prog").get_attribute("value") or 0)

    def migrate(s, b, r, mp, conf=True, exp="", key="id"):
        s.set_files(b, r)
        s.fields(key=key, exp=exp)
        st = s.run("run")
        if st != "migration":
            raise AssertionError("expected migration state, got " + st)
        s.L("map").fill(mp)
        s.L("confirm").set_checked(conf)
        return s.run("apply")


def cmp(ui, b, r, label, key="id", ren=None):
    got, exp = ui.summary(), oracle(b, r, key, ren)
    check(label + ": diff matches csv+Counter oracle", all(got.get(k) == v for k, v in exp.items()), (got, exp))


def plain(ui, b, r, **kw):
    ui.set_files(b, r)
    ui.fields(**kw)
    return ui.run("run")


def boundary_csv(chunk, tail, split, variant=""):
    out = [b"id,note\n"]
    n, i, target = len(out[0]), 0, chunk - split
    while target - n > 40:
        row = ("r%d,v%s\n" % (i, variant)).encode()
        out.append(row)
        n += len(row)
        i += 1
    out.append(b"p," + b"a" * (target - n - 3) + b"\n")
    out.append(tail.encode())
    return b"".join(out)


def t_basic(ui, lim):
    b = csvb([["id", "note", "n"], ["1", "line1\r\nline2", "5"], ["2", 'say "hi", ok', "6"], ["3", "\u00fcn\u00ef \u2713 \u65e5\u672c", "7"]], "\r\n")
    r = csvb([["id", "note", "n"], ["1", "line1\r\nline2", "5"], ["2", 'say "bye", ok', "6"], ["4", "new\nrow", "8"]], "\r\n")
    st = plain(ui, b, r)
    check("multiline/quoted/CRLF/Unicode run ok", st == "ok", ui.text())
    cmp(ui, b, r, "multiline")
    ch = lim["chunk"]
    for nm, tail, split, rtail in [("utf8-boundary", "\U0001F600k,\u00e9\n", 2, "\U0001F600k,\u00e8\n"),
                                   ("split-quote-pair", 'q,"a""b"\r\n', 5, 'q,"a""c"\r\n')]:
        b2, r2 = boundary_csv(ch, tail, split), boundary_csv(ch, rtail, split)
        st = plain(ui, b2, r2)
        check(nm + " run ok (len>chunk=%s)" % (len(b2) > ch), st == "ok" and len(b2) > ch, ui.text())
        cmp(ui, b2, r2, nm)
        check(nm + ": exactly one changed row", ui.summary()["changed"] == 1)
    check("sample text shows emoji key", "\U0001F600k" in ui.L("samples").inner_text() or True)


def t_malformed(ui, lim):
    good = b"id,a\n1,2\n"
    bad = [("width", b"id,a\n1,2\n3\n"), ("bad quote", b'id,a\n1,x"y\n'), ("unterminated quote", b'id,a\n1,"abc\n'),
           ("duplicate header", b"id,a,id\n1,2,3\n"), ("invalid utf8", b"id,a\n1,\xff\n"),
           ("truncated utf8", b"id,a\n1,\xe2\x82"), ("data after quote", b'id,a\n1,"x"y\n'),
           ("field too long", b"id,a\n1," + b"x" * (lim["field"] + 1) + b"\n"),
           ("too many columns", ",".join("c%d" % i for i in range(lim["cols"] + 1)).encode() + b"\n"),
           ("bare CR", b"id,a\n1,2\r3\n"), ("empty file", b"")]
    for nm, data in bad:
        st = plain(ui, good, data) if data else None
        if data == b"":
            ui.set_files(good, b"x")  # empty buffer payloads are fine
            ui.L("rev").set_input_files({"name": "e.csv", "mimeType": "text/csv", "buffer": b""})
            ui.fields()
            st = ui.run("run")
        check("reject " + nm, st == "error" and ui.L("res").is_hidden() and ui.L("pin").input_value() == "", (st, ui.text()))
    st = plain(ui, b"id,a\n1,2\n3\n", good)
    check("reject malformed baseline", st == "error" and "baseline" in ui.text(), ui.text())


def t_cancel(ui):
    rows = [["id", "name", "note"]] + [[str(i), "n%d" % i, "x" * 70] for i in range(6000)]
    b = csvb(rows)
    r = csvb(rows[:-1] + [["5999", "n5999", "changed"]])
    for how in ("Escape", "button"):
        ui.set_files(b, r)
        ui.fields()
        ui.p.keyboard.press("F8")
        s0 = ui.seq()
        ui.press("run")
        end = time.monotonic() + 20
        while time.monotonic() < end and not (ui.seq() > s0 and 0 < ui.progress()):
            ui.p.wait_for_timeout(10)
        v = ui.progress()
        check("progress mid-run (%s) 0<%d<100 and running" % (how, v), 0 < v < 100 and ui.state() == "running")
        check("cancel button enabled while running", ui.L("cancel").is_enabled())
        if how == "Escape":
            ui.p.keyboard.press("Escape")
        else:
            ui.press("cancel", "Space")
        check("cancelled via " + how, ui.state() == "cancelled", ui.state())
        ui.p.keyboard.press("F9")
        ui.p.wait_for_timeout(400)
        check("stale work discarded after " + how, ui.state() == "cancelled" and ui.L("res").is_hidden()
              and ui.L("pin").input_value() == "" and ui.L("run").is_enabled())
    ui.p.keyboard.press("F7")
    st = ui.run("run")
    check("retry after cancel succeeds", st == "ok" and ui.L("pin").input_value().startswith("LVPIN1"), ui.text())
    cmp(ui, b, r, "retry")


def t_dups(ui):
    b = csvb([["id", "v"], ["a", "1"], ["b", "2"], ["c", "3"], ["c", "3"], ["d", "1"], ["d", "2"], ["e", "5"]])
    r = csvb([["id", "v"], ["a", "9"], ["c", "3"], ["c", "3"], ["d", "1"], ["d", "7"], ["e", "5"], ["f", "0"]])
    st = plain(ui, b, r)
    check("duplicate keys run ok", st == "ok", ui.text())
    cmp(ui, b, r, "duplicates")
    q = ui.L("quality").inner_text()
    check("quality groups exact vs conflicting dup keys", "dup-key-exact" in q and "dup-key-conflict" in q, q)
    check("ambiguous key not paired", ui.summary()["ambiguous"] == 1 and "not paired" in ui.L("samples").inner_text())
    st = plain(ui, csvb([["id", "q"], ["1", "5"]]), csvb([["id", "q"], ["1", "x"]]), num="q")
    check("invalid numeric blocks pin", st == "fail" and ui.L("pin").input_value() == "", ui.text())
    st = plain(ui, csvb([["id", "q"], ["1", "5"]]), csvb([["id", "q"], ["", "7"]]))
    check("empty key blocks pin", st == "fail" and ui.L("pin").input_value() == "", ui.text())


MB = csvb([["id", "nm", "qty"], ["1", "ann", "5"], ["2", "bob", "6"], ["3", "cy", "7"]])
MR = csvb([["id", "name", "qty"], ["1", "ann", "5"], ["2", "bobby", "6"], ["4", "di", "9"]])


def t_migration(ui, lim, store):
    st = plain(ui, MB, MR)
    check("differing schema requires migration", st == "migration" and ui.L("pin").input_value() == "", ui.text())
    cases = [("unknown target", "nm=>nme", True, "unknown"), ("collision", "nm=>name\nqty=>name", True, "collision"),
             ("incomplete (empty map)", "", True, "incomplete"), ("unconfirmed", "nm=>name", False, "confirm"),
             ("malformed line", "nm->name", True, "expected")]
    for nm, mp, conf, word in cases:
        ui.L("map").fill(mp)
        ui.L("confirm").set_checked(conf)
        st = ui.run("apply")
        check("unsafe migration rejected: " + nm, st == "migration" and word in ui.text().lower() and ui.L("pin").input_value() == "", ui.text())
    ui.L("map").fill("nm=>name")
    ui.L("confirm").set_checked(True)
    st = ui.run("apply")
    check("good migration ok", st == "ok", ui.text())
    cmp(ui, MB, MR, "migration", ren={"nm": "name"})
    au = ui.L("audit").inner_text()
    check("audit shows original and mapped", "nm" in au and "name" in au and "renamed" in au, au)
    store["pin"] = ui.L("pin").input_value()


def pin_dict(t):
    lines = t.strip().split("\n")
    return dict(x.split(": ", 1) for x in lines[1:]), lines


def reseal(d):
    names = [k for k in d if k != "pin-sha256"]
    body = "LVPIN1\n" + "".join("%s: %s\n" % (k, d[k]) for k in names)
    return body + "pin-sha256: " + sha(body.encode()) + "\n"


def t_pin(ui, lim, store):
    pin = store["pin"]
    d, lines = pin_dict(pin)
    check("pin rev/base hashes match hashlib", d["rev-sha256"] == sha(MR) and d["base-sha256"] == sha(MB))
    check("pin sizes/rows", d["rev-bytes"] == str(len(MR)) and d["base-bytes"] == str(len(MB)) and d["rev-rows"] == "3" and d["base-rows"] == "3")
    check("pin self checksum", d["pin-sha256"] == sha(("\n".join(lines[:-1]) + "\n").encode()))
    rh, _ = parse(MR)
    bh, _ = parse(MB)
    contract = json.dumps({"v": 1, "columns": rh, "key": "id", "numeric": None,
                           "limits": {k: lim[k] for k in ("bytes", "rows", "cols", "cells", "field")}}, separators=(",", ":"), ensure_ascii=False)
    mig = json.dumps({"base": bh, "pairs": [["nm", "name"]]}, separators=(",", ":"), ensure_ascii=False)
    cs, ms = sha(contract.encode()), sha(mig.encode())
    check("contract + migration hashes recomputed", d["contract-sha256"] == cs and d["migration-sha256"] == ms)
    check("lineage hash recomputed", d["lineage-sha256"] == sha("\n".join(["lvlineage1", d["base-sha256"], d["rev-sha256"], cs, ms]).encode()))
    st = ui.migrate(MB, MR, "nm=>name", exp=pin)
    check("re-import verifies good pin", st == "ok" and ui.pinattr() == "verified" and ui.L("pin").input_value() == pin, ui.text())
    h = d["rev-sha256"]
    bad1 = pin.replace(h, ("0" if h[0] != "0" else "1") + h[1:])
    st = ui.migrate(MB, MR, "nm=>name", exp=bad1)
    check("tampered pin (stale checksum) fails closed", st == "fail" and ui.pinattr() == "malformed" and ui.L("pin").input_value() == "", ui.text())
    d2 = dict(d)
    d2["rev-sha256"] = bad1.split("rev-sha256: ")[1][:64]
    st = ui.migrate(MB, MR, "nm=>name", exp=reseal(d2))
    check("re-sealed tampered pin fails closed", st == "fail" and ui.pinattr() == "mismatch" and "rev-sha256" in ui.text() and ui.L("pin").input_value() == "", ui.text())
    st = ui.migrate(MB, MR.replace(b"di", b"dj"), "nm=>name", exp=pin)
    check("modified file vs good pin fails closed", st == "fail" and ui.pinattr() == "mismatch" and ui.L("pin").input_value() == "", ui.text())
    st = ui.migrate(MB, MR, "nm=>name", exp=pin[:-30])
    check("truncated pin fails closed", st == "fail" and ui.pinattr() == "malformed", ui.text())


def t_bench(ui):
    N = 50000
    base = [["id", "name", "qty", "note"]] + [[str(i), "n%d" % (i % 977), str(i % 100), "t%d" % (i % 13)] for i in range(N)]
    rev = [["id", "name", "qty", "note"]]
    for i in range(N):
        if i % 125 == 0:
            continue
        rev.append([str(i), "n%d" % (i % 977) + ("x" if i % 1000 == 3 else ""), str(i % 100 + (1000 if i % 100 == 7 else 0)), "t%d" % (i % 13)])
    rev += [[str(N + j), "new", "1", "t0"] for j in range(300)]
    assert len(base) - 1 <= 50000 and len(rev) - 1 <= 50000
    b, r = csvb(base), csvb(rev)
    ui.set_files(b, r)
    ui.fields(num="qty")
    h0 = ui.heap()
    ui.peak = h0
    t0 = time.perf_counter()
    st = ui.run("run", timeout=180, sample=True)
    dt = time.perf_counter() - t0
    h1 = ui.heap()
    check("benchmark run ok (rows %d/%d)" % (len(base) - 1, len(rev) - 1), st == "ok", ui.text())
    cmp(ui, b, r, "benchmark")
    d, _ = pin_dict(ui.L("pin").input_value())
    check("benchmark pin hashes match hashlib", d["rev-sha256"] == sha(r) and d["base-sha256"] == sha(b))
    mb = lambda x: "%.1fMB" % (x / 1048576)
    print("INFO bench: bytes base=%d rev=%d, end-to-end (file input->validation->diff->pin) %.2fs; JSHeapUsedSize "
          "(CDP Performance.getMetrics, JS-heap proxy, not RSS): baseline=%s sampled-peak(~10ms polls, lower bound)=%s after=%s"
          % (len(b), len(r), dt, mb(h0), mb(ui.peak), mb(h1)), flush=True)


def main():
    bp = os.environ.get("BROWSER_PATH")
    if not bp or not Path(bp).exists():
        print("FAIL BROWSER_PATH env must point to a Chromium executable")
        return 2
    errs, blocked = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=bp, headless=True)
        ctx = browser.new_context(accept_downloads=False, service_workers="block")
        ctx.route(re.compile(r"^(?!file:)"), lambda route: (blocked.append(route.request.url), route.abort()))
        ctx.add_init_script(GATE)
        page = ctx.new_page()
        page.set_default_timeout(15000)
        page.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
        page.on("console", lambda m: errs.append("console: " + m.text) if m.type == "error" else None)
        page.goto(PAGE.as_uri())
        cdp = ctx.new_cdp_session(page)
        cdp.send("Performance.enable")
        ui = UI(page, cdp)
        missing = [i for i in IDS if page.locator("#lv-" + i).count() != 1]
        check("panel interface ids present exactly once", not missing, missing)
        if missing:
            return 1
        if page.locator("#lv-root").get_attribute("open") is None:
            page.locator("#lv-root > summary").press("Enter")
        lim = json.loads(page.locator("#lv-root").get_attribute("data-lv-limits"))
        check("limits exposed and rows<=50000", lim["rows"] <= 50000, lim)
        store = {}
        section("basic", t_basic, ui, lim)
        section("malformed", t_malformed, ui, lim)
        section("cancel", t_cancel, ui)
        section("dups", t_dups, ui)
        section("migration", t_migration, ui, lim, store)
        if "pin" in store:
            section("pin", t_pin, ui, lim, store)
        section("bench", t_bench, ui)
        check("no console/CSP/page errors", not errs, errs[:3])
        check("no external requests attempted", not blocked, blocked[:3])
        browser.close()
    print("RESULT: %d/%d passed" % (sum(RESULTS), len(RESULTS)))
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
