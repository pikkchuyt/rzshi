"""Аналіз журналу: повільні, невдалі й повторні виклики, витрати, кеш.

Запуск із папки pr11:

    python eval/analyze.py                       # logs/app.jsonl, усі розділи
    python eval/analyze.py logs/app.jsonl --since 2026-10-23 --section slow

Читання файлу, відбір за датою і допоміжні функції готові. Розділи
звіту — заготовки: поля, за якими вони працюють, — ваші, бо назви
подій і полів ви обрали, коли писали записи в шлюзі й фонових задачах.
`summary` працює на будь-якому журналі й показує, що в ньому взагалі є.

Орієнтир для кожного розділу — питання, на яке він відповідає; воно в
докстрінгу. Відповідь — числа й кілька рядків журналу, а не переказ.
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path


def load(path: Path, since: str | None = None) -> list[dict]:
    """Прочитати JSON lines. Рядки, які не розбираються, рахуються й
    пропускаються; `since` — дата або час у форматі ISO, від якого брати
    записи (порівнюється з полем `ts` як рядок)."""
    records: list[dict] = []
    broken = 0
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                broken += 1
                continue
            if since and str(record.get("ts", "")) < since:
                continue
            records.append(record)
    if broken:
        print(f"(пропущено рядків, що не розбираються: {broken})", file=sys.stderr)
    return records


def percentile(values: list[float], p: float) -> float | None:
    """p-й процентиль (0 ≤ p ≤ 1) за найближчим рангом; `None` для
    порожнього списку."""
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * p)))
    return ordered[index]


def group(records: list[dict], key: str) -> dict:
    """Згрупувати записи за значенням поля."""
    groups: dict = defaultdict(list)
    for record in records:
        groups[record.get(key)].append(record)
    return groups


def summary(records: list[dict]) -> None:
    """Що взагалі є в журналі: скільки записів, за який час, яких подій і
    рівнів скільки. Працює на будь-якому журналі."""
    if not records:
        print("записів немає")
        return
    stamps = [r.get("ts", "") for r in records]
    print(f"записів: {len(records)}; від {min(stamps)} до {max(stamps)}")
    print("рівні:", dict(Counter(r.get("level") for r in records)))
    print("події:")
    for event, count in Counter(r.get("event") for r in records).most_common():
        print(f"  {count:>6}  {event}")


def _attempts(records):
    return [r for r in records if r.get("event") == "llm.attempt"]


def _requests(records):
    return [r for r in records if r.get("event") == "llm.request"]


def _f(v, d=2):
    return "—" if v is None else f"{v:.{d}f}"


def slow(records: list[dict]) -> None:
    """Які виклики найповільніші й що таке «повільно» в цих числах?

    Розподіл тривалості звертань до провайдера (медіана, p95, максимум),
    а не середнє; десятка найдовших із ідентифікаторами, провайдером,
    моделлю, спробою; де пройшов час — у черзі, до першого фрагмента чи
    в генерації; розріз за провайдером і годиною.
    """
    att = [r for r in _attempts(records) if isinstance(r.get("duration_s"), (int, float))]
    if not att:
        print("звертань до провайдера немає")
        return
    for title, rows in (("усі спроби", att), ("вдалі", [r for r in att if r.get("status") == "ok"])):
        d = [r["duration_s"] for r in rows]
        ft = [r["first_token_s"] for r in rows if isinstance(r.get("first_token_s"), (int, float))]
        q = [r.get("queue_wait_s") or 0 for r in rows]
        print(f"{title}: n={len(d)}; тривалість p50={_f(percentile(d, .5))} p95={_f(percentile(d, .95))} "
              f"max={_f(max(d) if d else None)} с; перший фрагмент p50={_f(percentile(ft, .5))} "
              f"p95={_f(percentile(ft, .95))} с; черга p95={_f(percentile(q, .95))} с")
    reqs = [r for r in _requests(records) if not r.get("cached") and isinstance(r.get("duration_s"), (int, float))]
    if reqs:
        d = [r["duration_s"] for r in reqs]
        print(f"запити цілком (без кешу): n={len(d)}; p50={_f(percentile(d, .5))} p95={_f(percentile(d, .95))} "
              f"max={_f(max(d))} с")
    print("найдовші спроби (с: тривалість / черга / до 1-го фрагмента / генерація після нього):")
    for r in sorted(att, key=lambda r: r["duration_s"], reverse=True)[:10]:
        q = r.get("queue_wait_s") or 0
        ft = r.get("first_token_s")
        gen = r["duration_s"] - ft if isinstance(ft, (int, float)) else None
        print(f"  {r['duration_s']:>6.2f} / {q:.2f} / {_f(ft)} / {_f(gen)}  {r.get('status')}"
              f"{':' + r['kind'] if r.get('kind') else ''}  {r.get('provider')}/{r.get('model')} "
              f"спроба {r.get('attempt')}  draft={r.get('draft_id')} req={r.get('request_id')}")
    print("за провайдером і годиною (p50 / p95 с, n):")
    by = defaultdict(list)
    for r in att:
        by[(r.get("provider"), str(r.get("ts", ""))[:13])].append(r["duration_s"])
    for (prov, hour), d in sorted(by.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        print(f"  {prov:<9} {hour}  {_f(percentile(d, .5))} / {_f(percentile(d, .95))}  n={len(d)}")


def failed(records: list[dict]) -> None:
    """Що й чому не вдалося?

    Невдалі спроби за видом збою; остаточні збої чернеток; частка
    чернеток із невдалою першою спробою, які все ж завершилися успіхом
    (чи окупилися повтори); вартість спроб, які нічого не дали.
    """
    att = _attempts(records)
    bad = [r for r in att if r.get("status") == "error"]
    print(f"спроб усього {len(att)}, невдалих {len(bad)}")
    for kind, n in Counter(r.get("kind") for r in bad).most_common():
        retried = sum(1 for r in bad if r.get("kind") == kind and r.get("will_retry"))
        print(f"  {kind:<12} {n:>4}  (після них повторювали: {retried})")
    final = [r for r in records if r.get("event") == "draft.failed"]
    print(f"остаточних збоїв чернеток: {len(final)}", dict(Counter(r.get("kind") for r in final)))
    by_draft = group([r for r in att if r.get("draft_id")], "draft_id")
    first_failed = [d for d, rows in by_draft.items()
                    if sorted(rows, key=lambda r: r.get("attempt") or 0)[0].get("status") == "error"]
    rescued = [d for d in first_failed if any(r.get("status") == "ok" for r in by_draft[d])]
    print(f"чернеток із невдалою першою спробою: {len(first_failed)}; урятовано повтором/запасним: {len(rescued)}")
    wasted = sum(r.get("cost_usd") or 0 for r in bad)
    print(f"вартість невдалих спроб: {wasted:.6f} $ "
          f"(з них оцінка: {sum(1 for r in bad if r.get('cost_estimated'))} записів)")
    no_retry = [r for r in bad if r.get("kind") in ("auth", "bad_request", "budget")]
    if no_retry:
        print(f"збоїв без повтору (auth/bad_request/budget): {len(no_retry)}; "
              f"чи повторювали їх: {any(r.get('will_retry') for r in no_retry)}")


def repeated(records: list[dict]) -> None:
    """Що ми робили двічі?

    Той самий ключ кешу кілька разів за короткий час (кандидати на кеш
    і питання «чому»); чернетки з кількома спробами (повтори шлюзу);
    клієнти з серіями замовлень за хвилину.
    """
    reqs = _requests(records)
    by_key = group([r for r in reqs if r.get("cache_key")], "cache_key")
    multi = {k: v for k, v in by_key.items() if len(v) > 1}
    print(f"ключів кешу: {len(by_key)}; повторювалися: {len(multi)}")
    for k, rows in sorted(multi.items(), key=lambda kv: -len(kv[1]))[:10]:
        paid = sum(1 for r in rows if not r.get("cached"))
        print(f"  {k[:12]}…  разів {len(rows)}, з них до провайдера {paid}, "
              f"звернення {rows[0].get('sample')}, версія {rows[0].get('prompt_version')}")
    multi_att = [r for r in reqs if (r.get("attempts") or 0) > 1]
    print(f"запитів із кількома спробами: {len(multi_att)}", dict(Counter(r.get("attempts") for r in multi_att)))
    created = [r for r in records if r.get("event") == "draft.created"]
    by_client_min = Counter((r.get("client"), str(r.get("ts", ""))[:16]) for r in created)
    bursts = [(c, m, n) for (c, m), n in by_client_min.items() if n >= 3]
    print("серії ≥3 замовлень за хвилину від клієнта:", bursts[:10] or "немає")


def spend(records: list[dict]) -> None:
    """Скільки це коштувало?

    Вартість і токени за день, за модель, за клієнта; середня вартість
    чернетки; частка вартості, яка припала на спроби зі збоєм і на
    запасний варіант; скільки записів без вартості або з оцінкою.
    """
    att = _attempts(records)
    total = sum(r.get("cost_usd") or 0 for r in att)
    print(f"разом за звертання: {total:.6f} $; токенів вхід {sum(r.get('tokens_in') or 0 for r in att)}, "
          f"вихід {sum(r.get('tokens_out') or 0 for r in att)}")
    for title, key in (("за день", lambda r: str(r.get("ts", ""))[:10]), ("за модель", lambda r: r.get("model")),
                       ("за клієнта", lambda r: r.get("client"))):
        agg = defaultdict(float)
        for r in att:
            agg[key(r)] += r.get("cost_usd") or 0
        print(f"{title}: " + "; ".join(f"{k}: {v:.6f} $" for k, v in sorted(agg.items(), key=lambda kv: -kv[1])[:8]))
    done = [r for r in records if r.get("event") == "draft.done"]
    paid = [r.get("cost_usd") or 0 for r in done if not r.get("cached")]
    if paid:
        print(f"середня вартість чернетки (не з кешу): {sum(paid) / len(paid):.6f} $; "
              f"найдорожча: {max(paid):.6f} $")
    if total:
        failed_cost = sum(r.get("cost_usd") or 0 for r in att if r.get("status") == "error")
        fb_cost = sum(r.get("cost_usd") or 0 for r in att if r.get("fallback"))
        print(f"частка на невдалі спроби: {failed_cost / total:.1%}; на запасний варіант: {fb_cost / total:.1%}")
    print(f"записів спроб без вартості: {sum(1 for r in att if r.get('cost_usd') is None)}; "
          f"з оцінкою: {sum(1 for r in att if r.get('cost_estimated'))}")
    warn = [r for r in records if r.get("event") in ("budget.warning", "budget.exceeded")]
    for r in warn:
        print(f"  {r.get('ts')} {r.get('event')} витрачено {r.get('spent_usd')} $ з {r.get('limit_usd')} $")


def cache_report(records: list[dict]) -> None:
    """Що дав кеш?

    Влучання, промахи, обходи (`fresh`) і частка влучань; скільки
    звертань до провайдера й грошей заощаджено; які звернення
    повторювалися найчастіше.
    """
    ev = Counter(r.get("event") for r in records)
    hits, misses, bypass = ev.get("cache.hit", 0), ev.get("cache.miss", 0), ev.get("cache.bypass", 0)
    lookups = hits + misses
    print(f"влучань {hits}, промахів {misses}, обходів (fresh) {bypass}; "
          f"частка влучань {hits / lookups:.1%}" if lookups else "кеш не використовувався")
    paid = [r for r in _requests(records) if not r.get("cached") and r.get("status") == "ok"]
    avg = (sum(r.get("cost_usd") or 0 for r in paid) / len(paid)) if paid else 0
    avg_t = (sum(r.get("duration_s") or 0 for r in paid) / len(paid)) if paid else 0
    print(f"заощаджено звертань до провайдера ≈ {hits}, грошей ≈ {hits * avg:.6f} $, "
          f"часу очікування ≈ {hits * avg_t:.1f} с (за середнім платним запитом)")
    top = Counter(r.get("sample") for r in records if r.get("event") == "cache.hit").most_common(5)
    print("найчастіше з кешу:", top or "—")


SECTIONS = {
    "summary": summary,
    "slow": slow,
    "failed": failed,
    "repeated": repeated,
    "spend": spend,
    "cache": cache_report,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("log", nargs="?", default="logs/app.jsonl")
    parser.add_argument("--since", help="брати записи від цієї дати/часу (ISO), наприклад 2026-10-23")
    parser.add_argument("--section", choices=["all", *SECTIONS], default="all")
    args = parser.parse_args()

    path = Path(args.log)
    if not path.exists():
        print(f"журналу немає: {path}", file=sys.stderr)
        return 1
    records = load(path, args.since)

    names = list(SECTIONS) if args.section == "all" else [args.section]
    for name in names:
        print(f"\n=== {name}")
        try:
            SECTIONS[name](records)
        except NotImplementedError as exc:
            print(f"(заготовка: {exc})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
