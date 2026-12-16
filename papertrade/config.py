"""실험 조건. 숫자를 바꾸고 싶으면 여기만 고치면 된다."""

START_CASH = 1_000_000  # AI마다, 시장마다 가상 투자금 (원)

# 세 AI는 비슷한 가격대(중간급) 모델로 맞춰 공정하게 비교한다.
# 가격: 입력/출력 100만 토큰당 달러 (2026-12-07 각 회사 가격표 기준)
MODELS = {
    "gpt": {"provider": "openai", "model": "gpt-6.2-sol", "price_in": 2.0, "price_out": 10.0, "label": "GPT"},
    "claude": {"provider": "anthropic", "model": "claude-sonnet-5-5", "price_in": 2.0, "price_out": 10.0, "label": "Claude"},
    "gemini": {"provider": "google", "model": "gemini-3.5-flash", "price_in": 1.5, "price_out": 9.0, "label": "Gemini",
               # 3.5 Flash 서버가 계속 바쁘면 같은 Flash 급 최신 모델로 대신 답하게 함
               "fallbacks": ["gemini-3.6-flash", "gemini-3.8-flash"]},
}

USD_KRW = 1400  # AI 사용료 원화 환산용 대략 환율

MARKETS = {
    "coin": {
        "name": "코인",
        # 업비트 원화마켓 대형 코인 10개 (고정)
        "symbols": {
            "KRW-BTC": "비트코인", "KRW-ETH": "이더리움", "KRW-XRP": "리플", "KRW-SOL": "솔라나",
            "KRW-DOGE": "도지코인", "KRW-ADA": "에이다", "KRW-AVAX": "아발란체", "KRW-LINK": "체인링크",
            "KRW-TRX": "트론", "KRW-SUI": "수이",
        },
        "benchmark": "KRW-BTC",  # 비교 기준: 첫날 비트코인 사서 들고만 있기
        "buy_fee": 0.0005, "sell_fee": 0.0005,  # 업비트 수수료 0.05%
        "slippage": 0.001,  # 체결 가격 차이 0.1% 가정
        "fractional": True,  # 소수점 수량 매수 가능
    },
    "stock": {
        "name": "주식",
        # 코스피 대형주 15개 + 코스피200 ETF (고정)
        "symbols": {
            "005930.KS": "삼성전자", "000660.KS": "SK하이닉스", "373220.KS": "LG에너지솔루션",
            "207940.KS": "삼성바이오로직스", "005380.KS": "현대차", "000270.KS": "기아",
            "068270.KS": "셀트리온", "035420.KS": "NAVER", "035720.KS": "카카오",
            "105560.KS": "KB금융", "055550.KS": "신한지주", "012330.KS": "현대모비스",
            "051910.KS": "LG화학", "006400.KS": "삼성SDI", "028260.KS": "삼성물산",
            "069500.KS": "KODEX 200",
        },
        "benchmark": "069500.KS",  # 비교 기준: 첫날 코스피200 ETF 사서 들고만 있기
        "buy_fee": 0.00015, "sell_fee": 0.00015 + 0.0020,  # 수수료 0.015% + 매도 시 세금 약 0.20%
        "slippage": 0.001,
        "fractional": False,  # 주식은 1주 단위
    },
}

MAX_TOKENS = 16000

# 합동팀: 세 AI가 회의(의견 → 반대·검증 → 의장 결정)해서 운용하는 4번째 선수
TEAM = "team"
TEAM_LABEL = "합동"

# 주식 회차표(한국시간). GitHub 예약이 1~2시간씩 늦어서 30분마다 깨우고,
# 깨어났을 때 "이미 지난 회차 중 아직 안 한 것"이 있으면 그때 한 번만 실행한다.
STOCK_SLOTS = ["09:30", "11:00", "12:30", "14:00"]
STOCK_LAST_ENTRY = "15:20"  # 이 시각 이후엔 장 마감이 가까워 새로 실행하지 않음
STOCK_STAY_FROM = "08:40"  # 종일 대기 모드는 이 시각 이후에 켜졌을 때만 (GitHub 한 번 실행 최대 6시간)
