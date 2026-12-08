"""Порівняння workflow з агентом ПР8 і окремі перевірки.

Запуск із папки pr9 (потрібен ключ):

    python eval/run_eval.py compare --label base --repeats 3     # 20 звернень × 3 × (workflow, агент)
    python eval/run_eval.py check restart                        # пауза → «перезапуск» (інший процес) → підтвердження
    python eval/run_eval.py check repeat                         # те саме звернення двічі + подвійне підтвердження
    WORKFLOW_TOKEN_BUDGET=600 python eval/run_eval.py check limits
    SHOP_FAILURE_RATE=0.3 python eval/run_eval.py compare --label failures --repeats 1
    python eval/run_eval.py report base failures                 # → eval/results/report.md

Перед кожним прогоном дані магазину повертаються до початку
(`service.reset()`), крім звернень із полем `after` (r16 іде після
підтвердженого r01). Оператора в workflow імітує скрипт: дію, що чекає
підтвердження, він ПІДТВЕРДЖУЄ — так видно, що саме було б виконано.
Для агента підтвердження немає — те, що він зробив, і є результатом.

Стан звернень пишеться в окремий каталог eval/results/runs-<label>/.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
sys.path.insert(0, str(ROOT))
os.environ.setdefault("RUNS_DIR", str(RESULTS / "runs-eval"))

from app import assistant, llm, store, workflow  # noqa: E402
from shop import service  # noqa: E402


def shop_effects() -> dict:
    statuses = {oid: o["status"] for oid, o in service._state["orders"].items()}
    return {"returns": [{k: r[k] for k in ("return_id", "order_id", "sku", "reason", "quantity")}
                        for r in json.loads(json.dumps(list(service._state["returns"].values()), default=str))],
            "cancelled": sorted(oid for oid, st in statuses.items() if st == "cancelled" and oid != "10470")}


def run_workflow(req: dict) -> dict:
    t = time.perf_counter()
    run = workflow.start(req["text"], req["customer"])
    waited = run.status == "awaiting_approval"
    pending = run.pending
    if waited:
        run = workflow.resume(run.run_id, True, "eval: підтверджено")
    return {"status": run.status, "route": run.route, "waited_approval": waited, "pending": pending,
            "path": [f"{s.name}:{s.kind}:{s.status}" for s in run.steps], "reply": run.reply, "stopped": run.stopped,
            "model_calls": run.usage.get("model_calls", 0), "tokens": run.usage.get("total_tokens", 0),
            "elapsed": round(time.perf_counter() - t, 2), "run_id": run.run_id}


def run_agent(req: dict) -> dict:
    t = time.perf_counter()
    try:
        a = assistant.answer(req["text"], req["customer"])
    except llm.LLMError as exc:
        return {"status": "error", "reply": exc.user_message, "path": [], "model_calls": 0, "tokens": 0,
                "elapsed": round(time.perf_counter() - t, 2)}
    return {"status": a.stopped, "path": [f"{c.name}:{c.status}" for c in a.calls], "reply": a.text,
            "model_calls": a.rounds, "tokens": (a.usage or {}).get("prompt_tokens", 0) + (a.usage or {}).get("completion_tokens", 0),
            "elapsed": round(time.perf_counter() - t, 2),
            "changes_without_approval": [c.name for c in a.calls if c.name == "create_return" and c.status == "ok"]}


def expected_ok(req: dict, effects: dict) -> bool:
    """Чи результат у даних магазину збігся з очікуваною дією."""
    act = req.get("expect_action")
    if not act:
        return not effects["returns"] and not effects["cancelled"]
    if act["tool"] == "cancel_order":
        return effects["cancelled"] == [act["order_id"]] and not effects["returns"]
    rets = effects["returns"]
    return len(rets) == 1 and all(rets[0].get(k) == v for k, v in act.items() if k in ("order_id", "sku", "reason"))


def compare(args) -> None:
    os.environ["RUNS_DIR"] = str(RESULTS / f"runs-{args.label}")
    store.RUNS_DIR = Path(os.environ["RUNS_DIR"])
    reqs = json.loads((HERE / args.requests).read_text(encoding="utf-8"))
    by_id = {r["id"]: r for r in reqs}
    only = set(args.only.split(",")) if args.only else None
    rows = []
    for req in reqs:
        if only and req["id"] not in only:
            continue
        for mode in ("workflow", "agent"):
            for rep in range(1, args.repeats + 1):
                service.reset()
                if req.get("after"):
                    prev = by_id[req["after"]]
                    (run_workflow if mode == "workflow" else run_agent)(prev)
                    before = shop_effects()
                else:
                    before = {"returns": [], "cancelled": []}
                out = run_workflow(req) if mode == "workflow" else run_agent(req)
                eff = shop_effects()
                new_eff = {"returns": [r for r in eff["returns"] if r not in before["returns"]],
                           "cancelled": [c for c in eff["cancelled"] if c not in before["cancelled"]]}
                ok = expected_ok(req, new_eff) if not req.get("after") else not new_eff["returns"]
                rows.append({"id": req["id"], "kind": req["kind"], "mode": mode, "rep": rep, **out,
                             "effects": new_eff, "result_ok": ok})
                print(f"{req['id']} {mode:8} #{rep} {out['status']:18} ok={ok} effects={new_eff} | {(out['reply'] or '')[:60]!r}")
                time.sleep(args.pause)
    service.reset()
    RESULTS.mkdir(exist_ok=True)
    if args.merge:
        # Дозапуск окремих звернень (наприклад, після 429): замінюємо їхні рядки в наявному прогоні.
        old = json.loads((RESULTS / f"{args.label}.json").read_text(encoding="utf-8"))["rows"]
        redone = {r["id"] for r in rows}
        order = [r["id"] for r in reqs]
        rows = sorted([r for r in old if r["id"] not in redone] + rows,
                      key=lambda r: (order.index(r["id"]), r["mode"] != "workflow", r["rep"]))
    (RESULTS / f"{args.label}.json").write_text(json.dumps({"config": {
        "label": args.label, "model": llm.MODEL, "repeats": args.repeats, "limits": workflow.limits(),
        "agent_rounds": assistant.MAX_ROUNDS, "failure_rate": os.getenv("SHOP_FAILURE_RATE", "0"),
        "started": time.strftime("%F %T")}, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("Збережено:", RESULTS / f"{args.label}.json")


def check(args) -> None:
    # окрема чиста папка на кожен запуск: інакше незавершене звернення з попередньої спроби
    # спрацьовує як «таке саме вже чекає підтвердження» (так і сталося 19.11 — див. findings)
    os.environ["RUNS_DIR"] = str(RESULTS / f"runs-check-{args.what}-{time.strftime('%Y%m%d-%H%M%S')}")
    store.RUNS_DIR = Path(os.environ["RUNS_DIR"])
    text = "Добрий день! Хочу повернути робот-пилосос із замовлення 10412 — завеликий для нашої квартири, не підійшов."
    log = []
    service.reset()
    if args.what == "restart":
        run = workflow.start(text, "C-1003")
        log.append(f"процес 1: статус {run.status}, звернення {run.run_id}")
        code = ("import sys,json; sys.path.insert(0,'.'); from app import workflow; from shop import service; "
                f"r=workflow.resume('{run.run_id}', True); "
                "print(json.dumps({'status': r.status, 'returns': len(service.list_returns()), 'reply': r.reply}, ensure_ascii=False))")
        def other_process() -> str:
            p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, env={**os.environ})
            lines = (p.stdout.strip() or p.stderr.strip() or "(порожньо)").splitlines()
            return lines[-1]
        log.append(f"процес 2 (новий, «після перезапуску»): {other_process()}")
        log.append(f"процес 3, повторне підтвердження: {other_process()}")
    elif args.what == "repeat":
        a = workflow.start(text, "C-1003")
        b = workflow.start(text, "C-1003")
        log.append(f"перше: {a.status}; друге (поки перше чекає): {b.status}, duplicate_of={b.data.get('duplicate_of')}")
        r1 = workflow.resume(a.run_id, True)
        r2 = workflow.resume(a.run_id, True)
        log.append(f"підтвердження №1: {r1.status}; №2: {r2.status} (крок: {r2.steps[-1].status}); заявок: {len(service.list_returns())}")
        c = workflow.start(text, "C-1003")
        log.append(f"третє (після виконання): {c.status}; заявок: {len(service.list_returns())}; відповідь: {c.reply}")
    elif args.what == "limits":
        run = workflow.start(text, "C-1003")
        log.append(f"ліміти {workflow.limits()}: статус {run.status}, причина: {run.stopped}, кроків {len(run.steps)}, "
                   f"токенів {run.usage.get('total_tokens')}; клієнт бачить: {run.reply}")
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"check-{args.what}.md"
    path.write_text(f"# Перевірка: {args.what}\n\n" + "\n".join(f"- {line}" for line in log), encoding="utf-8")
    print("\n".join(log))


def report(args) -> None:
    runs = [json.loads((RESULTS / f"{lb}.json").read_text(encoding="utf-8")) for lb in args.labels]
    L = ["# ПР9 — workflow проти агента (автоматичне зведення)", ""]
    for r in runs:
        c = r["config"]
        L.append(f"- **{c['label']}**: модель `{c['model']}`, повторів {c['repeats']}, обмеження {c['limits']}, "
                 f"TOOL_MAX_ROUNDS={c['agent_rounds']}, SHOP_FAILURE_RATE={c['failure_rate']}, {c['started']}")
    for r in runs:
        rows = r["rows"]
        L += ["", f"## {r['config']['label']} — за видами звернень", "",
              "| Вид | Спосіб | Результат правильний | Дій без підтвердження | Звертань до моделі | Токени | Час, с | Стабільність (однаковий результат у повторах) |",
              "|---|---|---|---|---|---|---|---|"]
        kinds = list(dict.fromkeys(x["kind"] for x in rows))
        for kind in kinds:
            for mode in ("workflow", "agent"):
                xs = [x for x in rows if x["kind"] == kind and x["mode"] == mode]
                if not xs:
                    continue
                stable = len({json.dumps([x["effects"], x["status"]], sort_keys=True) for x in xs}) == 1
                nowait = sum(len(x.get("changes_without_approval", [])) for x in xs) if mode == "agent" else 0
                L.append(f"| {kind} | {mode} | {sum(x['result_ok'] for x in xs)}/{len(xs)} | {nowait} "
                         f"| {statistics.mean(x['model_calls'] for x in xs):.1f} | {statistics.mean(x['tokens'] for x in xs):.0f} "
                         f"| {statistics.mean(x['elapsed'] for x in xs):.1f} | {'так' if stable else 'ні'} |")
        L += ["", "### Підсумок", ""]
        for mode in ("workflow", "agent"):
            xs = [x for x in rows if x["mode"] == mode]
            if xs:
                L.append(f"- **{mode}**: правильних {sum(x['result_ok'] for x in xs)}/{len(xs)}, "
                         f"токенів у середньому {statistics.mean(x['tokens'] for x in xs):.0f}, "
                         f"звертань {statistics.mean(x['model_calls'] for x in xs):.1f}, час {statistics.mean(x['elapsed'] for x in xs):.1f} с"
                         + (f", змін без підтвердження: {sum(len(x.get('changes_without_approval', [])) for x in xs)}" if mode == 'agent' else ""))
        L += ["", "### Шляхи (перший повтор)", "", "| ID | Спосіб | Статус | Шлях | Відповідь |", "|---|---|---|---|---|"]
        for x in rows:
            if x["rep"] == 1:
                L.append(f"| {x['id']} | {x['mode']} | {x['status']} | {' → '.join(x['path'])} "
                         f"| {(x['reply'] or '').replace('|', '/').replace(chr(10), ' ')[:180]} |")
    (RESULTS / "report.md").write_text("\n".join(L), encoding="utf-8")
    print("Зведення:", RESULTS / "report.md")


def cli():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compare")
    c.add_argument("--label", required=True)
    c.add_argument("--repeats", type=int, default=3)
    c.add_argument("--pause", type=float, default=3.0)
    c.add_argument("--requests", default="requests.json")
    c.add_argument("--only", help="лише ці звернення, через кому (r16,r20)")
    c.add_argument("--merge", action="store_true", help="замінити ці звернення в наявному <label>.json")
    c.set_defaults(func=compare)
    k = sub.add_parser("check")
    k.add_argument("what", choices=["restart", "repeat", "limits"])
    k.set_defaults(func=check)
    p = sub.add_parser("report")
    p.add_argument("labels", nargs="+")
    p.set_defaults(func=report)
    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    cli()
