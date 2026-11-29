import json
import os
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
MIN_INTERVAL_SECONDS = {"paper": 0.5, "live": 0.1}
# 모의투자 잔고는 거래소별로 따로 조회해야 하고, 실전은 NASD가 미국 전체다.
BALANCE_EXCHANGES = {"paper": ("NASD", "NYSE", "AMEX"), "live": ("NASD",)}

RATE_LIMIT_CODE = "EGW00201"
TOKEN_ERROR_CODES = {"EGW00121", "EGW00123"}
MAX_ATTEMPTS = 3
MAX_BALANCE_PAGES = 20
TOKEN_REFRESH_MARGIN = timedelta(hours=1)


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
        if not settings.kis_app_key.get_secret_value():
            raise KisError("CONFIG", "KIS_APP_KEY와 KIS_APP_SECRET을 .env에 입력해 주세요.")
        cano, _, product = settings.kis_account_no.partition("-")
        if len(cano) != 8 or len(product) != 2:
            raise KisError("CONFIG", "KIS_ACCOUNT_NO를 12345678-01 형식으로 입력해 주세요.")

        self._settings = settings
        self._cano = cano
        self._product = product
        self._http = http or httpx.Client(base_url=settings.kis_base_url, timeout=10.0)
        self._token_path = token_path or Path(".cache") / f"kis_token_{settings.trading_env}.json"
        self._min_interval = (
            MIN_INTERVAL_SECONDS[settings.trading_env] if min_interval is None else min_interval
        )
        self._sleep = sleep
        self._last_call = 0.0
        self._token: str | None = None
        self._token_expires_at: datetime | None = None

    def get_price(self, symbol: str, exchange: PriceExchange) -> Quote:
        body, _ = self._get(PRICE_PATH, PRICE_TR_ID, {"AUTH": "", "EXCD": exchange, "SYMB": symbol})
        output = body.get("output") or {}
        # 없는 종목이면 KIS가 오류 대신 빈 값을 돌려준다.
        last = to_decimal(output.get("last"))
        if last <= 0:
            raise KisError("NO_PRICE", f"{exchange} {symbol}의 현재가를 찾지 못했습니다.")
        return Quote(
            symbol=symbol,
            last=last,
            prev_close=to_decimal(output.get("base")),
            volume=int(to_decimal(output.get("tvol"))),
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
            rows = body.get("output1") or []
            for row in rows if isinstance(rows, list) else [rows]:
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
        last_error = KisError("UNKNOWN", "요청에 실패했습니다.")
        reissued = False
        for attempt in range(MAX_ATTEMPTS):
            self._throttle()
            try:
                response = self._http.get(
                    path, headers=self._build_headers(tr_id, tr_cont), params=params
                )
            except httpx.TransportError as error:
                last_error = KisError("NETWORK", type(error).__name__)
                self._sleep(0.5 * 2**attempt)
                continue

            body = parse_body(response)
            code = str(body.get("msg_cd", ""))
            if response.status_code == 200 and body.get("rt_cd") == "0":
                return body, response.headers.get("tr_cont", "")
            if code in TOKEN_ERROR_CODES and not reissued:
                self._issue_token()
                reissued = True
                continue
            last_error = KisError(
                code or f"HTTP{response.status_code}", str(body.get("msg1", "")).strip()
            )
            if code == RATE_LIMIT_CODE or (response.status_code >= 500 and not code):
                self._sleep(0.5 * 2**attempt)
                continue
            raise last_error
        raise last_error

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
        wait = self._min_interval - (time.monotonic() - self._last_call)
        if wait > 0:
            self._sleep(wait)
        self._last_call = time.monotonic()

    def _get_token(self) -> str:
        if self._token is None:
            self._load_token()
        if (
            self._token is None
            or self._token_expires_at is None
            or self._token_expires_at - datetime.now(KST) < TOKEN_REFRESH_MARGIN
        ):
            self._issue_token()
        assert self._token is not None
        return self._token

    def _load_token(self) -> None:
        try:
            saved = json.loads(self._token_path.read_text())
            self._token = str(saved["access_token"])
            self._token_expires_at = datetime.fromisoformat(saved["expires_at"])
        except (OSError, ValueError, KeyError):
            self._token = None
            self._token_expires_at = None

    def _issue_token(self) -> None:
        # 발급은 1분에 1회로 제한되므로 파일에 저장해 재사용한다.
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
        self._token = str(token)
        self._token_expires_at = datetime.strptime(str(expires), "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=KST
        )
        self._save_token()

    def _save_token(self) -> None:
        assert self._token is not None and self._token_expires_at is not None
        self._token_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "access_token": self._token,
            "expires_at": self._token_expires_at.isoformat(),
        }
        # 처음부터 소유자만 읽을 수 있게 만든다.
        fd = os.open(self._token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as file:
            json.dump(payload, file)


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


def require_field(row: dict[str, Any], key: str) -> object:
    # 필드명이 바뀌면 보유 수량이 0으로 읽히므로 없는 항목은 오류로 올린다.
    if key not in row:
        raise KisError("PARSE", f"응답에 {key} 항목이 없습니다.")
    return row[key]


def to_holding(row: dict[str, Any]) -> Holding:
    return Holding(
        symbol=str(require_field(row, "ovrs_pdno")),
        name=str(row.get("ovrs_item_name", "")),
        exchange=str(row.get("ovrs_excg_cd", "")),
        quantity=int(to_decimal(require_field(row, "ovrs_cblc_qty"))),
        avg_price=to_decimal(require_field(row, "pchs_avg_pric")),
        current_price=to_decimal(require_field(row, "now_pric2")),
        eval_amount=to_decimal(row.get("ovrs_stck_evlu_amt")),
        pnl_amount=to_decimal(row.get("frcr_evlu_pfls_amt")),
        pnl_rate=to_decimal(row.get("evlu_pfls_rt")),
    )
