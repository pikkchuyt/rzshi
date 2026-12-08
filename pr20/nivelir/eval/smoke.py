"""Димова перевірка розгорнутої версії.

    python -m eval.smoke https://nivelir.onrender.com --token <код доступу> [--cases n01,e01]

Кроки: health і версія; відмова без доступу; основний сценарій через API на
справжній моделі (кілька прикладів набору з перевірками); контрольована
помилка на некоректному вході; сторінка інтерфейсу. Код виходу 0 — усе пройшло.
Лише стандартна бібліотека — можна запускати будь-де.
"""

import argparse
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request

from eval.checks import run_checks


class Client:
    def __init__(self, base: str, token: str | None):
        self.base = base.rstrip("/")
        self.token = token
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method, path, body=None, auth=True):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        if auth and self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with self.opener.open(req, timeout=60) as r:
                raw = r.read().decode()
                return r.status, (json.loads(raw) if raw.startswith(("{", "[")) else raw), dict(r.headers)
        except urllib.error.HTTPError as e:
            raw = e.read().decode()
            return e.code, (json.loads(raw) if raw.startswith("{") else raw), dict(e.headers)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--token", default=None)
    ap.add_argument("--cases", default="n01,e01,e02")
    args = ap.parse_args()
    c = Client(args.base, args.token)
    ok = True

    def step(name, cond, info=""):
        nonlocal ok
        ok &= bool(cond)
        print(f"[{'OK' if cond else '!!'}] {name} {info}")

    st, h, _ = c.call("GET", "/api/health", auth=False)
    step("health", st == 200 and h.get("status") in ("ok", "degraded"),
         f"версія {h.get('version')} модель {h.get('model')} режим {h.get('mode')} шаблони {h.get('extra', {}).get('prompt_versions')}")
    step("ключа немає в health", "api_key" not in json.dumps(h).lower())
    if args.token:
        st, body, _ = c.call("POST", "/api/runs", {"text": "ст.1 з 1532 п 0841"}, auth=False)
        step("відмова без доступу", st == 401 and body["error"]["kind"] == "forbidden", f"HTTP {st}")
    st, body, _ = c.call("POST", "/api/runs", {"text": ""})
    step("контрольована помилка на порожньому вході", st == 422 and body["error"]["kind"] == "validation", f"HTTP {st}")
    cases = {x["id"]: x for x in json.load(open("eval/cases.json", encoding="utf-8"))}
    for cid in args.cases.split(","):
        case = cases[cid]
        st, run, _ = c.call("POST", "/api/runs", {"text": case["input"]["text"], "params": case["input"].get("params", {})})
        if st != 202:
            step(f"сценарій {cid}", False, f"HTTP {st} {run}")
            continue
        end = time.time() + 90
        while time.time() < end and run["status"] in ("queued", "running"):
            time.sleep(1)
            _, run, _ = c.call("GET", f"/api/runs/{run['id']}")
        out = {"result": run.get("result"), "provenance": run.get("provenance"), "ocr_text": run.get("ocr_text"),
               "error": run.get("error"), "input_text": case["input"]["text"]}
        bad = [x for x in run_checks(case, out) if not x["ok"]]
        prov = run.get("provenance") or {}
        step(f"сценарій {cid}", not bad, f"{run['status']} · {prov.get('provider')} {prov.get('model')} · {bad or ''}")
    st, page, _ = c.call("GET", "/", auth=False)
    step("сторінка інтерфейсу", st == 200 and "Нівелір-помічник" in str(page))
    print("УСЕ ПРОЙШЛО" if ok else "Є ПРОВАЛИ")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
