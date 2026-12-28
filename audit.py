#!/usr/bin/env python3
"""Maintainer audit: opens index.html offline in headless Chromium.
Usage: BROWSER_PATH=/path/to/chromium python3 audit.py
Writes nothing. Prints warnings for manual checks; exits 1 only on real blockers.
This is a heuristic smoke check, not a WCAG conformance test."""
import os
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

SEL = "button,input:not([type=hidden]),select,textarea,a[href],[role=button]"
NAME_JS = """(sel) => [...document.querySelectorAll(sel)]
 .filter(e => e.getClientRects().length && !e.disabled).map(e => {
  const t = s => (s || '').trim();
  let n = t(e.getAttribute('aria-label'));
  const ids = e.getAttribute('aria-labelledby');
  if (!n && ids) n = t(ids.split(/\\s+/).map(i => (document.getElementById(i) || {}).textContent || '').join(' '));
  if (!n && e.labels && e.labels.length) n = t([...e.labels].map(l => l.textContent).join(' '));
  if (!n) n = t(e.getAttribute('title'));
  const form = ['INPUT', 'SELECT', 'TEXTAREA'].includes(e.tagName);
  if (!n && !form) n = t(e.textContent);
  if (!n && e.tagName === 'INPUT' && /^(button|submit|reset)$/.test(e.type)) n = t(e.value);
  if (!n && e.type === 'image') n = t(e.alt);
  return [e.tagName.toLowerCase() + (e.id ? '#' + e.id : ''), n];
 })"""

fails, warns = [], []
exe = os.environ.get("BROWSER_PATH")
page_file = Path(__file__).resolve().parent / "index.html"
if not exe or not Path(exe).exists():
    sys.exit("BROWSER_PATH must point to a Chromium executable")
if not page_file.is_file():
    sys.exit("index.html not found next to audit.py")

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=exe, headless=True)
    ctx = browser.new_context(offline=True, viewport={"width": 1024, "height": 768})
    page = ctx.new_page()
    errors, remote = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and warns.append("console error: " + m.text[:120]))
    page.on("request", lambda r: r.url.startswith(("http:", "https:", "ws:", "wss:")) and remote.append(r.url))
    try:
        page.goto(page_file.as_uri())
    except Exception as e:
        fails.append("page failed to load: %s" % e)
    else:
        for e in errors:
            fails.append("uncaught exception: " + e[:160])
        if remote:
            warns.append("network requests attempted: %d (should be 0)" % len(remote))
        if not page.title().strip():
            fails.append("document has no title")
        if not page.evaluate("document.documentElement.lang"):
            warns.append("html lang attribute missing")
        if not page.evaluate("document.querySelector('main,[role=main]') !== null"):
            warns.append("no main landmark")
        csp = page.evaluate("[...document.querySelectorAll('meta[http-equiv]')].map(m => m.content).join(';')")
        if "unsafe-eval" in csp:
            warns.append("meta CSP allows unsafe-eval")
        controls = page.evaluate(NAME_JS, SEL)
        for tag, name in controls:
            if not name:
                warns.append("control without accessible name: " + tag)
        if page.evaluate("document.querySelectorAll('[aria-live],[role=status],[role=alert]').length") == 0:
            warns.append("no live status/alert region; verify results are announced")
        seen = set()
        for _ in range(min(len(controls) + 2, 60)):
            page.keyboard.press("Tab")
            d = page.evaluate("document.activeElement && document.activeElement !== document.body"
                              " ? document.activeElement.tagName + '#' + document.activeElement.id : ''")
            if d:
                seen.add(d)
        if controls and not seen:
            fails.append("no control reachable by Tab")
        elif len(seen) < len(controls):
            warns.append("Tab reached %d distinct of %d controls; check manually" % (len(seen), len(controls)))
        page.set_viewport_size({"width": 360, "height": 740})
        if page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1"):
            warns.append("horizontal overflow at 360px width")
    browser.close()

print("Manual checklist (misleading-output risks):")
for item in (
    "UI warnings are visibly distinct from rejection/violations",
    "checksums are not described as proof of authenticity",
    "no performance or capacity extrapolated from small samples",
    "old/historical results are not presented as current",
):
    print("  [ ]", item)
for w in warns:
    print("WARN:", w)
for f in fails:
    print("FAIL:", f)
print("audit: %d warning(s), %d blocker(s)" % (len(warns), len(fails)))
sys.exit(1 if fails else 0)
