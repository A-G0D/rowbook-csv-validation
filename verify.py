#!/usr/bin/env python3
"""Rowbook acceptance driver. Run: python3 -B verify.py  (needs Playwright for Python + BROWSER_PATH)."""
import csv, io, json, math, os, re, statistics, sys, time, hashlib
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
URL = (HERE / "index.html").as_uri()
EXPECTED_H = ["area", "perimeter", "compactness", "length", "width", "asymmetry", "groove", "variety"]
R = []

def check(name, ok, detail=""):
    R.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f" [{detail}]" if detail else ""))

@contextmanager
def step(name):
    try:
        yield
    except Exception as e:
        check(name + " (exception)", False, f"{type(e).__name__}: {str(e)[:300]}")

# ---------- independent oracle (Python csv + Counter, no shared code with index.html) ----------
def valid_int(v):
    return re.fullmatch(r"[+-]?\d+", v) is not None and abs(int(v)) <= 2**53 - 1

def valid_num(v):
    return re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", v) is not None and math.isfinite(float(v))

def oracle(header, rows, cfg):
    n = len(header); errs = Counter(); groups = {}; bad = 0
    seen = {h: set() for h in header}; keys = set()
    kc = [j for j, h in enumerate(header) if cfg[h]["key"]]
    g = next((j for j, h in enumerate(header) if cfg[h]["group"]), None)
    for r in rows:
        e = [0]
        def add(code, col):
            e[0] += 1; errs[(code, col)] += 1
        if len(r) != n:
            add("ragged", "")
        else:
            for j, h in enumerate(header):
                c = cfg[h]; v = r[j]
                if v.strip() == "":
                    if c["required"] or c["key"]: add("required", h)
                    continue
                t = c["type"]
                if (t == "integer" and not valid_int(v)) or (t == "number" and not valid_num(v)):
                    add("type", h); continue
                if t != "string":
                    x = float(v)
                    if (c["min"] is not None and x < c["min"]) or (c["max"] is not None and x > c["max"]): add("range", h)
                if c["unique"]:
                    if v in seen[h]: add("unique", h)
                    else: seen[h].add(v)
            if kc and all(r[j].strip() for j in kc):
                kk = tuple(r[j] for j in kc)
                if kk in keys: add("duplicate_key", "")
                else: keys.add(kk)
        if e[0]: bad += 1
        if g is not None:
            gv = ((r[g] or "(empty)") if g < len(r) else "(missing)")
            s = groups.setdefault(gv, [0, 0, 0]); s[0] += 1; s[1] += 1 if e[0] else 0; s[2] += e[0]
    return errs, groups, bad

def mk_cfg(header, over=None):
    cfg = {h: dict(type="number", required=True, min=None, max=None, unique=False, key=False, group=False) for h in header}
    cfg["id"].update(type="integer", key=True)
    cfg["variety"].update(type="integer", min=1, max=3, group=True)
    cfg["area"].update(min=10, max=22)
    for (h, f), v in (over or {}).items(): cfg[h][f] = v
    return cfg

def to_csv(rows):
    b = io.StringIO(); csv.writer(b).writerows(rows); return b.getvalue()  # CRLF line endings

def corrupt(rows, copies):
    out = []
    for c in range(copies):
        for i, r in enumerate(rows):
            r = list(r); r[0] = str(c * len(rows) + i + 1)
            if i % 17 == 3: r[1] = "NaN"
            if i % 23 == 5: r[2] = "1e999"
            if i % 29 == 7: r[7] = ""
            if i % 37 == 13: r[8] = "9"
            if i % 41 == 17 and out: r[0] = out[-1][0]
            if i % 31 == 11: r = r[:-1]
            out.append(r)
    return out

def ref_diff(h1, r1, h2, r2, key="id"):
    a = {r[h1.index(key)]: r for r in r1}; b = {r[h2.index(key)]: r for r in r2}
    common = [c for c in h1 if c in h2]; changed = {}
    for k in set(a) & set(b):
        f = [c for c in common if a[k][h1.index(c)] != b[k][h2.index(c)]]
        if f: changed[k] = ",".join(f)
    items = {("added", k, "") for k in set(b) - set(a)} | {("removed", k, "") for k in set(a) - set(b)} | {("changed", k, f) for k, f in changed.items()}
    return items, len(set(b) - set(a)), len(set(a) - set(b)), len(changed), len(set(a) & set(b)) - len(changed)

