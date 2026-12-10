"""가상 계좌와 가상 거래 처리. 실제 주문은 절대 나가지 않는다.
기록은 덧붙이기만 하고 고치지 않는다 (거래 기록 수정 금지)."""
import json
import math
import os

from .config import MARKETS, MODELS, START_CASH, TEAM


class Book:
    def __init__(self, data_dir, market):
        self.market = market
        self.cfg = MARKETS[market]
        self.dir = os.path.join(data_dir, market)
        os.makedirs(self.dir, exist_ok=True)
        self.state_path = os.path.join(self.dir, "state.json")
        if os.path.exists(self.state_path):
            with open(self.state_path) as f:
                self.state = json.load(f)
        else:
            self.state = {"started": None, "accounts": {}, "benchmark": None}
        for ai in list(MODELS) + [TEAM]:
            self.state["accounts"].setdefault(ai, {"cash": START_CASH, "holdings": {}, "cost_usd": 0.0,
                                                   "calls": 0, "errors": 0})

    # ---------- 기록 ----------
    def _append(self, name, obj):
        with open(os.path.join(self.dir, name), "a") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")

    def read_jsonl(self, name):
        p = os.path.join(self.dir, name)
        if not os.path.exists(p):
            return []
        with open(p) as f:
            return [json.loads(line) for line in f if line.strip()]

    def save(self):
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.state_path)

    # ---------- 계좌 ----------
    def value(self, ai, prices):
        a = self.state["accounts"][ai]
        return a["cash"] + sum(q * prices[s] for s, q in a["holdings"].items() if s in prices)

    def view(self, ai, prices):
        a = self.state["accounts"][ai]
        total = self.value(ai, prices)
        return {
            "cash_krw": round(a["cash"]),
            "holdings": {s: {"qty": q, "avg_cost": a.get("avg_cost", {}).get(s), "value_krw": round(q * prices[s])}
                         for s, q in a["holdings"].items()},
            "total_value_krw": round(total),
            "return_pct": round((total / START_CASH - 1) * 100, 2),
        }

    def history(self, ai, n=8):
        rows = [d for d in self.read_jsonl("decisions.jsonl") if d["ai"] == ai][-n:]
        return [{"time": d["time"], "market_view": d.get("market_view"), "strategy": d.get("strategy"),
                 "orders_filled": d.get("filled"), "total_value_krw": d.get("value_after")} for d in reversed(rows)]

    def start_benchmark(self, prices, time):
        if self.state["benchmark"] is None:
            b = self.cfg["benchmark"]
            fill = prices[b] * (1 + self.cfg["slippage"])
            qty = START_CASH / (fill * (1 + self.cfg["buy_fee"]))
            if not self.cfg["fractional"]:
                qty = math.floor(qty)
            cash = START_CASH - qty * fill * (1 + self.cfg["buy_fee"])
            self.state["benchmark"] = {"symbol": b, "qty": qty, "cash": cash}
            self.state["started"] = time

    def benchmark_value(self, prices):
        b = self.state["benchmark"]
        return b["cash"] + b["qty"] * prices[b["symbol"]]

    # ---------- 거래 ----------
    def execute(self, ai, decision, prices, time):
        a = self.state["accounts"][ai]
        a.setdefault("avg_cost", {})
        c = self.cfg
        filled, rejected = [], []
        orders = decision.get("orders") or []
        # 매도 먼저, 그다음 매수
        orders = sorted(orders, key=lambda o: 0 if o.get("action") == "sell" else 1)
        for o in orders:
            s, act = o.get("symbol"), o.get("action")
            if s not in prices:
                rejected.append({**o, "why": "목록에 없는 종목"})
                continue
            if act == "sell":
                have = a["holdings"].get(s, 0)
                frac = max(0.0, min(1.0, float(o.get("fraction", 0) or 0)))
                qty = have * frac
                if not c["fractional"]:
                    qty = math.floor(qty)
                if qty <= 0:
                    rejected.append({**o, "why": "팔 수량 없음"})
                    continue
                fill = prices[s] * (1 - c["slippage"])
                proceeds = qty * fill * (1 - c["sell_fee"])
                a["cash"] += proceeds
                a["holdings"][s] = have - qty
                if a["holdings"][s] <= 1e-12:
                    del a["holdings"][s]
                    a["avg_cost"].pop(s, None)
                t = {"time": time, "ai": ai, "symbol": s, "side": "sell", "qty": qty, "price": fill,
                     "krw": round(proceeds), "reason": o.get("reason")}
            elif act == "buy":
                amt = min(float(o.get("amount_krw", 0) or 0), a["cash"])
                fill = prices[s] * (1 + c["slippage"])
                qty = amt / (fill * (1 + c["buy_fee"]))
                if not c["fractional"]:
                    qty = math.floor(qty)
                cost = qty * fill * (1 + c["buy_fee"])
                if qty <= 0 or cost > a["cash"] + 1e-6:
                    one = fill * (1 + c["buy_fee"])
                    why = (f"주문 금액({round(amt):,}원)이 1주 가격({round(one):,}원)보다 적어서 못 샀어요"
                           if not c["fractional"] and amt < one else "현금이 모자라서 못 샀어요")
                    rejected.append({**o, "why": why})
                    continue
                prev = a["holdings"].get(s, 0)
                prev_cost = a["avg_cost"].get(s, fill) * prev
                a["cash"] -= cost
                a["holdings"][s] = prev + qty
                a["avg_cost"][s] = round((prev_cost + qty * fill) / (prev + qty), 4)
                t = {"time": time, "ai": ai, "symbol": s, "side": "buy", "qty": qty, "price": fill,
                     "krw": round(cost), "reason": o.get("reason")}
            else:
                rejected.append({**o, "why": "알 수 없는 주문"})
                continue
            filled.append(t)
            self._append("trades.jsonl", t)
        return filled, rejected

    def log_decision(self, row):
        self._append("decisions.jsonl", row)

    def log_equity(self, time, prices):
        row = {"time": time, "benchmark": round(self.benchmark_value(prices))}
        for ai in MODELS:
            row[ai] = round(self.value(ai, prices))
        if self.state.get("team_started"):
            row[TEAM] = round(self.value(TEAM, prices))
        self._append("equity.jsonl", row)
        return row
