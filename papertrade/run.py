"""한 번 실행 = 한 번의 판단 시점.
사용법: python -m papertrade.run coin      (실제 시세 + 키가 있는 AI만)
        python -m papertrade.run stock
        python -m papertrade.run coin --fake 3   (테스트: 가짜 시세 + 가짜 AI)"""
import argparse
import subprocess
import time
from datetime import datetime
from zoneinfo import ZoneInfo
import os
import traceback

from . import data, export, llm, report
from .config import MARKETS, MODELS, STOCK_LAST_ENTRY, STOCK_SLOTS, STOCK_STAY_FROM, TEAM, USD_KRW
from .engine import Book

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def failed_last_run(market, data_dir=None):
    """가장 최근 회차에서 쉰 AI 목록과 그 회차 시각"""
    book = Book(data_dir or os.path.join(ROOT, "data"), market)
    rows = book.read_jsonl("decisions.jsonl")
    if not rows:
        return None, []
    last = max(r["time"] for r in rows)
    return last, [r["ai"] for r in rows if r["time"] == last and r.get("error") and not r.get("makeup_of")]


def due_slot(market, now_iso, data_dir=None):
    """주식 회차표 확인: 지금 해야 할 회차 이름을 돌려주고, 없으면 None.
    가장 최근에 지난 회차를 오늘 아직 안 했을 때만 실행(늦게 깨어나 두 회차가 밀려도 한 번만)."""
    day, hm = now_iso[:10], now_iso[11:16]
    if hm > STOCK_LAST_ENTRY:
        return None
    passed = [s for s in STOCK_SLOTS if s <= hm]
    if not passed:
        return None
    slot = passed[-1]
    book = Book(data_dir or os.path.join(ROOT, "data"), market)
    done = any(r["time"][:10] == day and r["time"][11:16] >= slot and not r.get("makeup_of")
               for r in book.read_jsonl("decisions.jsonl"))
    return None if done else slot


def meeting(book, market, snap, prices, fake, makeup_of=None):
    """합동팀 회의: ① 세 AI의 이번 회차 의견 → ② 반대·검증(돌아가며) → ③ 의장 결정(돌아가며) → 합동 계좌에서 매매"""
    name = MARKETS[market]["name"]
    decs = book.read_jsonl("decisions.jsonl")
    src_time = makeup_of or snap["time"]
    ops = [d for d in decs if d["time"] == src_time and d["ai"] in MODELS and not d.get("error")]
    if makeup_of:  # 보충 실행에서 개인 의견도 새로 받았으면 그것도 포함
        ops += [d for d in decs if d["time"] == snap["time"] and d["ai"] in MODELS and not d.get("error")
                and d["ai"] not in {o["ai"] for o in ops}]
    opinions = [{"ai": d["ai"], "name": MODELS[d["ai"]]["label"], "market_view": d.get("market_view"),
                 "orders": d.get("orders"), "strategy": d.get("strategy")} for d in ops]
    row = {"time": snap["time"], "ai": TEAM, "model": "meeting"}
    if makeup_of:
        row["makeup_of"] = makeup_of
    acc = book.state["accounts"][TEAM]
    avail = [a for a in MODELS if fake or llm.key_present(a)]
    n = sum(1 for d in decs if d["ai"] == TEAM)  # 지금까지 회의 수 → 역할 돌리기
    order = list(MODELS)
    critic = order[n % 3]
    chair_ai = order[(n + 1) % 3]
    if critic not in avail or chair_ai not in avail or chair_ai == critic:
        pool = [a for a in order if a in avail]
        critic, chair_ai = (pool + pool)[n % max(1, len(pool))], (pool + pool)[(n % max(1, len(pool))) + 1]
    row.update({"critic": critic, "chair": chair_ai,
                "opinions_from": [o["ai"] for o in opinions]})
    cost = 0.0
    by_ai = {}  # AI별 회의 비용(원) — 검증·의장 몫을 따로 기록
    try:
        if len(opinions) < 2:
            raise RuntimeError(f"의견이 {len(opinions)}개뿐이라 회의를 열지 않음")
        if not book.state.get("team_started"):
            book.state["team_started"] = snap["time"]
        try:
            crit, tin, tout = llm.critique(critic, name, snap, opinions, fake=fake)
            m = MODELS[critic]
            c1 = (tin * m["price_in"] + tout * m["price_out"]) / 1e6
            cost += c1
            by_ai[critic] = by_ai.get(critic, 0) + c1
            row["critique"] = crit
            row["critic_model"] = llm.LAST_MODEL
        except Exception as e:  # 검증이 실패해도 의장은 결정하되, 실패 사실을 남김
            row["critique"] = {"checks": [], "risks": "", "summary": f"검증 실패: {type(e).__name__}"}
            row["critic_error"] = f"{type(e).__name__}: {e}"
            traceback.print_exc()
        d, tin, tout = llm.chair(chair_ai, name, snap, book.view(TEAM, prices), book.history(TEAM),
                                 opinions, critic, row["critique"], fake=fake)
        m = MODELS[chair_ai]
        c2 = (tin * m["price_in"] + tout * m["price_out"]) / 1e6
        cost += c2
        by_ai[chair_ai] = by_ai.get(chair_ai, 0) + c2
        row["chair_model"] = llm.LAST_MODEL
        acc["calls"] += 1
        filled, rejected = book.execute(TEAM, d, prices, snap["time"])
        row.update({"market_view": d.get("market_view"), "strategy": d.get("strategy"), "adopted": d.get("adopted"),
                    "orders": d.get("orders"), "filled": len(filled), "rejected": rejected})
    except Exception as e:
        acc["errors"] += 1
        row["error"] = f"{type(e).__name__}: {e}"
        traceback.print_exc()
    acc["cost_usd"] = round(acc["cost_usd"] + cost, 6)
    row["cost_krw"] = round(cost * USD_KRW, 1)
    row["cost_by_ai_krw"] = {a: round(v * USD_KRW, 1) for a, v in by_ai.items()}
    row["value_after"] = round(book.value(TEAM, prices))
    book.log_decision(row)
    print(f"team (검증 {critic}, 의장 {chair_ai}): {row.get('error') or str(row.get('filled')) + '건 체결'} / 평가액 {row['value_after']:,}원")


