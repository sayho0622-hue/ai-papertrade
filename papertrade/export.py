"""Claude 대시보드용 기간별 성적 파일 만들기: python -m papertrade.export out.json"""
import datetime as dt
import json
import os
import sys

from .config import MARKETS, MODELS, START_CASH, USD_KRW
from .engine import Book

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _period(day, kind):
    d = dt.date.fromisoformat(day)
    if kind == "day":
        return day, day, day
    if kind == "week":
        mon = d - dt.timedelta(days=d.weekday())
        return mon.isoformat(), mon.isoformat(), (mon + dt.timedelta(days=6)).isoformat()
    first = d.replace(day=1)
    nxt = (first + dt.timedelta(days=32)).replace(day=1)
    return first.strftime("%Y-%m"), first.isoformat(), (nxt - dt.timedelta(days=1)).isoformat()


def build(data_dir=None):
    data_dir = data_dir or os.path.join(ROOT, "data")
    rows = []
    for market, cfg in MARKETS.items():
        book = Book(data_dir, market)
        eq = book.read_jsonl("equity.jsonl")
        if not eq:
            continue
        trades = book.read_jsonl("trades.jsonl")
        decisions = book.read_jsonl("decisions.jsonl")
        keys = list(MODELS) + ["benchmark"]
        for kind in ("day", "week", "month"):
            groups = {}
            for r in eq:
                label, start, end = _period(r["time"][:10], kind)
                groups.setdefault(label, {"start": start, "end": end, "rows": []})["rows"].append(r)
            prev_end = None
            for label in sorted(groups):
                g = groups[label]
                last = g["rows"][-1]
                ends = {k: last.get(k, START_CASH) for k in keys}
                order = sorted(keys, key=lambda k: ends[k], reverse=True)
                for k in keys:
                    base = prev_end.get(k, START_CASH) if prev_end else START_CASH
                    peak, mdd = START_CASH, 0.0
                    for r in eq:
                        if r["time"][:10] > g["end"]:
                            break
                        v = r.get(k, START_CASH)
                        peak = max(peak, v)
                        mdd = min(mdd, v / peak - 1)
                    in_p = lambda t: g["start"] <= t["time"][:10] <= g["end"]
                    cost = sum(d.get("cost_krw") or 0 for d in decisions if d["ai"] == k and in_p(d))
                    rows.append({
                        "key": f"{market}|{kind}|{label}|{k}",
                        "market": market, "market_name": cfg["name"], "period": kind, "label": label,
                        "start": g["start"], "end": g["end"], "ai": k,
                        "ai_name": "그냥 보유 (" + cfg["symbols"][cfg["benchmark"]] + ")" if k == "benchmark" else MODELS[k]["label"],
                        "end_value": round(ends[k]),
                        "period_return_pct": round((ends[k] / base - 1) * 100, 2),
                        "total_return_pct": round((ends[k] / START_CASH - 1) * 100, 2),
                        "max_drawdown_pct": round(mdd * 100, 2),
                        "rank": 1 + sum(1 for o in order if round(ends[o]) > round(ends[k])),
                        "trades": sum(1 for t in trades if t["ai"] == k and in_p(t)),
                        "ai_cost_krw": round(cost, 1),
                        "checks": len(g["rows"]),
                    })
                prev_end = ends
    return rows


def write(out=None, data_dir=None):
    out = out or os.path.join(ROOT, "docs", "periods.json")
    with open(out, "w") as f:
        json.dump(build(data_dir), f, ensure_ascii=False)
    return out


if __name__ == "__main__":
    print(write(sys.argv[1] if len(sys.argv) > 1 else None))
