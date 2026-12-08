"""Знімки станів інтерфейсу для docs/ui-states.md (Playwright). Потрібні два сервери —
див. docs/ui-states.md, «Як відтворити». CHROME=<шлях> — свій браузер замість вбудованого."""
import json, sys
from playwright.sync_api import sync_playwright
cases = {c["id"]: c for c in json.load(open("eval/cases.json"))}
OUT = "docs/screens/"
with sync_playwright() as p:
    b = p.chromium.launch(**({"executable_path": __import__("os").environ["CHROME"]} if __import__("os").environ.get("CHROME") else {}))
    pg = b.new_page(viewport={"width": 1100, "height": 900})
    errs = []
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.goto("http://localhost:8765/")
    pg.wait_for_timeout(500)
    pg.screenshot(path=OUT + "01-empty.png", full_page=True)
    pg.click("#submit"); pg.wait_for_timeout(300)
    pg.screenshot(path=OUT + "02-validation.png", full_page=True)
    pg.fill("#text", cases["n01"]["input"]["text"])
    pg.click("#submit"); pg.wait_for_timeout(700)
    pg.screenshot(path=OUT + "03-progress.png", full_page=True)
    pg.wait_for_selector("#result:not([hidden])", timeout=15000); pg.wait_for_timeout(300)
    pg.screenshot(path=OUT + "04-result-ok.png", full_page=True)
    url = pg.url
    pg.reload(); pg.wait_for_selector("#result:not([hidden])", timeout=15000)
    pg.click("#new")
    pg.fill("#text", cases["e01"]["input"]["text"]); pg.click("#submit")
    pg.wait_for_selector("#result:not([hidden])", timeout=15000); pg.wait_for_timeout(300)
    pg.screenshot(path=OUT + "05-exceeds.png", full_page=True)
    inp = pg.locator('#stations tbody tr[data-n="2"] input[data-key="fore_mm"]')
    inp.fill("1205"); pg.click("#save-edit"); pg.wait_for_timeout(800)
    pg.screenshot(path=OUT + "06-edited.png", full_page=True)
    pg.click("#confirm"); pg.wait_for_timeout(800)
    pg.screenshot(path=OUT + "07-confirmed.png", full_page=True)
    pg.click("#new")
    pg.fill("#text", cases["e02"]["input"]["text"]); pg.click("#submit")
    pg.wait_for_selector("#result:not([hidden])", timeout=15000); pg.wait_for_timeout(300)
    pg.screenshot(path=OUT + "08-insufficient.png", full_page=True)
    pg2 = b.new_page(viewport={"width": 1100, "height": 900})
    pg2.goto("http://localhost:8766/")
    pg2.fill("#text", cases["n01"]["input"]["text"]); pg2.click("#submit")
    pg2.wait_for_selector("#error:not([hidden])", timeout=20000); pg2.wait_for_timeout(300)
    pg2.screenshot(path=OUT + "09-error.png", full_page=True)
    print("console errors:", errs)
    b.close()
