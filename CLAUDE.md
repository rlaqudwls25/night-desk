# night-desk

한국투자증권(KIS) Open API로 미국 주식을 자동매매한다. 한국 밤 시간에 사람 없이 돌아간다.

## 구조

- `app/broker/` KIS 클라이언트 (토큰, 호출 제한, 재시도)
- `app/data/` 시세·거시 지표·공매도·실적 일정 수집
- `app/analysis/` 지표, 시장 국면, 종합 점수
- `app/risk/` 게이트, 수량 계산, Claude 게이트
- `app/execution/` 주문, 잔고 대조, 손절·익절
- `app/notify/` Slack
- `backtest/` 는 `analysis`·`risk` 코드를 그대로 불러 쓴다. 백테스트용 로직을 따로 만들지 않는다.

## 하면 안 될 것

- `.env`와 키·토큰·계좌번호 전체를 코드, 로그, Slack 메시지에 남기기
- `TRADING_ENV=live`로 실행하거나 테스트하기 (실전 전환은 사람이 직접 한다)
- 주문 요청의 자동 재시도 (체결·미체결 조회로 상태를 확인한 뒤에만 다시 보낸다)
- `order_intents` 기록 없이 주문 보내기
- Claude 게이트에 거부 이외의 권한 주기 (종목 제안, 수량 증가 금지. 오류면 거부로 처리)
- 승인 없는 의존성 추가

## 컨벤션

- 식별자는 영어, 주석·문구는 한국어. 주석은 한 줄로, 코드에서 읽히지 않는 이유만 쓴다.
- 함수명은 동사로 시작한다.
- 시각은 UTC로 저장하고, 스케줄은 `America/New_York`과 거래소 달력 기준으로 건다.
- 수량 계산, 게이트, 중복 주문 차단은 테스트를 함께 쓴다.

## 명령

- 설치: `pip install -e ".[dev]"`
- 실행: `uvicorn app.main:app --reload`
- 완료 보고 전에 `pytest`, `ruff check .`, `mypy`를 통과시킨다.
