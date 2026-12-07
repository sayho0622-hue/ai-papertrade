"""시세 가져오기. 코인은 업비트 공개 시세, 주식은 야후 파이낸스(약 15~20분 지연)를 쓴다.
둘 다 가입이나 계좌 없이 쓸 수 있다."""
import datetime as dt
import random
import time

import requests

from .config import MARKETS

KST = dt.timezone(dt.timedelta(hours=9))
UA = {"User-Agent": "Mozilla/5.0 (papertrade-experiment)"}


def now_kst():
    return dt.datetime.now(KST)


def _summary(name, price, closes, volumes):
    """AI에게 줄 종목 요약. 결정 시점까지의 데이터만 들어간다."""
    def chg(n):
        if len(closes) > n and closes[-1 - n]:
            return round((price / closes[-1 - n] - 1) * 100, 2)
        return None
    vol_ratio = None
    if len(volumes) >= 21 and sum(volumes[-21:-1]):
        vol_ratio = round(volumes[-1] / (sum(volumes[-21:-1]) / 20), 2)
    return {
        "name": name, "price": price,
        "chg_1d_pct": chg(1), "chg_7d_pct": chg(7), "chg_30d_pct": chg(30),
        "volume_vs_20d_avg": vol_ratio,
        "recent_closes": [round(c, 4) for c in closes[-30:]],
    }


def fetch_coin():
    cfg = MARKETS["coin"]
    syms = list(cfg["symbols"])
    tick = requests.get("https://api.upbit.com/v1/ticker", params={"markets": ",".join(syms)},
                        headers=UA, timeout=20).json()
    prices = {t["market"]: float(t["trade_price"]) for t in tick}
    out = {}
    for s in syms:
        candles = requests.get("https://api.upbit.com/v1/candles/days", params={"market": s, "count": 31},
                               headers=UA, timeout=20).json()
        candles = list(reversed(candles))  # 오래된 것 -> 최신
        closes = [float(c["trade_price"]) for c in candles]
        vols = [float(c["candle_acc_trade_price"]) for c in candles]
        closes[-1] = prices[s]
        out[s] = _summary(cfg["symbols"][s], prices[s], closes, vols)
        time.sleep(0.15)  # 업비트 요청 제한 지키기
    return {"time": now_kst().isoformat(timespec="minutes"), "market_open": True, "symbols": out}


def fetch_stock():
    cfg = MARKETS["stock"]
    out = {}
    today = now_kst().date()
    open_flags = []
    for s, name in cfg["symbols"].items():
        r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{s}",
                         params={"range": "3mo", "interval": "1d"}, headers=UA, timeout=20).json()
        res = r["chart"]["result"][0]
        meta = res["meta"]
        q = res["indicators"]["quote"][0]
        closes = [c for c in q["close"] if c is not None]
        vols = [v for v in q["volume"] if v is not None]
        price = float(meta["regularMarketPrice"])
        if closes:
            closes[-1] = price
        last = dt.datetime.fromtimestamp(meta["regularMarketTime"], KST)
        open_flags.append(last.date() == today)
        out[s] = _summary(name, price, closes, vols)
        time.sleep(0.3)
    # 오늘 거래된 기록이 없으면 휴장일로 본다 (주말·공휴일)
    return {"time": now_kst().isoformat(timespec="minutes"), "market_open": any(open_flags), "symbols": out}


def fetch_fake(market, seed):
    """테스트용 가짜 시세. 인터넷 없이 프로그램이 잘 돌아가는지 확인할 때만 쓴다."""
    cfg = MARKETS[market]
    rng = random.Random(seed)
    out = {}
    for i, (s, name) in enumerate(cfg["symbols"].items()):
        base = 1000 * (i + 1) * (50 if market == "coin" else 30)
        r2 = random.Random(f"{s}")
        closes = [base]
        for d in range(60 + seed):
            closes.append(closes[-1] * (1 + r2.gauss(0.001, 0.03)))
        price = closes[-1] * (1 + rng.gauss(0, 0.005))
        vols = [r2.uniform(1e6, 3e6) for _ in closes]
        out[s] = _summary(name, round(price, 2), closes, vols)
    return {"time": now_kst().isoformat(timespec="minutes"), "market_open": True, "symbols": out}


def fetch(market, fake_seed=None):
    if fake_seed is not None:
        return fetch_fake(market, fake_seed)
    return fetch_coin() if market == "coin" else fetch_stock()
