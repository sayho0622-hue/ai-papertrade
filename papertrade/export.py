"""Claude 대시보드용 기간별 성적 파일 만들기: python -m papertrade.export out.json"""
import datetime as dt
import json
import os
import sys

from .config import MARKETS, MODELS, START_CASH, TEAM, TEAM_LABEL, USD_KRW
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
        has_team = any(TEAM in r for r in eq)
        team_start = next((r["time"][:10] for r in eq if TEAM in r), None)
        for kind in ("day", "week", "month", "team"):
            if kind == "team" and not has_team:
                continue
            groups = {}
            for r in eq:
                if kind == "team":
                    if TEAM not in r:
                        continue
                    label, start, end = team_start, team_start, r["time"][:10]
                    g0 = groups.setdefault(label, {"start": start, "end": end, "rows": []})
                    g0["end"] = end
                    g0["rows"].append(r)
                    continue
                label, start, end = _period(r["time"][:10], kind)
                groups.setdefault(label, {"start": start, "end": end, "rows": []})["rows"].append(r)
            prev_end = None
            for label in sorted(groups):
                g = groups[label]
                last = g["rows"][-1]
                keys = list(MODELS) + ([TEAM] if TEAM in last else []) + ["benchmark"]
                ends = {k: last.get(k, START_CASH) for k in keys}
                if kind == "team":  # 합동 시작 이후: 넷 다 합동이 시작한 순간의 평가액을 기준으로
                    first = g["rows"][0]
                    prev_end = {k: (START_CASH if k == TEAM else first.get(k, START_CASH)) for k in keys}
                bases = {k: (prev_end.get(k, START_CASH) if prev_end else START_CASH) for k in keys}
                pret = {k: round((ends[k] / bases[k] - 1) * 100, 2) for k in keys}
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
                        "ai_name": "그냥 보유 (" + cfg["symbols"][cfg["benchmark"]] + ")" if k == "benchmark" else _label(k),
                        "end_value": round(ends[k]),
                        "period_return_pct": round((ends[k] / base - 1) * 100, 2),
                        "total_return_pct": round((ends[k] / START_CASH - 1) * 100, 2),
                        "max_drawdown_pct": round(mdd * 100, 2),
                        "rank": 1 + sum(1 for o in keys if pret[o] > pret[k]),
                        "trades": sum(1 for t in trades if t["ai"] == k and in_p(t)),
                        "ai_cost_krw": round(cost, 1),
                        "checks": len(g["rows"]),
                    })
                prev_end = ends
    return rows


def _qty(q, fractional):
    return f"{q:.6g}개" if fractional else f"{int(round(q))}주"


def _label(k):
    return TEAM_LABEL if k == TEAM else MODELS[k]["label"]


def _err(e):
    if "503" in e or "529" in e or "overloaded" in e.lower():
        return "AI 회사 서버가 바빠서 이번 회차는 쉬었어요"
    if "의견이" in e and "회의" in e:
        return "개인 의견이 2개 미만이라 이번 회의는 열지 못했어요"
    if "Timeout" in e:
        return "AI 답이 너무 늦어서 이번 회차는 쉬었어요"
    return "오류로 이번 회차는 쉬었어요"


def _critique_text(c):
    if not c:
        return ""
    lines = [f"{_label(x['ai']) if x.get('ai') in MODELS else x.get('ai')} — {x.get('verdict', '')}: {x.get('comment', '')}"
             for x in c.get("checks") or []]
    if c.get("risks"):
        lines.append(f"조심할 점: {c['risks']}")
    if c.get("summary"):
        lines.append(f"요약: {c['summary']}")
    return "\n".join(lines)