def run(market, fake_seed=None, data_dir=None, makeup=False, force=False, now_iso=None):
    """makeup=True면 바로 전 회차에 쉰 AI만 다시 돌린다(보충 실행).
    주식은 회차표(STOCK_SLOTS)에 따라 할 회차가 있을 때만 실행한다(force=True면 무시)."""
    data_dir = data_dir or os.path.join(ROOT, "data")
    if market == "stock" and fake_seed is None and not makeup and not force:
        now_iso = now_iso or datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%dT%H:%M")
        slot = due_slot(market, now_iso, data_dir)
        if not slot:
            print(f"stock: 지금({now_iso[11:16]})은 할 회차가 없음 (회차표 {STOCK_SLOTS}, 이미 했거나 아직 이름)")
            return
        print(f"stock: {slot} 회차 실행")
    only, makeup_of = None, None
    if makeup:
        makeup_of, only = failed_last_run(market, data_dir)
        if not only:
            print("보충할 AI 없음")
            return
        print(f"보충 실행: {makeup_of} 회차에 쉰 {only}")
    for env in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):  # 키 모양만 확인 (내용은 출력 안 함)
        v = os.environ.get(env, "").strip()
        print(f"{env}: {'없음' if not v else v[:7] + '... (' + str(len(v)) + '자)'}")
    fake = fake_seed is not None
    if not fake and not any(llm.key_present(ai) for ai in MODELS):
        print("API 키가 하나도 없어서 실행하지 않음 (키를 넣으면 그때부터 실험 시작)")
        return
    snap = data.fetch(market, fake_seed)
    t = snap["time"][11:16]
    if market == "stock" and fake_seed is None and not ("09:00" <= t <= "15:25"):
        print(f"stock: 지금({t})은 정규장 시간이 아니라 건너뜀 (장 마감 뒤 가격으로 사는 일 방지)")
        return
    if not snap["market_open"]:
        print(f"{market}: 오늘은 장이 열리지 않아 건너뜀")
        return
    prices = {s: v["price"] for s, v in snap["symbols"].items()}
    book = Book(data_dir, market)
    book.start_benchmark(prices, snap["time"])
    for ai, m in MODELS.items():
        if only is not None and ai not in only:
            continue
        if not fake and not llm.key_present(ai):
            print(f"{ai}: API 키가 없어 건너뜀")
            continue
        acc = book.state["accounts"][ai]
        row = {"time": snap["time"], "ai": ai, "model": m["model"]}
        if makeup_of:
            row["makeup_of"] = makeup_of
        try:
            d, tin, tout, raw = llm.decide(ai, MARKETS[market]["name"], snap, book.view(ai, prices),
                                           book.history(ai), fake=fake)
            row["model"] = llm.LAST_MODEL or m["model"]
            cost = (tin * m["price_in"] + tout * m["price_out"]) / 1e6
            acc["cost_usd"] = round(acc["cost_usd"] + cost, 6)
            acc["calls"] += 1
            filled, rejected = book.execute(ai, d, prices, snap["time"])
            row.update({"market_view": d.get("market_view"), "strategy": d.get("strategy"),
                        "orders": d.get("orders"), "filled": len(filled), "rejected": rejected,
                        "tokens_in": tin, "tokens_out": tout, "cost_krw": round(cost * USD_KRW, 1)})
        except Exception as e:  # 한 AI가 실패해도 다른 AI는 계속 진행
            acc["errors"] += 1
            row.update({"error": f"{type(e).__name__}: {e}"})
            traceback.print_exc()
        row["value_after"] = round(book.value(ai, prices))
        book.log_decision(row)
        print(f"{ai}: {row.get('error') or str(row['filled']) + '건 체결'} / 평가액 {row['value_after']:,}원")
    if only is None or TEAM in only:
        meeting(book, market, snap, prices, fake, makeup_of)
    book.log_equity(snap["time"], prices)
    book.save()
    report.build(data_dir)
    export.write(data_dir=data_dir)
    export.write_runs(data_dir=data_dir)


