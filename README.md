# AI 주식·코인 모의투자 리그

GPT, Claude, Gemini에게 각각 가상 100만 원(주식 100만 원, 코인 100만 원)을 주고
실제 시세로 투자를 시켜서 누가 잘하는지 비교하는 실험이다. **실제 돈과 실제 주문은 전혀 없다.**

## 실험 조건
- 세 AI에게 똑같은 지시문, 똑같은 시세 정보를 준다. 서로의 판단은 볼 수 없다.
- 코인: 업비트 대형 코인 10개, 하루 4번 (한국시간 03·09·15·21시)
- 주식: 코스피 대형주 15개 + KODEX 200, 평일 장중 4번 (09:30·11:30·13:30·15:00). 휴장일은 자동으로 건너뜀.
- 수수료, 매도 세금, 체결 가격 차이(0.1%)를 반영한다. 레버리지·공매도 금지.
- 비교 기준: 첫날 비트코인 / KODEX 200을 사서 그냥 들고 있기
- 모델: GPT `gpt-6.2-sol`, Claude `claude-sonnet-5-5`, Gemini `gemini-3.5-flash` (비슷한 가격대, Gemini는 무료 한도로 시작 가능)
- 조건 바꾸기: `papertrade/config.py`

## 결과 보기
- 휴대폰 화면: `docs/index.html` (GitHub Pages 주소)
- 요약표: `RESULTS.md`
- 원본 기록 (고치지 않고 덧붙이기만 함): `data/coin/`, `data/stock/`
  - `decisions.jsonl` AI의 판단과 이유, `trades.jsonl` 거래, `equity.jsonl` 평가액 변화

## 직접 실행
```
pip install -r requirements.txt
python -m papertrade.run coin --fake 1 --data-dir /tmp/test   # 키 없이 가짜로 테스트
OPENAI_API_KEY=... python -m papertrade.run coin               # 실제 시세 + 키 있는 AI만
```
키가 없는 AI는 자동으로 건너뛴다. 그래서 GPT 키만 먼저 넣고 시작해도 된다.

## 참고
- 주식 시세는 야후 파이낸스 무료 데이터라 15~20분 늦을 수 있다.
- 모의투자 결과가 좋아도 실제 투자에서 같은 결과가 나온다는 보장은 없다.
