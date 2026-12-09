"""세 AI에게 똑같은 지시문과 똑같은 시세를 주고 매매 결정을 받아온다."""
import json
import os
import random
import re

import time
import requests

from .config import MAX_TOKENS, MODELS

SYSTEM = """너는 독립적으로 운영되는 AI 투자 운용 담당자다.
최종 목표는 주어진 가상 투자금으로 손실 위험을 관리하면서 최대한 높은 수익률을 달성하는 것이다.

투자 조건
- 가상 투자금으로 하는 모의투자다. 실제 주문은 나가지 않지만 실제 시세로 계산한다.
- 실험 기간은 90일이고, 하루 4번 판단 기회가 있다.
- 투자 종목과 전략은 주어진 종목 목록 안에서 자율적으로 정한다.
- 거래 수수료와 체결 가격 차이가 반영된다.
- 레버리지, 공매도, 차입은 금지다. 가진 현금보다 많이 살 수 없고, 가진 수량보다 많이 팔 수 없다.

운영 원칙
- 거래하지 않고 현금을 들고 있는 것도 허용한다.
- 다른 AI의 판단이나 성과는 참고할 수 없다.
- 지금 주어진 정보만 사용한다. 미래 가격을 안다고 가정하지 않는다.
- 수익률뿐 아니라 최대 손실폭도 관리한다.
- 데이터가 부족하면 무리하게 거래하지 않는다.
- 너의 지난 판단 기록을 보고 전략을 계속 개선한다.

답변 형식
반드시 아래 JSON 하나만 출력한다. 설명 문장은 JSON 안에 넣는다.
{
  "market_view": "지금 시장을 어떻게 보는지 2~3문장",
  "orders": [
    {"symbol": "종목코드", "action": "buy", "amount_krw": 매수할 금액(원), "reason": "이유"},
    {"symbol": "종목코드", "action": "sell", "fraction": 보유수량 중 팔 비율(0~1), "reason": "이유"}
  ],
  "strategy": "지금 쓰고 있는 전략과 다음 판단 때 볼 것 2~3문장"
}
거래하지 않으려면 "orders": [] 로 둔다."""


def build_prompt(market_name, snapshot, account_view, history):
    return (
        f"[{market_name} 모의투자] 현재 시각 {snapshot['time']} (한국시간)\n\n"
        f"## 내 계좌\n{json.dumps(account_view, ensure_ascii=False)}\n\n"
        f"## 내 지난 판단 기록 (최근 순)\n{json.dumps(history, ensure_ascii=False)}\n\n"
        f"## 종목 시세 (price=현재가, chg=등락률%, volume_vs_20d_avg=최근 20일 평균 대비 거래대금 배수, recent_closes=최근 일별 종가)\n"
        f"{json.dumps(snapshot['symbols'], ensure_ascii=False)}\n\n"
        + ("주의: 주식은 1주 단위로만 살 수 있다. amount_krw가 1주 가격(수수료·체결가 차이 0.1% 포함)보다 작으면 "
           "체결되지 않으니, 사려면 1주 가격보다 넉넉하게 잡아라.\n\n" if market_name == "주식" else "")
        + "이번 판단을 JSON으로 답하라."
    )


def _call_openai(model, system, prompt):
    r = requests.post(
        "https://api.openai.com/v1/responses",
        headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY'].strip()}"},
        json={"model": model, "instructions": system, "input": prompt, "max_output_tokens": MAX_TOKENS},
        timeout=300,
    )
    r.raise_for_status()
    j = r.json()
    text = "".join(c.get("text", "") for item in j.get("output", []) if item.get("type") == "message"
                   for c in item.get("content", []) if c.get("type") == "output_text")
    u = j.get("usage", {})
    return text, u.get("input_tokens", 0), u.get("output_tokens", 0)


DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "market_view": {"type": "string"},
        "orders": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "action": {"type": "string", "enum": ["buy", "sell"]},
                "amount_krw": {"type": "number"},
                "fraction": {"type": "number"},
                "reason": {"type": "string"},
            },
            "required": ["symbol", "action", "reason"],
            "additionalProperties": False,
        }},
        "strategy": {"type": "string"},
    },
    "required": ["market_view", "orders", "strategy"],
    "additionalProperties": False,
}


