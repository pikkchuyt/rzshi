"""Прогін сценаріїв ПР11 з eval/README.md — автоматично, на справжньому
процесі застосунку (uvicorn), бо частина сценаріїв — про перезапуск,
файли стану й журнал.

Запуск із папки pr11:

    python eval/run_scenarios.py                 # сценарії на підставному провайдері
    python eval/run_scenarios.py --only 17       # справжній провайдер (потрібен ключ і мережа)

Кожен сценарій: свої змінні середовища поверх .env → окремий журнал
`eval/results/logs/<n>.jsonl` і окремий стан `eval/results/state-<група>/`;
застосунок запускається на порту 8765, замовлення йдуть через HTTP (так
само, як зі сторінки), після — короткий підсумок із журналу.
Підсумки — `eval/results/scenarios.json` і `scenarios.md`.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import replay  # noqa: E402

RESULTS = HERE / "results"
LOGS = RESULTS / "logs"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"

COMMON = {"LLM_PROVIDER": "mock", "RATE_LIMIT_PER_MINUTE": "1000", "CACHE_ENABLED": "1",
          "MOCK_FAILURE_RATE": "0", "MOCK_FIRST_DELAY_MS": "300", "MOCK_DELAY_MS": "15",
          "BUDGET_DAILY_USD": "100", "LLM_BACKOFF_BASE": "0.2", "LLM_BACKOFF_MAX": "1"}


class App:
    def __init__(self, name: str, env: dict, state: str) -> None:
        self.name, self.env, self.state = name, env, state

    def __enter__(self):
        LOGS.mkdir(parents=True, exist_ok=True)
        st = RESULTS / f"state-{self.state}"
        st.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, **COMMON, **self.env,
               "LOG_FILE": str(LOGS / f"{self.name}.jsonl"),
               "CACHE_FILE": str(st / "cache.json"), "BUDGET_FILE": str(st / "budget.json")}
        self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT)],
                                     cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                urllib.request.urlopen(BASE + "/api/health", timeout=1)
                return self
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("застосунок не стартував")

    def __exit__(self, *exc):
        self.proc.terminate()
        self.proc.wait(10)


def run_orders(seq, fresh=False, concurrency=1, client="eval"):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(concurrency) as pool:
        return list(pool.map(lambda rid: replay.order(BASE, rid, client, fresh, 180), seq))


def log_of(name):
    path = LOGS / f"{name}.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.exists() else []


def analyze(name, section):
    out = subprocess.run([sys.executable, "eval/analyze.py", str(LOGS / f"{name}.jsonl"), "--section", section],
                         cwd=ROOT, capture_output=True, text=True)
    return out.stdout.strip()


def fresh_state(group):
    shutil.rmtree(RESULTS / f"state-{group}", ignore_errors=True)


def brief(rows):
    return [{k: r.get(k) for k in ("request_id", "status", "attempts", "cached", "cost", "cost_estimated",
                                    "provider", "fallback")} | {"error": (r.get("error") or {}).get("kind")
                                                                 if isinstance(r.get("error"), dict) else None}
            for r in rows]


SC = {}


def sc(no, title):
    def deco(fn):
        SC[str(no)] = (title, fn)
        return fn
    return deco


@sc(1, "Траса однієї чернетки")
def s1():
    fresh_state("1")
    with App("01", {}, "1"):
        req = urllib.request.Request(BASE + "/api/drafts", method="POST", data=json.dumps(
            {"request_id": "d02", "client": "op-1"}).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as resp:
            rid, draft = resp.headers["X-Request-ID"], json.loads(resp.read())
        time.sleep(2)
    trace = [r for r in log_of("01") if r.get("request_id") == rid]
    return {"x_request_id": rid, "draft_id": draft["draft_id"],
            "trace": [{k: r.get(k) for k in ("ts", "level", "event", "draft_id", "attempt", "provider", "status",
                                             "duration_s", "first_token_s", "tokens_in", "tokens_out", "cost_usd",
                                             "cache_key") if r.get(k) is not None} for r in trace]}


@sc(2, "Чернетка з трьома спробами")
def s2():
    fresh_state("2")
    with App("02", {"MOCK_FAILURE_RATE": "0.6", "MOCK_FAILURE_KIND": "mid_stream", "CACHE_ENABLED": "0"}, "2"):
        rows = run_orders(["d01", "d02", "d03", "d04", "d05", "d06", "d07", "d08"] * 2)
    logs = log_of("02")
    three = [r for r in logs if r.get("event") == "llm.request" and r.get("attempts") == 3 and r.get("status") == "ok"]
    trace = []
    if three:
        d = three[0]["draft_id"]
        trace = [{k: r.get(k) for k in ("level", "event", "attempt", "status", "kind", "partial_chars", "duration_s",
                                        "cost_usd", "cost_estimated", "will_retry") if r.get(k) is not None}
                 for r in logs if r.get("draft_id") == d and r.get("event", "").startswith(("llm.", "draft."))]
    return {"orders": brief(rows), "drafts_with_3_attempts_ok": len(three), "trace": trace}


@sc(3, "Секрети й особисті дані в журналі")
def s3():
    raw = "\n".join((LOGS / f).read_text(encoding="utf-8") for f in os.listdir(LOGS) if f.endswith(".jsonl"))
    samples = json.loads((ROOT / "samples" / "requests.json").read_text(encoding="utf-8"))
    probes = {"AIza": "AIza", "ключ із .env": os.getenv("LLM_API_KEY") or None}
    for s in samples:
        probes[f"імʼя {s['id']}"] = s["customer"].split()[-1]
        probes[f"текст {s['id']}"] = s["text"][:25]
        for fact in s["facts"][:1]:
            probes[f"факт {s['id']}"] = fact[:25]
    import re
    for s in samples:
        for num in re.findall(r"\b\d{5}\b", " ".join(s["facts"]))[:1]:
            probes[f"номер {s['id']}"] = num
    found = {k: v for k, v in probes.items() if v and v in raw}
    return {"checked": len(probes), "found": found, "log_lines": raw.count("\n")}


@sc(4, "Збої в журналі")
def s4():
    fresh_state("4")
    with App("04", {"MOCK_FAILURE_RATE": "0.5", "MOCK_FAILURE_KIND": "unavailable", "CACHE_ENABLED": "0"}, "4"):
        rows = run_orders(["d0%d" % (i % 8 + 1) for i in range(15)])
    with App("04", {"MOCK_FAILURE_RATE": "1", "MOCK_FAILURE_KIND": "auth", "CACHE_ENABLED": "0"}, "4"):
        rows += run_orders(["d01", "d02"])
    return {"orders": brief(rows), "analyze_failed": analyze("04", "failed")}


@sc(5, "Повільні")
def s5():
    fresh_state("5")
    with App("05", {"CACHE_ENABLED": "0"}, "5"):
        run_orders(["d01", "d02", "d03", "d04", "d05", "d06"], fresh=True)
    with App("05", {"CACHE_ENABLED": "0", "MOCK_FIRST_DELAY_MS": "3000"}, "5"):
        run_orders(["d07", "d08"], fresh=True)
    return {"analyze_slow": analyze("05", "slow")}


@sc(6, "Черга одночасності")
def s6():
    fresh_state("6")
    with App("06", {"LLM_MAX_CONCURRENT": "1", "MOCK_DELAY_MS": "40"}, "6"):
        run_orders(["d01", "d02", "d03", "d04", "d05", "d06"], fresh=True, concurrency=3)
    att = [r for r in log_of("06") if r.get("event") == "llm.attempt"]
    return {"queue_wait_s": [r.get("queue_wait_s") for r in att], "duration_s": [r.get("duration_s") for r in att]}


@sc("7-8", "Без кешу і з кешем на одному потоці (seed 1, 20 замовлень)")
def s78():
    out = {}
    for label, enabled in (("nocache", "0"), ("cache", "1")):
        fresh_state(f"78{label}")
        with App(f"07-08-{label}", {"CACHE_ENABLED": enabled}, f"78{label}"):
            seq = replay.make_sequence([f"d0{i}" for i in range(1, 9)], 20, 1, 0.5)
            t0 = time.perf_counter()
            rows = run_orders(seq)
            summary = replay.summarize(rows)
            summary["wall_total"] = round(time.perf_counter() - t0, 2)
            (HERE / f"replay-{label}.json").write_text(json.dumps({"rows": rows, "summary": summary},
                                                                  ensure_ascii=False, indent=1), encoding="utf-8")
        out[label] = summary
    out["analyze_cache"] = analyze("07-08-cache", "cache")
    return out


@sc(9, "Пʼять одночасно з кешем")
def s9():
    fresh_state("9")
    with App("09", {"MOCK_DELAY_MS": "30"}, "9"):
        rows = run_orders(["d03"] * 5, concurrency=5)
    return {"orders": brief(rows), "provider_attempts": sum(r.get("attempts") or 0 for r in rows)}


@sc(10, "«Повторити» обходить кеш")
def s10():
    fresh_state("10")
    with App("10", {}, "10"):
        a = run_orders(["d04"])
        b = run_orders(["d04"], fresh=True)
        c = run_orders(["d04"])
    ev = [r.get("event") for r in log_of("10") if str(r.get("event", "")).startswith("cache.")]
    return {"first": brief(a), "repeat_fresh": brief(b), "again_normal": brief(c), "cache_events": ev}


@sc(11, "Нова версія prompt")
def s11():
    fresh_state("11")
    with App("11", {"DRAFTS_PROMPT": "drafts-v1"}, "11"):
        first = run_orders(["d05"])
        again = run_orders(["d05"])          # та сама версія — з кешу
    with App("11", {"DRAFTS_PROMPT": "drafts-v2"}, "11"):
        rows = run_orders(["d05"])           # інша інструкція — інший ключ, промах
    versions = sorted({r.get("prompt_version") for r in log_of("11") if r.get("prompt_version")})
    return {"v1_first": brief(first), "v1_again": brief(again), "v2_order": brief(rows),
            "prompt_versions_in_log": versions}


@sc(12, "Термін життя кешу")
def s12():
    fresh_state("12")
    with App("12", {"CACHE_TTL_SECONDS": "5"}, "12"):
        a = run_orders(["d06"])
        b = run_orders(["d06"])
        time.sleep(6)
        c = run_orders(["d06"])
    return {"first": brief(a), "within_ttl": brief(b), "after_ttl": brief(c)}


@sc("13-15", "Бюджет: попередження, вичерпання, перезапуск")
def s1315():
    fresh_state("13")
    env = {"BUDGET_DAILY_USD": "0.003", "BUDGET_WARN_AT": "0.8"}
    usage = []
    with App("13-15", env, "13"):
        rows = []
        for rid in ["d01", "d02", "d03", "d04", "d05", "d06", "d07"]:
            rows += run_orders([rid])
            with urllib.request.urlopen(BASE + "/api/usage") as r:
                usage.append(json.loads(r.read())["budget"])
        hit = run_orders(["d01"])  # уже в кеші — чи працює при вичерпаному бюджеті
    with App("13-15", env, "13"):
        after = run_orders(["d08"])
        with urllib.request.urlopen(BASE + "/api/usage") as r:
            restarted = json.loads(r.read())["budget"]
    warn = [r for r in log_of("13-15") if r.get("event") in ("budget.warning", "budget.exceeded")]
    return {"orders": brief(rows), "usage_after_each": [{k: u[k] for k in ("spent", "remaining", "warning",
                                                                          "exceeded")} for u in usage],
            "cache_hit_when_exhausted": brief(hit), "after_restart_order": brief(after),
            "after_restart_budget": restarted, "error_message": (rows[-1].get("error") or {}).get("message"),
            "budget_log": [{k: r.get(k) for k in ("level", "event", "spent_usd", "limit_usd")} for r in warn]}


@sc(16, "Два одночасні на залишок")
def s16():
    fresh_state("16")
    with App("16", {"BUDGET_DAILY_USD": "0.0011"}, "16"):
        first = run_orders(["d01"], fresh=True)
        rows = run_orders(["d02", "d03"], fresh=True, concurrency=2)
        with urllib.request.urlopen(BASE + "/api/usage") as r:
            b = json.loads(r.read())["budget"]
    return {"first": brief(first), "concurrent": brief(rows), "budget": b}


@sc(17, "Справжній провайдер (10 замовлень, fresh)")
def s17():
    fresh_state("17")
    env = {"LLM_PROVIDER": "openai", "CACHE_ENABLED": "1", "BUDGET_DAILY_USD": "1", "LLM_MAX_CONCURRENT": "1"}
    with App("17", env, "17"):
        rows = []
        for rid in [f"d0{i}" for i in range(1, 9)] + ["d01", "d02"]:
            rows += run_orders([rid], fresh=True)
            time.sleep(4)
    att = [r for r in log_of("17") if r.get("event") == "llm.attempt"]
    return {"orders": brief(rows), "attempts": [{k: r.get(k) for k in (
        "model", "status", "kind", "tokens_in", "tokens_out", "tokens_cached", "cost_usd", "cost_estimated",
        "first_token_s", "duration_s")} for r in att], "analyze_spend": analyze("17", "spend"),
        "analyze_slow": analyze("17", "slow")}


@sc(18, "Вартість без usage")
def s18():
    fresh_state("18")
    with App("18", {"MOCK_FAILURE_RATE": "1", "MOCK_FAILURE_KIND": "mid_stream", "LLM_MAX_ATTEMPTS": "1",
                    "CACHE_ENABLED": "0"}, "18"):
        rows = run_orders(["d01"])
        with urllib.request.urlopen(BASE + "/api/usage") as r:
            b = json.loads(r.read())["budget"]
    att = [r for r in log_of("18") if r.get("event") == "llm.attempt"]
    return {"orders": brief(rows), "attempt_log": [{k: r.get(k) for k in (
        "status", "kind", "partial_chars", "cost_usd", "cost_estimated")} for r in att], "budget_spent": b["spent"]}


@sc(19, "Журнал за день")
def s19():
    all_lines = []
    for f in sorted(os.listdir(LOGS)):
        if f.endswith(".jsonl") and f != "day.jsonl":
            all_lines += (LOGS / f).read_text(encoding="utf-8").splitlines()
    (LOGS / "day.jsonl").write_text("\n".join(all_lines) + "\n", encoding="utf-8")
    return {"analyze_all": subprocess.run([sys.executable, "eval/analyze.py", str(LOGS / "day.jsonl")], cwd=ROOT,
                                          capture_output=True, text=True).stdout}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="номери через кому, напр. 1,7-8,17")
    args = ap.parse_args()
    only = args.only.split(",") if args.only else [k for k in SC if k != "17"]
    path = RESULTS / "scenarios.json"
    results = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for key in only:
        title, fn = SC[key]
        print(f"--- {key}. {title}", flush=True)
        res = fn()
        print(json.dumps(res, ensure_ascii=False)[:600], flush=True)
        results[key] = {"title": title, "result": res}
    RESULTS.mkdir(exist_ok=True)
    path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    md = ["# Сценарії ПР11 — автоматичний прогін", ""]
    for key in SC:
        if key in results:
            md += [f"## {key}. {results[key]['title']}", "", "```json",
                   json.dumps(results[key]["result"], ensure_ascii=False, indent=1)[:6000], "```", ""]
    (RESULTS / "scenarios.md").write_text("\n".join(md), encoding="utf-8")


if __name__ == "__main__":
    main()