def _now_kst():
    return datetime.now(ZoneInfo("Asia/Seoul"))


def stay(market, save_cmd=None, max_minutes=350):
    """주식 종일 대기 모드: 한 번 켜지면 회차표 시각마다 거래하고, 마지막 회차 뒤 끝난다.
    회차마다 바로 저장(save_cmd)해서 중간에 꺼져도 기록이 남는다."""
    start = time.time()
    hm = _now_kst().strftime("%H:%M")
    if hm < STOCK_STAY_FROM:
        print(f"stay: 지금({hm})은 너무 일러서 종료 (6시간 제한 때문에 {STOCK_STAY_FROM} 이후에만 종일 대기)")
        return
    while True:
        now = _now_kst()
        iso = now.strftime("%Y-%m-%dT%H:%M")
        if due_slot(market, iso):
            run(market, now_iso=iso)
            if save_cmd:
                subprocess.run(save_cmd, shell=True, check=False)
            if failed_last_run(market)[1] and (time.time() - start) / 60 < max_minutes - 45:
                print("쉰 AI가 있어 30분 뒤 보충 실행")
                time.sleep(1800)
                run(market, makeup=True)
                if save_cmd:
                    subprocess.run(save_cmd, shell=True, check=False)
        now = _now_kst()
        hm = now.strftime("%H:%M")
        nxt = [s for s in STOCK_SLOTS if s > hm]
        if not nxt:
            print("stay: 오늘 회차 끝")
            return
        h, m = map(int, nxt[0].split(":"))
        target = now.replace(hour=h, minute=m, second=5, microsecond=0)
        wait = (target - now).total_seconds()
        if (time.time() - start + wait) / 60 > max_minutes - 15:
            print(f"stay: {nxt[0]} 회차까지 기다리면 실행 시간 제한을 넘어서 종료 (다음 예약 실행이 이어받음)")
            return
        print(f"stay: {nxt[0]} 회차까지 {int(wait // 60)}분 대기")
        time.sleep(max(0, wait))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("market", choices=list(MARKETS))
    p.add_argument("--fake", type=int, default=None, help="테스트용 가짜 시세 번호")
    p.add_argument("--data-dir", default=None)
    p.add_argument("--makeup", action="store_true", help="바로 전 회차에 쉰 AI만 다시 실행")
    p.add_argument("--force", action="store_true", help="주식 회차표를 무시하고 지금 바로 실행(수동 실행용)")
    p.add_argument("--stay", action="store_true", help="주식: 종일 대기하며 회차표대로 실행")
    p.add_argument("--save-cmd", default=None, help="회차마다 실행할 저장 명령")
    p.add_argument("--any-failed", action="store_true", help="바로 전 회차에 쉰 AI가 있으면 1, 없으면 0 출력")
    a = p.parse_args()
    if a.any_failed:
        print(1 if failed_last_run(a.market, a.data_dir)[1] else 0)
        return
    if a.stay:
        stay(a.market, a.save_cmd)
        return
    run(a.market, a.fake, a.data_dir, makeup=a.makeup, force=a.force)


if __name__ == "__main__":
    main()