def build_runs(data_dir=None):
    """회차별 기록: AI가 언제, 뭘 사고팔았고, 왜 그랬는지"""
    data_dir = data_dir or os.path.join(ROOT, "data")
    rows = []
    for market, cfg in MARKETS.items():
        book = Book(data_dir, market)
        trades = book.read_jsonl("trades.jsonl")
        decs = book.read_jsonl("decisions.jsonl")
        fixed = {(d["ai"], d["makeup_of"]): d["time"] for d in decs if d.get("makeup_of") and not d.get("error")}
        for d in decs:
            k, t = d["ai"], d["time"]
            mine = [x for x in trades if x["ai"] == k and x["time"] == t]
            parts = [
                f"{cfg['symbols'].get(x['symbol'], x['symbol'])} {_qty(x['qty'], cfg['fractional'])} "
                f"{'매수' if x['side'] == 'buy' else '매도'} ({round(x['krw']):,}원)"
                for x in mine
            ]
            reasons = [
                f"{p}: {(x.get('reason') or '').strip() or '이유를 남기지 않았어요'}"
                for p, x in zip(parts, mine)
            ]
            for o in d.get("rejected") or []:
                nm = cfg["symbols"].get(o.get("symbol"), o.get("symbol"))
                act = "매수" if o.get("action") == "buy" else "매도"
                why = o.get("why") or "조건이 맞지 않아 못 했어요"
                if "현금 부족 또는" in why:  # 예전 기록의 애매한 문구
                    why = "금액이 1주 가격보다 적거나 현금이 모자라서 못 했어요"
                reasons.append(f"❌ {nm} {act} 실패 — {why}: {(o.get('reason') or '').strip()}")
            v = d.get("value_after") or START_CASH
            rows.append({
                "key": f"{market}|{t}|{k}",
                "market": market, "time": t,
                "when": t[5:10].replace("-", "/") + " " + t[11:16] + (" (보충)" if d.get("makeup_of") else ""),
                "ai": k, "ai_name": _label(k),
                "value_after": round(v),
                "total_return_pct": round((v / START_CASH - 1) * 100, 2),
                "trade_count": len(mine),
                "trades_text": ", ".join(parts) if parts else ("" if d.get("error") else "사고판 것 없음 (지켜보기)"),
                "model_note": (f"기본 모델이 바빠서 {d['model']}가 대신 답했어요"
                               if k != TEAM and d.get("model") and not d.get("error") and d["model"] != MODELS[k]["model"] else ""),
                "critic": _label(d["critic"]) if d.get("critic") else "",
                "chair": _label(d["chair"]) if d.get("chair") else "",
                "critique": _critique_text(d.get("critique")) + (" (검증 단계 실패)" if d.get("critic_error") else ""),
                "adopted": "" if d.get("error") else (d.get("adopted") or ""),
                "trade_reasons": "\n".join(reasons),
                "market_view": "" if d.get("error") else (d.get("market_view") or ""),
                "strategy": "" if d.get("error") else (d.get("strategy") or ""),
                "error": (_err(d["error"]) + (f" → {fixed[(k, t)][11:16]}에 보충 실행으로 다시 했어요" if (k, t) in fixed else ""))
                         if d.get("error") else "",
                "recovered": (k, t) in fixed,
                "makeup": bool(d.get("makeup_of")),
                "cost_krw": d.get("cost_krw") or 0,
            })
    rows.sort(key=lambda r: (r["time"], r["market"]), reverse=True)
    return rows


def write_runs(out=None, data_dir=None):
    out = out or os.path.join(ROOT, "docs", "runs.json")
    with open(out, "w") as f:
        json.dump(build_runs(data_dir), f, ensure_ascii=False)
    return out


def write(out=None, data_dir=None):
    out = out or os.path.join(ROOT, "docs", "periods.json")
    with open(out, "w") as f:
        json.dump(build(data_dir), f, ensure_ascii=False)
    return out


if __name__ == "__main__":
    print(write(sys.argv[1] if len(sys.argv) > 1 else None))
    print(write_runs(sys.argv[2] if len(sys.argv) > 2 else None))
