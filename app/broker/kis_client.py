import hashlib
import json
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.broker.models import Holding, PriceExchange, Quote
from app.config import Settings

KST = ZoneInfo("Asia/Seoul")
TOKEN_PATH = "/oauth2/tokenP"
PRICE_PATH = "/uapi/overseas-price/v1/quotations/price"
BALANCE_PATH = "/uapi/overseas-stock/v1/trading/inquire-balance"
PRICE_TR_ID = "HHDFS00000300"
BALANCE_TR_ID = "TTTS3012R"

# 모의투자는 호출 한도가 낮아 간격을 넓게 둔다.
MIN_INTERVAL_SECONDS = {"paper": 0.6, "live": 0.1}
# 모의투자 잔고는 거래소별로 따로 조회해야 하고, 실전은 NASD가 미국 전체다.
BALANCE_EXCHANGES = {"paper": ("NASD", "NYSE", "AMEX"), "live": ("NASD",)}

RATE_LIMIT_CODE = "EGW00201"
TOKEN_ERROR_CODES = {"EGW00121", "EGW00123"}
MAX_ATTEMPTS = 3
MAX_BALANCE_PAGES = 20
TOKEN_REFRESH_MARGIN = timedelta(hours=1)
# 발급이 1분에 1회로 제한되므로, 방금 받은 토큰의 만료가 가까워도 곧바로 다시 받지 않는다.
TOKEN_REISSUE_COOLDOWN_SECONDS = 600.0


class KisError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


