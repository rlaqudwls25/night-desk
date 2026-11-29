# night-desk

한국투자증권(KIS) Open API로 미국 주식을 자동매매하는 시스템.

## 시작하기

Python 3.14가 필요하다. 서버 이미지와 같은 버전이다.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn app.main:app --reload
```

`http://127.0.0.1:8000/health`가 `{"status":"ok","trading_env":"paper"}`를 돌려주면 된다.

## 의존성 버전 고정

`constraints.txt`가 설치되는 버전을 고정한다. Docker 이미지는 이 파일대로 설치하므로 PC에서 확인한 버전이 서버에도 들어간다.
의존성을 바꾼 뒤에는 테스트를 통과시키고 아래 명령으로 다시 만든다.

```bash
pip freeze --exclude-editable > constraints.txt
```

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
