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


def _call_openai(model, system, prompt, schema=None):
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


def _call_anthropic(model, system, prompt, schema=None):
    import anthropic
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"].strip(), timeout=300)
    resp = client.beta.messages.create(
        model=model, max_tokens=MAX_TOKENS, system=system,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema or DECISION_SCHEMA}},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        messages=[{"role": "user", "content": prompt}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude가 답변을 거절함")
    text = "".join(b.text for b in resp.content if b.type == "text")
    return text, resp.usage.input_tokens, resp.usage.output_tokens


def _call_google(model, system, prompt, schema=None):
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


def ask(ai, system, prompt, schema=None):
    """한 AI에게 묻기. 서버가 바쁘면 다시 묻고, 그래도 안 되면 대체 모델로. 반환: (원문, 입력토큰, 출력토큰)
    실제로 답한 모델은 LAST_MODEL에 남김"""
    global LAST_MODEL
    m = MODELS[ai]
    fn = {"openai": _call_openai, "anthropic": _call_anthropic, "google": _call_google}[m["provider"]]
    models = [m["model"]] + list(m.get("fallbacks", []))
    last_err = None
    for mi, model in enumerate(models):
        # 기본 모델은 혼잡하면 최대 5번(약 10분) 다시 시도. 대체 모델이 있으면 2번만 해 보고 넘어감
        tries = 5 if len(models) == 1 else (2 if mi < len(models) - 1 else 3)
        for attempt in range(tries):
            try:
                text, tin, tout = fn(model, system, prompt, schema)
                LAST_MODEL = model
                return text, tin, tout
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


def decide(ai, market_name, snapshot, account_view, history, fake=False):
    """반환: (결정 dict, 입력토큰, 출력토큰, 원문)"""
    global LAST_MODEL
    if fake:
        text, tin, tout = _call_fake(ai, snapshot, account_view)
        LAST_MODEL = MODELS[ai]["model"]
    else:
        text, tin, tout = ask(ai, SYSTEM, build_prompt(market_name, snapshot, account_view, history))
    return parse_decision(text), tin, tout, text


# ---------------- 합동팀 회의 ----------------
CRITIC_SYSTEM = """너는 AI 세 명(GPT, Claude, Gemini)이 함께 운용하는 '합동팀' 모의투자 회의의 반대·검증 담당이다.
세 AI가 이번 회차에 낸 의견(시장 판단과 매매 이유)을 실제 시세 숫자와 하나하나 맞춰 본다.
- 숫자가 틀렸거나, 근거 없이 단정하거나, 위험을 빠뜨린 부분을 구체적으로 짚는다.
- 누구 편도 들지 않는다. 맞는 의견은 맞다고 한다. 네 의견이라도 똑같이 검증한다.
- 미래 가격을 안다고 가정하지 않는다.
반드시 아래 JSON 하나만 출력한다.
{
  "checks": [{"ai": "gpt|claude|gemini", "verdict": "근거 충분|일부 문제|근거 부족", "comment": "숫자를 들어 1~2문장"}],
  "risks": "합동팀이 특히 조심할 위험 1~2문장",
  "summary": "의장에게 주는 한 줄 요약"
}"""

CRITIC_SCHEMA = {
    "type": "object",
    "properties": {
        "checks": {"type": "array", "items": {"type": "object", "properties": {
            "ai": {"type": "string"}, "verdict": {"type": "string"}, "comment": {"type": "string"}},
            "required": ["ai", "verdict", "comment"], "additionalProperties": False}},
        "risks": {"type": "string"},
        "summary": {"type": "string"},
    },
    "required": ["checks", "risks", "summary"],
    "additionalProperties": False,
}

CHAIR_SYSTEM = SYSTEM.replace("너는 독립적으로 운영되는 AI 투자 운용 담당자다.",
    "너는 AI 세 명(GPT, Claude, Gemini)이 함께 운용하는 '합동팀' 계좌의 이번 회차 의장이다. "
    "세 AI의 의견과 반대·검증 담당의 지적을 모두 따져 보고 합동팀 계좌의 최종 매매를 정한다. "
    "다수결이 아니라 근거가 탄탄한 쪽을 따르고, 검증에서 문제가 지적된 주장은 그대로 따르지 않는다. "
    "네 개인 의견이라고 더 쳐주지 않는다.").replace(
    "- 다른 AI의 판단이나 성과는 참고할 수 없다.\n", "").replace(
    '"strategy": "지금 쓰고 있는 전략과 다음 판단 때 볼 것 2~3문장"',
    '"strategy": "지금 쓰고 있는 전략과 다음 판단 때 볼 것 2~3문장",\n  "adopted": "어느 AI의 어떤 의견을 받아들이고 버렸는지와 그 이유 2~3문장"')

CHAIR_SCHEMA = json.loads(json.dumps(DECISION_SCHEMA))
CHAIR_SCHEMA["properties"]["adopted"] = {"type": "string"}
CHAIR_SCHEMA["required"] = CHAIR_SCHEMA["required"] + ["adopted"]


def _opinions_text(opinions):
    return json.dumps(opinions, ensure_ascii=False)


def critique(ai, market_name, snapshot, opinions, fake=False):
    global LAST_MODEL
    if fake:
        LAST_MODEL = MODELS[ai]["model"]
        d = {"checks": [{"ai": o["ai"], "verdict": "근거 충분", "comment": "테스트"} for o in opinions],
             "risks": "테스트", "summary": "테스트 요약"}
        return d, 0, 0
    prompt = (f"[{market_name} 합동팀 회의 · 검증] 현재 시각 {snapshot['time']} (한국시간)\n\n"
              f"## 세 AI의 이번 회차 의견\n{_opinions_text(opinions)}\n\n"
              f"## 종목 시세 (price=현재가, chg=등락률%, volume_vs_20d_avg=최근 20일 평균 대비 거래대금 배수, recent_closes=최근 일별 종가)\n"
              f"{json.dumps(snapshot['symbols'], ensure_ascii=False)}\n\n검증 결과를 JSON으로 답하라.")
    text, tin, tout = ask(ai, CRITIC_SYSTEM, prompt, CRITIC_SCHEMA)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("검증 JSON을 찾지 못함")
    return json.loads(m.group(0)), tin, tout


def chair(ai, market_name, snapshot, team_view, team_history, opinions, critic_ai, crit, fake=False):
    global LAST_MODEL
    if fake:
        d, tin, tout, _ = decide(ai, market_name, snapshot, team_view, team_history, fake=True)
        d["adopted"] = "테스트"
        return d, tin, tout
    prompt = (f"[{market_name} 합동팀 회의 · 의장 결정] 현재 시각 {snapshot['time']} (한국시간)\n\n"
              f"## 합동팀 계좌\n{json.dumps(team_view, ensure_ascii=False)}\n\n"
              f"## 합동팀 지난 결정 기록 (최근 순)\n{json.dumps(team_history, ensure_ascii=False)}\n\n"
              f"## 세 AI의 이번 회차 의견 (각자 자기 계좌 기준으로 낸 의견이다. 합동팀 계좌에 맞게 금액을 다시 정하라)\n"
              f"{_opinions_text(opinions)}\n\n"
              f"## 반대·검증 담당({MODELS[critic_ai]['label']})의 지적\n{json.dumps(crit, ensure_ascii=False)}\n\n"
              f"## 종목 시세 (price=현재가, chg=등락률%, volume_vs_20d_avg=최근 20일 평균 대비 거래대금 배수, recent_closes=최근 일별 종가)\n"
              f"{json.dumps(snapshot['symbols'], ensure_ascii=False)}\n\n"
              + ("주의: 주식은 1주 단위로만 살 수 있다. amount_krw가 1주 가격(수수료·체결가 차이 0.1% 포함)보다 작으면 "
                 "체결되지 않으니, 사려면 1주 가격보다 넉넉하게 잡아라.\n\n" if market_name == "주식" else "")
              + "합동팀의 최종 결정을 JSON으로 답하라.")
    text, tin, tout = ask(ai, CHAIR_SYSTEM, prompt, CHAIR_SCHEMA)
    return parse_decision(text), tin, tout


def key_present(ai):
    env = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "google": "GEMINI_API_KEY"}
    return bool(os.environ.get(env[MODELS[ai]["provider"]]))
