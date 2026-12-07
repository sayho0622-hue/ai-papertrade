"""결과 화면 만들기: docs/index.html (휴대폰용 대시보드) + RESULTS.md (요약표)."""
import datetime as dt
import json
import os

from .config import MARKETS, MODELS, START_CASH, USD_KRW
from .engine import Book

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _max_drawdown(values):
    peak, mdd = START_CASH, 0.0
    for v in values:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    return round(mdd * 100, 2)


def _months_positive(rows, key):
    by_month = {}
    for r in rows:
        by_month.setdefault(r["time"][:7], []).append(r[key])
    prev, pos, total = START_CASH, 0, 0
    for m in sorted(by_month):
        end = by_month[m][-1]
        total += 1
        pos += end > prev
        prev = end
    return pos, total


def _reports(cfg, eq, decisions, trades, n=40):
    """판단 시점마다 보고서 한 장씩 만든다 (최신 순)."""
    by_time = {}
    for d in decisions:
        by_time.setdefault(d["time"], {})[d["ai"]] = d
    eq_by_time = {r["time"]: r for r in eq}
    times = [r["time"] for r in eq]
    out = []
    for i, t in enumerate(times):
        row = eq_by_time[t]
        prev = eq_by_time[times[i - 1]] if i else None
        ais = []
        for ai, m in MODELS.items():
            d = by_time.get(t, {}).get(ai)
            if d is None:
                continue
            tr = [{"name": cfg["symbols"].get(x["symbol"], x["symbol"]), "side": x["side"], "krw": x["krw"],
                   "reason": x.get("reason")} for x in trades if x["time"] == t and x["ai"] == ai]
            ais.append({"ai": ai, "value": row.get(ai), "delta": (row.get(ai) - prev.get(ai)) if prev and prev.get(ai) else 0,
                        "view": d.get("market_view"), "strategy": d.get("strategy"), "error": d.get("error"),
                        "trades": tr})
        ranking = sorted([a["ai"] for a in ais], key=lambda a: row.get(a, 0), reverse=True)
        moves = [f"{MODELS[a['ai']]['label']} {x['name']} {'매수' if x['side'] == 'buy' else '매도'} {x['krw']:,}원"
                 for a in ais for x in a["trades"]]
        lead = MODELS[ranking[0]]["label"] if ranking else "-"
        headline = f"1위 {lead} ({row.get(ranking[0], 0):,}원). " if ranking else ""
        headline += ("거래: " + ", ".join(moves) + ".") if moves else "이번엔 아무도 거래하지 않았어요."
        out.append({"no": i + 1, "time": t, "headline": headline, "ranking": ranking,
                    "bench": row["benchmark"], "bench_delta": (row["benchmark"] - prev["benchmark"]) if prev else 0,
                    "ais": ais})
    return out[::-1][:n]


def _daily(eq, trades):
    """날짜별 마감 성적 (그날 마지막 판단 시점 기준, 최신 순)."""
    by_day = {}
    for r in eq:
        by_day[r["time"][:10]] = r
    rows, prev = [], None
    keys = list(MODELS) + ["benchmark"]
    for day in sorted(by_day):
        r = by_day[day]
        row = {"date": day, "cells": {}}
        for k in keys:
            v = r.get(k, START_CASH)
            pv = prev.get(k, START_CASH) if prev else START_CASH
            row["cells"][k] = {"value": v, "ret": round((v / START_CASH - 1) * 100, 2),
                               "day": round((v / pv - 1) * 100, 2),
                               "trades": sum(1 for t in trades if t["time"][:10] == day and t["ai"] == k)}
        rows.append(row)
        prev = r
    return rows[::-1]