def chain_hash(v):
    pl = [v["parent"], v["label"], v["created"], [[c["name"], c["type"], c["required"], c["min"], c["max"], c["unique"], c["key"], c["group"]] for c in v["columns"]], v["rows"]]
    return hashlib.sha256(json.dumps(pl, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()

# ---------- browser helpers ----------
def new_page(br, size=(1100, 800)):
    ctx = br.new_context(accept_downloads=True, viewport={"width": size[0], "height": size[1]})
    bad = []; errs = []
    ctx.on("request", lambda r: bad.append(r.url) if r.url.split(":", 1)[0] not in ("file", "blob") else None)
    ctx.route(re.compile(r"^(?!file:|blob:)"), lambda route: route.abort())
    p = ctx.new_page(); p.on("pageerror", lambda e: errs.append(str(e)))
    p.goto(URL)
    return ctx, p, bad, errs

def seq(p): return p.eval_on_selector("#summary", "e=>+e.dataset.seq||0")
def wait_seq(p, b): p.wait_for_function("b=>(+document.getElementById('summary').dataset.seq||0)>b", arg=b, timeout=20000)
def load_text(p, t):
    b = seq(p); p.fill("#paste", t); p.click("#parse"); wait_seq(p, b)
def validate(p):
    b = seq(p); p.click("#validate"); wait_seq(p, b)
def q(i, f): return f'[data-i="{i}"][data-f="{f}"]'
def set_schema(p, header, cfg):
    for i, h in enumerate(header):
        c = cfg[h]
        p.select_option(q(i, "type"), c["type"])
        for f in ("required", "unique", "key", "group"): p.set_checked(q(i, f), c[f])
        for f in ("min", "max"): p.fill(q(i, f), "" if c[f] is None else str(c[f]))
def read_quality(p):
    s = p.eval_on_selector("#summary", "e=>({...e.dataset})")
    iss = p.eval_on_selector_all("#issues tbody tr[data-code]", "els=>els.map(e=>[e.dataset.code,e.dataset.col,+e.dataset.count])")
    grp = p.eval_on_selector_all("#groups tbody tr[data-group]", "els=>els.map(e=>[e.dataset.group,+e.dataset.rows,+e.dataset.bad,+e.dataset.errors])")
    return dict(rows=int(s.get("rows", -1)), errors=int(s.get("errors", -1)), bad=int(s.get("badrows", -1)), state=s["state"],
                issues={(a, b): c for a, b, c in iss}, groups={a: [r, bd, e] for a, r, bd, e in grp})
def quality_matches(p, header, rows, cfg, label):
    errs, groups, bad = oracle(header, rows, cfg); ui = read_quality(p); tot = sum(errs.values())
    ok = ui["rows"] == len(rows) and ui["errors"] == tot and ui["bad"] == bad and ui["issues"] == dict(errs) and ui["groups"] == groups
    check(label, ok, f"ui errors={ui['errors']} oracle={tot} badrows={bad} kinds={len(errs)}")
    return tot
def compare(p, a, b):
    p.select_option("#from", str(a)); p.select_option("#to", str(b)); p.click("#diff")
    s = p.eval_on_selector("#diffsum", "e=>({...e.dataset})")
    it = p.eval_on_selector_all("#difftbl tbody tr", "els=>els.map(e=>[e.dataset.kind,e.dataset.key,e.dataset.fields||''])")
    return s, {tuple(x) for x in it}
def status(p): return p.eval_on_selector("#status", "e=>[e.dataset.kind,e.textContent]")

def main():
    bp = os.environ.get("BROWSER_PATH")
    if not bp: print("BROWSER_PATH is not set"); return 2
    sp = HERE / "seeds.csv"
    if not sp.is_file(): print("seeds.csv missing beside verify.py"); return 2
    t0 = time.time()
    raw = list(csv.reader(io.StringIO(sp.read_text("utf-8"), newline="")))
    body = raw[1:]
    check("fixture: seeds.csv has expected header, 210 rows, 70 per class",
          raw[0] == EXPECTED_H and len(body) == 210 and Counter(r[7] for r in body) == {"1": 70, "2": 70, "3": 70})
    header = ["id"] + raw[0]; rows = [[str(i + 1)] + r for i, r in enumerate(body)]
    cfg = mk_cfg(header); clean = to_csv([header] + rows)
    allbad = []; allerr = []
    exported = None
    with sync_playwright() as pw:
        args = ["--no-sandbox"] if hasattr(os, "geteuid") and os.geteuid() == 0 else []
        br = pw.chromium.launch(executable_path=bp, headless=True, args=args)
        try:
            ctx, P, bad, errs = new_page(br); allbad.append(bad); allerr.append(errs)
            with step("import via file input + schema edit"):
                b = seq(P)
                P.set_input_files("#file", files=[{"name": "seeds_id.csv", "mimeType": "text/csv", "buffer": clean.encode()}]); wait_seq(P, b)
                check("file import parsed 210 rows (CRLF input)", read_quality(P)["rows"] == 210)
                set_schema(P, header, cfg); check("schema edit marks results stale", read_quality(P)["state"] == "stale")
                validate(P); quality_matches(P, header, rows, cfg, "clean Seeds: zero errors, per-class groups 70/0/0")
            with step("grouped quality vs oracle (range + unique rules)"):
                c2 = mk_cfg(header, {("area", "max"): 15, ("variety", "unique"): True})
                set_schema(P, header, c2); validate(P)
                tot = quality_matches(P, header, rows, c2, "tight range + unique: issues & per-group counts match oracle")
                check("oracle case is non-trivial", tot > 100, f"expected errors={tot}")
                check("snapshot disabled while invalid", P.is_disabled("#snap"))
                set_schema(P, header, cfg); validate(P); check("repair schema -> valid again", read_quality(P)["errors"] == 0 and not P.is_disabled("#snap"))
            with step("stale-work protection"):
                b = seq(P)
                P.evaluate("()=>{document.getElementById('validate').click();document.getElementById('cancel').click()}")
                P.wait_for_timeout(200)
                check("cancelled validation is discarded", read_quality(P)["state"] == "cancelled" and seq(P) == b)
                validate(P)
            with step("bad data rejection and repair"):
                bt = to_csv([header] + corrupt(rows, 1)); crow = corrupt(rows, 1)
                load_text(P, bt)
                tot = quality_matches(P, header, crow, cfg, "corrupted rows: grouped issues/groups match oracle")
                ui = read_quality(P)
                check("all corruption kinds reported", {k[0] for k in ui["issues"]} >= {"ragged", "type", "required", "range", "duplicate_key"})
                src = P.inner_text('#issues tr[data-code="type"][data-col="area"] td:last-child')
                check("source reference points at row 4 / line 5", "row 4 (line 5)" in src, src[:80])
                check("snapshot refused for invalid data", P.is_disabled("#snap"))
                for nm, txt in (("unterminated quote", 'id,area\r\n1,"5\r\n2,3\r\n'), ("duplicate headers", "a,a\n1,2\n"), ("stray quote", 'id,area\n1,5"x\n'), ("text after quote", 'id,area\n1,"5"x\n')):
                    load_text(P, txt); st = status(P)
                    check(f"malformed input rejected: {nm}", read_quality(P)["state"] == "failed" and st[0] == "err" and P.is_disabled("#snap") and P.is_disabled("#validate"))
                load_text(P, clean); check("repair after rejection: valid again, schema kept", read_quality(P)["errors"] == 0 and not P.is_disabled("#snap"))
            with step("oversize file refused"):
                big = b"a,b\n" + b"1,2\n" * 600000
                P.set_input_files("#file", files=[{"name": "big.csv", "mimeType": "text/csv", "buffer": big}])
                from playwright.sync_api import expect; expect(P.locator('#status')).to_contain_text('larger than', timeout=10000)
                check("oversize file refused, prior state intact", read_quality(P)["rows"] == 210)
            with step("versions, diff, schema mismatch"):
                P.fill("#label", "base"); P.click("#snap")
                v2 = [r[:] for r in rows if r[0] not in ("3", "50")]
                for r in v2:
                    if r[0] == "10": r[1] = "11.11"
                    if r[0] == "20": r[8] = "2" if r[8] == "1" else "1"
                    if r[0] == "30": r[2] = "13.5"; r[7] = "5.5"
                v2 += [["211"] + rows[0][1:], ["212"] + rows[1][1:]]
                load_text(P, to_csv([header] + v2)); P.fill("#label", "edit"); P.click("#snap")
                check("two versions kept", P.locator("#versions li").count() == 2)
                s, got = compare(P, 1, 2); exp, a, r_, c, same = ref_diff(header, rows, header, v2)
                check("v1->v2 diff matches independent reference", s.get("kind") == "ok" and got == exp and (int(s["added"]), int(s["removed"]), int(s["changed"]), int(s["same"])) == (a, r_, c, same), f"+{a} -{r_} ~{c} ={same}")
                h3 = [h for h in header if h != "groove"]; i3 = [header.index(h) for h in h3]
                v3 = [[r[i] for i in i3] for r in v2]
                load_text(P, to_csv([h3] + v3)); P.fill("#label", "no key"); P.click("#snap")
                s, got = compare(P, 2, 3); check("diff refused when key columns differ", s.get("kind") == "err" and not got)
                P.set_checked(q(0, "key"), True); validate(P); P.fill("#label", "keyed"); P.click("#snap")
                s, got = compare(P, 2, 4); exp, a, r_, c, same = ref_diff(header, v2, h3, v3)
                check("schema-mismatch diff: dropped column reported, rows equal", s.get("kind") == "ok" and s["removedcols"] == "groove" and got == exp == set() and int(s["same"]) == same)
                P.click('#versions li[data-n="2"] button')
                check("inspect shows recomputed hash match", "matches" in P.inner_text("#inspect"))
            with step("export bytes + independent chain check"):
                with P.expect_download() as d: P.click("#export")
                exported = Path(d.value.path()).read_bytes()
                o = json.loads(exported); vs = o["versions"]
                ok = o["format"] == "rowbook/1" and len(vs) == 4 and all(v["hash"] == chain_hash(v) for v in vs) and vs[0]["parent"] is None and all(vs[i]["parent"] == vs[i - 1]["hash"] for i in range(1, 4))
                check("export: 4 versions, hashes and parents verified by hashlib", ok)
                check("export rows equal source data", vs[0]["rows"] == rows and vs[1]["rows"] == v2)
                check("sha256 in page equals hashlib", P.evaluate("s=>Rowbook.sha256(s)", "abc" * 40 + "é") == hashlib.sha256(("abc" * 40 + "é").encode()).hexdigest())
            with step("keyboard, labels, narrow viewport"):
                unnamed = P.evaluate("""()=>[...document.querySelectorAll('input,select,textarea,button')].filter(e=>!e.hidden).filter(e=>{
                  const n=(e.getAttribute('aria-label')||'').trim()||[...(e.labels||[])].map(l=>l.textContent).join('').trim()||(e.tagName==='BUTTON'?e.textContent.trim():'');return !n}).length""")
                check("all controls have accessible names", unnamed == 0, f"unnamed={unnamed}")
                b = seq(P); P.fill("#paste", clean); P.focus("#paste"); P.keyboard.press("Control+Enter"); wait_seq(P, b)
                check("Ctrl+Enter parses", read_quality(P)["rows"] == 210)
                P.set_checked(q(1, "unique"), True); b = seq(P); P.focus("#validate"); P.keyboard.press("Enter"); wait_seq(P, b)
                check("Enter on Validate runs validation", read_quality(P)["state"] == "validated")
                P.focus(q(0, "unique")); P.keyboard.press("Space")
                check("Space toggles a checkbox", P.is_checked(q(0, "unique")))
                P.focus("#parse"); P.keyboard.press("Tab")
                fo = P.evaluate("()=>{const e=document.activeElement,s=getComputedStyle(e);return [e.tagName,s.outlineStyle,s.outlineWidth]}")
                check("Tab moves focus with visible outline", fo[0] != "BODY" and fo[1] != "none" and fo[2] != "0px", str(fo))
                P.set_viewport_size({"width": 360, "height": 740})
                ov = P.evaluate("()=>document.documentElement.scrollWidth-document.documentElement.clientWidth")
                bx = [P.locator(s).bounding_box() for s in ("#parse", "#validate", "#snap", "#export")]
                check("360px viewport: no page overflow, buttons inside viewport", ov <= 1 and all(x and x["x"] >= 0 and x["x"] + x["width"] <= 360 for x in bx), f"overflow={ov}")
            ctx.close()
            # malicious names/groups
            ctx, M, bad, errs = new_page(br); allbad.append(bad); allerr.append(errs)
            with step("hostile text rendering"):
                h = '<img src=x onerror=window.__pwn=1>'
                load_text(M, f'id,"{h}",g\n1,5,"<script>window.__pwn=2</script>"\n2,x,"<b>b</b>"\n3,7,"<b>b</b>"\n')
                M.select_option(q(1, "type"), "integer"); M.set_checked(q(2, "group"), True); M.set_checked(q(0, "key"), True); validate(M)
                gs = M.eval_on_selector_all("#groups tbody td:first-child", "els=>els.map(e=>e.textContent)")
                cs = M.eval_on_selector_all("#issues tbody td:nth-child(2)", "els=>els.map(e=>e.textContent)")
                check("hostile names rendered as text only", M.evaluate("()=>window.__pwn===undefined&&document.querySelectorAll('main img,main script,main b').length===0")
                      and "<b>b</b>" in gs and "<script>window.__pwn=2</script>" in gs and h in cs, str(gs))
            ctx.close()
            # restore + tamper
            with step("restore, tamper refusal, recovery"):
                ctx, F, bad, errs = new_page(br); allbad.append(bad); allerr.append(errs)
                def restore_bytes(p, data):
                    p.evaluate("""() => {
                        const el = document.querySelector('#status');
                        window.__restoreDone = new Promise((resolve) => {
                            let timer = null;
                            const obs = new MutationObserver(() => {
                                const t = el.textContent || '';
                                if (t.includes('Restored') || t.includes('refused')) {
                                    clearTimeout(timer);
                                    obs.disconnect();
                                    resolve(true);
                                }
                            });
                            obs.observe(el, {childList: true, characterData: true, subtree: true, attributes: true});
                            timer = setTimeout(() => { obs.disconnect(); resolve(false); }, 10000);
                        });
                    }""")
                    with p.expect_file_chooser() as fc:
                        p.click('#restoreBtn')
                    fc.value.set_files({
                        "name": "h.json",
                        "mimeType": "application/json",
                        "buffer": data,
                    })
                    ok = p.evaluate("() => window.__restoreDone")
                    if not ok:
                        raise TimeoutError("No new #status update containing 'Restored' or 'refused' within 10s")
                    return status(p)
                o = json.loads(exported)
                def variant(f):
                    x = json.loads(exported); f(x); return json.dumps(x).encode()
                def edit_cell(x): x["versions"][1]["rows"][0][1] = "12.5"
                def edit_rehash_one(x): edit_cell(x); x["versions"][1]["hash"] = chain_hash(x["versions"][1])
                def extra_key(x): x["evil"] = 1
                def ragged(x): x["versions"][0]["rows"][0].append("z")
                for nm, data in (("edited cell", variant(edit_cell)), ("edited + one hash recomputed (chain break)", variant(edit_rehash_one)), ("extra key", variant(extra_key)), ("ragged row", variant(ragged)), ("truncated JSON", exported[:-50])):
                    st = restore_bytes(F, data)
                    check(f"tamper refused: {nm}", st[0] == "err" and "refused" in st[1] and F.locator("#versions li").count() == 0)
                def forge(x):
                    edit_cell(x)
                    for i, v in enumerate(x["versions"]):
                        v["parent"] = None if i == 0 else x["versions"][i - 1]["hash"]; v["hash"] = chain_hash(v)
                st = restore_bytes(F, variant(forge))
                check("fully re-hashed forgery is accepted (chain is not authentication)", st[0] == "ok" and F.locator("#versions li").count() == 4)
                st = restore_bytes(F, exported)
                check("genuine file restores after refusals", st[0] == "ok" and F.locator("#versions li").count() == 4)
                check("restored hashes equal exported", F.eval_on_selector_all("#versions li", "els=>els.map(e=>e.dataset.hash)") == [v["hash"] for v in o["versions"]])
                s, got = compare(F, 1, 2); exp = ref_diff(header, rows, header, v2)[0]
                check("restored diff matches reference", got == exp and s.get("kind") == "ok")
                F.click('#versions li[data-n="4"] button'); check("restored inspect shows hash match", "matches" in F.inner_text("#inspect"))
                load_text(F, clean); F.set_checked(q(0, "key"), True); validate(F)
                check("app usable after restore (import + validate)", read_quality(F)["errors"] == 0)
            ctx.close()
            # benchmark
            with step("benchmark"):
                ctx, B, bad, errs = new_page(br); allbad.append(bad); allerr.append(errs)
                load_text(B, clean); set_schema(B, header, cfg); validate(B)
                W, N = 5, 30
                cols = [dict(name=h, **cfg[h]) for h in header]
                print(f"bench: warmup={W} samples={N} per boundary; single machine, nothing extrapolated")
                for copies in (1, 10):
                    crow = corrupt(rows, copies); text = to_csv([header] + crow)
                    errs_, groups_, bad_ = oracle(header, crow, cfg); tot = sum(errs_.values())
                    load_text(B, text); quality_matches(B, header, crow, cfg, f"bench data x{copies} ({len(crow)} rows) UI result equals oracle")
                    js = """async ({text,cols,W,N})=>{const R=window.Rowbook,p=R.parse(text);
                      const tm=async(f,g)=>{const o=[],sg=new Set();for(let i=0;i<W+N;i++){const t=performance.now();const r=await f();const d=performance.now()-t;sg.add(g(r));if(i>=W)o.push(d)}return{o,sg:[...sg]}};
                      const a=await tm(()=>R.validate(p.rows,p.lines,cols),x=>x.errors+'/'+x.badRows);
                      const b=await tm(()=>R.parse(text),x=>x.rows.length+'/'+x.errors.length);
                      const c=await tm(()=>R.run(text,cols),x=>x.errors+'/'+x.badRows);
                      const s=document.getElementById('summary'),u=[],us=new Set();
                      for(let i=0;i<W+N;i++){const before=+s.dataset.seq,t=performance.now();
                        const w=new Promise(r=>{const mo=new MutationObserver(()=>{if(+s.dataset.seq>before){mo.disconnect();r()}});mo.observe(s,{attributes:true})});
                        document.getElementById('validate').click();await w;const d=performance.now()-t;us.add(s.dataset.errors+'/'+s.dataset.badrows);if(i>=W)u.push(d)}
                      return{a,b,c,u:{o:u,sg:[...us]}}}"""
                    res = B.evaluate(js, dict(text=text, cols=cols, W=W, N=N))
                    exp_sig = {"a": f"{tot}/{bad_}", "b": f"{len(crow)}/0", "c": f"{tot}/{bad_}", "u": f"{tot}/{bad_}"}
                    labels = {"a": "validate core (sync, rows already parsed)", "b": "parse core (sync)", "c": "pipeline parse+validate (async, yields, no DOM)", "u": "UI click->rendered result (validate+DOM render)"}
                    for k in "abcu":
                        o = sorted(res[k]["o"]); med = statistics.median(o); p95 = o[min(len(o) - 1, math.ceil(0.95 * len(o)) - 1)]
                        ok = res[k]["sg"] == [exp_sig[k]] and tot > 0 and len(o) == N and med > 0
                        check(f"bench x{copies} {labels[k]}: n={N} median={med:.2f}ms p95={p95:.2f}ms", ok, f"result signature {res[k]['sg']} expected {exp_sig[k]}")
            ctx.close()
        finally:
            br.close()
    check("no network/non-file requests", not any(allbad), str([u for b in allbad for u in b][:3]))
    check("no uncaught page errors", not any(allerr), str([u for b in allerr for u in b][:3]))
    el = time.time() - t0
    check("total runtime under 45s", el < 45, f"{el:.1f}s")
    print(f"{sum(R)}/{len(R)} checks passed")
    return 0 if all(R) else 1

if __name__ == "__main__":
    sys.exit(main())
