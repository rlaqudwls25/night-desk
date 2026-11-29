# night-desk

한국투자증권(KIS) Open API로 미국 주식을 자동매매하는 시스템.

## 시작하기

Python 3.12 이상이 필요하다.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn app.main:app --reload
```

`http://127.0.0.1:8000/health`가 `{"status":"ok","trading_env":"paper"}`를 돌려주면 된다.

## 모의투자와 실전

`TRADING_ENV`가 `paper`면 KIS 모의투자 서버로, `live`면 실전 서버로 붙는다. 기본값은 `paper`다.
`live`는 `LIVE_CONFIRM`에 계좌번호 앞 8자리의 마지막 4자리를 넣어야 시작된다.

## 검사

```bash
pytest
ruff check .
mypy
```

## 진행 단계

- [x] 저장소 초기 세팅
- [x] KIS 클라이언트 (토큰, 잔고, 현재가)
- [ ] 데이터 수집과 지표 (Yahoo·FRED 수집과 지표 계산 완료, DB 저장 남음)
- [ ] 점수, 게이트, 백테스트
- [ ] 주문 실행, 대조, Slack
- [ ] 배포와 모의투자 운영