def summarize(data_dir):
    out = {}
    for market, cfg in MARKETS.items():
        book = Book(data_dir, market)
        eq = book.read_jsonl("equity.jsonl")
        if not eq:
            continue
        trades = book.read_jsonl("trades.jsonl")
        last = eq[-1]
        rows = []
        bench_ret = (last["benchmark"] / START_CASH - 1) * 100
        for ai, m in MODELS.items():
            acc = book.state["accounts"][ai]
            vals = [r[ai] for r in eq]
            ret = (last[ai] / START_CASH - 1) * 100
            cost_krw = acc["cost_usd"] * USD_KRW
            pos, tot = _months_positive(eq, ai)
            rows.append({
                "ai": ai, "label": m["label"], "model": m["model"],
                "value": last[ai], "return_pct": round(ret, 2),
                "mdd_pct": _max_drawdown(vals),
                "vs_bench_pct": round(ret - bench_ret, 2),
                "trades": sum(1 for t in trades if t["ai"] == ai),
                "ai_cost_krw": round(cost_krw),
                "net_profit_krw": round(last[ai] - START_CASH - cost_krw),
                "months_positive": f"{pos}/{tot}",
                "calls": acc["calls"], "errors": acc["errors"],
            })
        rows.sort(key=lambda r: r["value"], reverse=True)
        decisions = book.read_jsonl("decisions.jsonl")
        latest = {}
        for d in decisions:
            latest[d["ai"]] = d
        out[market] = {
            "name": cfg["name"], "started": book.state["started"], "updated": last["time"],
            "bench_label": "그냥 들고 있기 (" + cfg["symbols"][cfg["benchmark"]] + ")",
            "bench_value": last["benchmark"], "bench_return_pct": round(bench_ret, 2),
            "bench_mdd_pct": _max_drawdown([r["benchmark"] for r in eq]),
            "rows": rows, "equity": eq,
            "latest": {ai: {"time": d["time"], "view": d.get("market_view"), "strategy": d.get("strategy"),
                            "error": d.get("error")} for ai, d in latest.items()},
            "daily": _daily(eq, trades),
            "reports": _reports(cfg, eq, decisions, trades),
            "recent_trades": [{**t, "name": cfg["symbols"].get(t["symbol"], t["symbol"])} for t in trades[-15:]][::-1],
        }
    return out


def build(data_dir=None):
    data_dir = data_dir or os.path.join(ROOT, "data")
    s = summarize(data_dir)
    os.makedirs(os.path.join(ROOT, "docs"), exist_ok=True)
    with open(os.path.join(os.path.dirname(__file__), "dashboard.html")) as f:
        tpl = f.read()
    payload = json.dumps({"markets": s, "labels": {k: v["label"] for k, v in MODELS.items()},
                          "start_cash": START_CASH}, ensure_ascii=False)
    with open(os.path.join(ROOT, "docs", "index.html"), "w") as f:
        f.write(tpl.replace("/*DATA*/null", payload))
    # 텍스트 요약표
    lines = ["# AI 모의투자 결과", "", f"업데이트: {dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime('%Y-%m-%d %H:%M')}", ""]
    for market, m in s.items():
        lines += [f"## {m['name']} (시작 {m['started']})", "",
                  "| 순위 | AI | 평가액 | 수익률 | 최대 하락폭 | 기준 대비 | 거래 수 | AI 사용료 | 사용료 뺀 손익 |",
                  "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
        for i, r in enumerate(m["rows"], 1):
            lines.append(f"| {i} | {r['label']} | {r['value']:,}원 | {r['return_pct']:+.2f}% | {r['mdd_pct']:.2f}% | "
                         f"{r['vs_bench_pct']:+.2f}%p | {r['trades']} | {r['ai_cost_krw']:,}원 | {r['net_profit_krw']:+,}원 |")
        lines += [f"| - | {m['bench_label']} | {m['bench_value']:,}원 | {m['bench_return_pct']:+.2f}% | "
                  f"{m['bench_mdd_pct']:.2f}% | - | - | - | - |", ""]
    with open(os.path.join(ROOT, "RESULTS.md"), "w") as f:
        f.write("\n".join(lines))