def _call_anthropic(model, system, prompt):
    import anthropic
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"].strip(), timeout=300)
    resp = client.beta.messages.create(
        model=model, max_tokens=MAX_TOKENS, system=system,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": DECISION_SCHEMA}},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        messages=[{"role": "user", "content": prompt}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude가 답변을 거절함")
    text = "".join(b.text for b in resp.content if b.type == "text")
    return text, resp.usage.input_tokens, resp.usage.output_tokens


def _call_google(model, system, prompt):
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"].strip()},
        json={
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": MAX_TOKENS, "responseMimeType": "application/json"},
        },
        timeout=300,
    )
    r.raise_for_status()
    j = r.json()
    parts = j["candidates"][0]["content"]["parts"]
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    u = j.get("usageMetadata", {})
    out_tok = u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)
    return text, u.get("promptTokenCount", 0), out_tok


def _call_fake(ai, snapshot, account_view):
    """키 없이 테스트할 때 쓰는 가짜 AI. 무작위로 사고판다."""
    rng = random.Random(f"{ai}{snapshot['time']}{account_view['cash_krw']}{sum(v['price'] for v in snapshot['symbols'].values())}")
    syms = list(snapshot["symbols"])
    orders = []
    if rng.random() < 0.7:
        orders.append({"symbol": rng.choice(syms), "action": "buy",
                       "amount_krw": int(account_view["cash_krw"] * rng.uniform(0.1, 0.4)), "reason": "테스트 매수"})
    for s in account_view["holdings"]:
        if rng.random() < 0.3:
            orders.append({"symbol": s, "action": "sell", "fraction": 0.5, "reason": "테스트 매도"})
    return json.dumps({"market_view": "가짜 AI 테스트", "orders": orders, "strategy": "무작위"}), 0, 0


def parse_decision(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("JSON 답변을 찾지 못함")
    raw = m.group(0)
    try:
        d = json.loads(raw)
    except json.JSONDecodeError:
        d = json.loads(re.sub(r",\s*([}\]])", r"\1", raw))  # 끝에 붙은 쉼표 같은 작은 실수 정리
    d.setdefault("orders", [])
    return d


LAST_MODEL = None


def decide(ai, market_name, snapshot, account_view, history, fake=False):
    """반환: (결정 dict, 입력토큰, 출력토큰, 원문). 실제로 답한 모델은 LAST_MODEL에 남김"""
    global LAST_MODEL
    m = MODELS[ai]
    if fake:
        text, tin, tout = _call_fake(ai, snapshot, account_view)
        LAST_MODEL = m["model"]
    else:
        prompt = build_prompt(market_name, snapshot, account_view, history)
        fn = {"openai": _call_openai, "anthropic": _call_anthropic, "google": _call_google}[m["provider"]]
        models = [m["model"]] + list(m.get("fallbacks", []))
        last_err = None
        for mi, model in enumerate(models):
            # 기본 모델은 혼잡하면 최대 5번(약 10분) 다시 시도. 대체 모델이 있으면 2번만 해 보고 넘어감
            tries = 5 if len(models) == 1 else (2 if mi < len(models) - 1 else 3)
            for attempt in range(tries):
                try:
                    text, tin, tout = fn(model, SYSTEM, prompt)
                    LAST_MODEL = model
                    return parse_decision(text), tin, tout, text
                except (requests.Timeout, requests.ConnectionError, requests.HTTPError) as e:
                    last_err = e
                    code = getattr(getattr(e, "response", None), "status_code", None)
                    retryable = code is None or code == 429 or code >= 500
                    if not retryable:
                        break  # 이 모델은 안 됨(예: 404) → 다음 대체 모델
                    if attempt < tries - 1:
                        time.sleep(60 * (attempt + 1))
            print(f"{ai}: {model} 실패 ({last_err}), 다음 모델 시도" if mi < len(models) - 1 else f"{ai}: {model} 실패")
        raise last_err
    return parse_decision(text), tin, tout, text


def key_present(ai):
    env = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "google": "GEMINI_API_KEY"}
    return bool(os.environ.get(env[MODELS[ai]["provider"]]))