class KisClient:
    def __init__(
        self,
        settings: Settings,
        *,
        http: httpx.Client | None = None,
        token_path: Path | None = None,
        min_interval: float | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        app_key = settings.kis_app_key.get_secret_value()
        if not app_key or not settings.kis_app_secret.get_secret_value():
            raise KisError("CONFIG", "KIS_APP_KEY와 KIS_APP_SECRET을 .env에 입력해 주세요.")
        account = settings.kis_account_no.get_secret_value()
        cano, _, product = account.partition("-")
        if not (len(cano) == 8 and len(product) == 2 and cano.isdigit() and product.isdigit()):
            raise KisError("CONFIG", "KIS_ACCOUNT_NO를 12345678-01 형식으로 입력해 주세요.")

        self._settings = settings
        self._cano = cano
        self._product = product
        self._key_id = make_key_id(app_key, account)
        self._http = http or httpx.Client(base_url=settings.kis_base_url, timeout=10.0)
        self._token_path = token_path or Path(".cache") / f"kis_token_{settings.trading_env}.json"
        self._min_interval = (
            MIN_INTERVAL_SECONDS[settings.trading_env] if min_interval is None else min_interval
        )
        self._sleep = sleep
        # 스케줄러의 여러 작업이 한 클라이언트를 같이 써도 호출 간격과 토큰 발급이 겹치지 않게 한다.
        self._lock = threading.RLock()
        self._last_call = 0.0
        self._last_issue = float("-inf")
        self._token: str | None = None
        self._token_expires_at: datetime | None = None

    def get_price(self, symbol: str, exchange: PriceExchange) -> Quote:
        body, _ = self._get(PRICE_PATH, PRICE_TR_ID, {"AUTH": "", "EXCD": exchange, "SYMB": symbol})
        output = body.get("output")
        if not isinstance(output, dict):
            raise KisError("PARSE", "현재가 응답 형식이 예상과 다릅니다.")
        # 없는 종목이면 KIS가 오류 대신 빈 값을 돌려준다.
        last = to_decimal(output.get("last"))
        if last <= 0:
            raise KisError("NO_PRICE", f"{exchange} {symbol}의 현재가를 찾지 못했습니다.")
        return Quote(
            symbol=symbol,
            last=last,
            prev_close=to_decimal(require_field(output, "base")),
            volume=to_int(require_field(output, "tvol")),
        )

    def get_balance(self) -> list[Holding]:
        # 거래소별 조회가 같은 종목을 겹쳐 돌려줘도 한 번만 센다.
        holdings: dict[tuple[str, str], Holding] = {}
        for exchange in BALANCE_EXCHANGES[self._settings.trading_env]:
            for holding in self._get_balance_of(exchange):
                holdings[(holding.exchange, holding.symbol)] = holding
        return list(holdings.values())

    def _get_balance_of(self, exchange: str) -> list[Holding]:
        holdings: list[Holding] = []
        fk, nk, tr_cont = "", "", ""
        for _ in range(MAX_BALANCE_PAGES):
            body, next_cont = self._get(
                BALANCE_PATH,
                BALANCE_TR_ID,
                {
                    "CANO": self._cano,
                    "ACNT_PRDT_CD": self._product,
                    "OVRS_EXCG_CD": exchange,
                    "TR_CRCY_CD": "USD",
                    "CTX_AREA_FK200": fk,
                    "CTX_AREA_NK200": nk,
                },
                tr_cont,
            )
            # 항목 이름이 바뀌면 "보유 없음"으로 읽히므로 없는 경우는 오류로 올린다.
            rows = require_field(body, "output1", allow_empty=True)
            for row in rows if isinstance(rows, list) else [rows]:
                if not isinstance(row, dict):
                    raise KisError("PARSE", "잔고 응답 형식이 예상과 다릅니다.")
                holding = to_holding(row)
                if holding.quantity > 0:
                    holdings.append(holding)
            if next_cont not in ("M", "F"):
                return holdings
            fk = str(body.get("ctx_area_fk200", ""))
            nk = str(body.get("ctx_area_nk200", ""))
            tr_cont = "N"
        raise KisError(
            "PAGING", f"{exchange} 잔고가 {MAX_BALANCE_PAGES}쪽을 넘어 조회를 멈췄습니다."
        )

    def _get(
        self, path: str, tr_id: str, params: dict[str, str], tr_cont: str = ""
    ) -> tuple[dict[str, Any], str]:
        # 조회 요청만 자동 재시도한다. 주문은 이 함수를 쓰지 않는다.
        attempt = 0
        reissued = False
        while True:
            self._throttle()
            try:
                response = self._http.get(
                    path, headers=self._build_headers(tr_id, tr_cont), params=params
                )
            except httpx.TransportError as error:
                failure = KisError("NETWORK", type(error).__name__)
            else:
                body = parse_body(response)
                code = str(body.get("msg_cd", ""))
                status = response.status_code
                if status == 200 and body.get("rt_cd") == "0":
                    return body, response.headers.get("tr_cont", "")
                if code in TOKEN_ERROR_CODES and not reissued:
                    # 토큰 재발급은 시도 횟수에 넣지 않아야 새 토큰으로 한 번은 다시 부른다.
                    self._issue_token()
                    reissued = True
                    continue
                failure = KisError(code or f"HTTP{status}", str(body.get("msg1", "")).strip())
                unexplained = not code and (status == 429 or status >= 500)
                retryable = code == RATE_LIMIT_CODE or unexplained
                if not retryable:
                    raise failure
            attempt += 1
            if attempt >= MAX_ATTEMPTS:
                raise failure
            self._sleep(0.5 * 2 ** (attempt - 1))

    def _build_headers(self, tr_id: str, tr_cont: str) -> dict[str, str]:
        return {
            "content-type": "application/json; charset=utf-8",
            "authorization": f"Bearer {self._get_token()}",
            "appkey": self._settings.kis_app_key.get_secret_value(),
            "appsecret": self._settings.kis_app_secret.get_secret_value(),
            "tr_id": self._resolve_tr_id(tr_id),
            "tr_cont": tr_cont,
            "custtype": "P",
        }

    def _resolve_tr_id(self, tr_id: str) -> str:
        # 모의투자는 T·J·C로 시작하는 거래 ID의 첫 글자를 V로 바꿔 쓴다.
        if not self._settings.is_live and tr_id[0] in ("T", "J", "C"):
            return "V" + tr_id[1:]
        return tr_id

    def _throttle(self) -> None:
        with self._lock:
            wait = self._min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                self._sleep(wait)
            self._last_call = time.monotonic()

    def _get_token(self) -> str:
        with self._lock:
            if self._token is None:
                self._load_token()
            if self._needs_token():
                self._issue_token()
            assert self._token is not None
            return self._token

    def _needs_token(self) -> bool:
        if self._token is None or self._token_expires_at is None:
            return True
        remaining = self._token_expires_at - datetime.now(KST)
        if remaining <= timedelta(0):
            return True
        if remaining < TOKEN_REFRESH_MARGIN:
            return time.monotonic() - self._last_issue > TOKEN_REISSUE_COOLDOWN_SECONDS
        return False

    def _load_token(self) -> None:
        self._token = None
        self._token_expires_at = None
        try:
            saved = json.loads(self._token_path.read_text())
            # 키나 계좌를 바꾼 뒤에는 예전 토큰을 쓰지 않는다.
            if saved["key_id"] != self._key_id:
                return
            expires_at = datetime.fromisoformat(saved["expires_at"])
            if expires_at.tzinfo is None:
                return
            self._token = str(saved["access_token"])
            self._token_expires_at = expires_at
        except (OSError, ValueError, KeyError, TypeError):
            # 파일이 없거나 깨졌으면 새로 발급받는다.
            return

    def _issue_token(self) -> None:
        with self._lock:
            try:
                response = self._http.post(
                    TOKEN_PATH,
                    json={
                        "grant_type": "client_credentials",
                        "appkey": self._settings.kis_app_key.get_secret_value(),
                        "appsecret": self._settings.kis_app_secret.get_secret_value(),
                    },
                )
            except httpx.TransportError as error:
                raise KisError(
                    "NETWORK", f"토큰 발급 요청에 실패했습니다. ({type(error).__name__})"
                ) from None
            body = parse_body(response)
            token = body.get("access_token")
            expires = body.get("access_token_token_expired")
            if response.status_code != 200 or not token or not expires:
                raise KisError(
                    str(body.get("error_code") or f"HTTP{response.status_code}"),
                    str(body.get("error_description") or "토큰 발급에 실패했습니다."),
                )
            try:
                expires_at = datetime.strptime(str(expires), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                raise KisError("PARSE", "토큰 만료 시각의 형식이 예상과 다릅니다.") from None
            expires_at = expires_at.replace(tzinfo=KST)
            if expires_at <= datetime.now(KST):
                raise KisError(
                    "TOKEN", "발급된 토큰이 이미 만료 상태입니다. 이 컴퓨터의 시계를 확인해 주세요."
                )
            self._token = str(token)
            self._token_expires_at = expires_at
            self._last_issue = time.monotonic()
            self._save_token()

    def _save_token(self) -> None:
        assert self._token is not None and self._token_expires_at is not None
        self._token_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "key_id": self._key_id,
            "access_token": self._token,
            "expires_at": self._token_expires_at.isoformat(),
        }
        fd = os.open(self._token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        # 이미 있던 파일이면 생성 권한이 적용되지 않으므로 다시 좁힌다.
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as file:
            json.dump(payload, file)


def make_key_id(app_key: str, account: str) -> str:
    # 토큰이 어느 키·계좌의 것인지 구분하는 값. 원문을 되찾을 수 없게 해시로 둔다.
    return hashlib.sha256(f"{app_key}:{account}".encode()).hexdigest()[:16]


def parse_body(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def to_decimal(value: object) -> Decimal:
    text = "" if value is None else str(value).strip()
    if not text:
        return Decimal("0")
    # 숫자가 아닌 값을 0으로 넘기면 수량·손익 계산이 조용히 틀어진다.
    try:
        number = Decimal(text)
    except InvalidOperation:
        number = Decimal("NaN")
    if not number.is_finite():
        raise KisError("PARSE", f"숫자가 아닌 값을 받았습니다. ({text[:20]})")
    return number


def to_int(value: object) -> int:
    number = to_decimal(value)
    # 소수 수량을 잘라 내면 0주가 되어 보유 종목이 사라진다.
    if number != number.to_integral_value():
        raise KisError("PARSE", f"정수가 아닌 수량을 받았습니다. ({number})")
    return int(number)


def require_field(row: dict[str, Any], key: str, *, allow_empty: bool = False) -> Any:
    # 항목 이름이 바뀌거나 값이 비면 0으로 읽히므로 오류로 올린다.
    if key not in row or row[key] is None:
        raise KisError("PARSE", f"응답에 {key} 항목이 없습니다.")
    if not allow_empty and str(row[key]).strip() == "":
        raise KisError("PARSE", f"응답의 {key} 항목이 비어 있습니다.")
    return row[key]


def to_holding(row: dict[str, Any]) -> Holding:
    return Holding(
        symbol=str(require_field(row, "ovrs_pdno")),
        name=str(row.get("ovrs_item_name", "")),
        exchange=str(row.get("ovrs_excg_cd", "")),
        quantity=to_int(require_field(row, "ovrs_cblc_qty")),
        avg_price=to_decimal(require_field(row, "pchs_avg_pric")),
        current_price=to_decimal(require_field(row, "now_pric2")),
        eval_amount=to_decimal(row.get("ovrs_stck_evlu_amt")),
        pnl_amount=to_decimal(row.get("frcr_evlu_pfls_amt")),
        pnl_rate=to_decimal(row.get("evlu_pfls_rt")),
    )
