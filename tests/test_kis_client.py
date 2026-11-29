import json
import stat
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.broker.kis_client import KST, KisClient, KisError
from app.config import Settings


def make_settings(**values: str) -> Settings:
    defaults = {
        "kis_app_key": "test-key",
        "kis_app_secret": "test-secret",
        "kis_account_no": "12345678-01",
    }
    return Settings(_env_file=None, **{**defaults, **values})  # type: ignore[arg-type]


def make_token_response(token: str = "token-1") -> httpx.Response:
    expires = (datetime.now(KST) + timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    return httpx.Response(200, json={"access_token": token, "access_token_token_expired": expires})


class FakeKis:
    """요청을 기록하고, 경로별로 준비된 응답을 순서대로 돌려준다."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.token_count = 0
        self.responses: list[httpx.Response] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/oauth2/tokenP":
            self.token_count += 1
            return make_token_response(f"token-{self.token_count}")
        return self.responses.pop(0)

    @property
    def api_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path != "/oauth2/tokenP"]


def make_client(
    fake: FakeKis, tmp_path: Path, settings: Settings | None = None
) -> tuple[KisClient, list[float]]:
    settings = settings or make_settings()
    sleeps: list[float] = []
    http = httpx.Client(base_url=settings.kis_base_url, transport=httpx.MockTransport(fake.handle))
    client = KisClient(
        settings,
        http=http,
        token_path=tmp_path / "token.json",
        min_interval=0,
        sleep=sleeps.append,
    )
    return client, sleeps


def ok(body: dict[str, object], tr_cont: str = "") -> httpx.Response:
    return httpx.Response(200, json={"rt_cd": "0", **body}, headers={"tr_cont": tr_cont})


def fail(status: int, code: str, message: str) -> httpx.Response:
    return httpx.Response(status, json={"rt_cd": "1", "msg_cd": code, "msg1": message})


PRICE_OK = {"output": {"last": "189.9500", "base": "188.0000", "tvol": "51234567"}}


def test_get_price_parses_quote(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [ok(PRICE_OK)]
    client, _ = make_client(fake, tmp_path)

    quote = client.get_price("AAPL", "NAS")

    assert quote.last == Decimal("189.9500")
    assert quote.prev_close == Decimal("188.0000")
    assert quote.volume == 51234567
    request = fake.api_requests[0]
    assert request.url.params["EXCD"] == "NAS"
    assert request.headers["tr_id"] == "HHDFS00000300"
    assert request.headers["authorization"] == "Bearer token-1"


def test_get_price_raises_for_unknown_symbol(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [ok({"output": {"last": "", "base": "", "tvol": ""}})]
    client, _ = make_client(fake, tmp_path)

    with pytest.raises(KisError) as error:
        client.get_price("NOPE", "NAS")
    assert error.value.code == "NO_PRICE"


def test_token_is_cached_in_file_and_reused(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [ok(PRICE_OK), ok(PRICE_OK), ok(PRICE_OK)]
    client, _ = make_client(fake, tmp_path)
    client.get_price("AAPL", "NAS")
    client.get_price("AAPL", "NAS")

    # 새 프로세스를 흉내 낸다.
    second, _ = make_client(fake, tmp_path)
    second.get_price("AAPL", "NAS")

    assert fake.token_count == 1
    mode = stat.S_IMODE((tmp_path / "token.json").stat().st_mode)
    assert mode == 0o600


def test_token_near_expiry_is_reissued(tmp_path: Path) -> None:
    expires_at = datetime.now(KST) + timedelta(minutes=30)
    (tmp_path / "token.json").write_text(
        json.dumps({"access_token": "old", "expires_at": expires_at.isoformat()})
    )
    fake = FakeKis()
    fake.responses = [ok(PRICE_OK)]
    client, _ = make_client(fake, tmp_path)

    client.get_price("AAPL", "NAS")

    assert fake.token_count == 1
    assert fake.api_requests[0].headers["authorization"] == "Bearer token-1"


def test_expired_token_response_triggers_one_reissue(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [
        fail(500, "EGW00123", "기간이 만료된 token"),
        ok(PRICE_OK),
    ]
    client, _ = make_client(fake, tmp_path)

    client.get_price("AAPL", "NAS")

    assert fake.token_count == 2
    assert fake.api_requests[1].headers["authorization"] == "Bearer token-2"


def test_rate_limit_is_retried_with_backoff(tmp_path: Path) -> None:
    limited = fail(500, "EGW00201", "초과")
    fake = FakeKis()
    fake.responses = [limited, limited, ok(PRICE_OK)]
    client, sleeps = make_client(fake, tmp_path)

    client.get_price("AAPL", "NAS")

    assert len(fake.api_requests) == 3
    assert sleeps == [0.5, 1.0]


def test_rate_limit_gives_up_after_max_attempts(tmp_path: Path) -> None:
    limited = fail(500, "EGW00201", "초과")
    fake = FakeKis()
    fake.responses = [limited, limited, limited]
    client, _ = make_client(fake, tmp_path)

    with pytest.raises(KisError) as error:
        client.get_price("AAPL", "NAS")
    assert error.value.code == "EGW00201"


def test_business_error_is_not_retried(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [fail(200, "OPSQ2000", "입력 오류")]
    client, sleeps = make_client(fake, tmp_path)

    with pytest.raises(KisError) as error:
        client.get_price("AAPL", "NAS")

    assert error.value.code == "OPSQ2000"
    assert len(fake.api_requests) == 1
    assert sleeps == []
    assert "test-secret" not in str(error.value)


def make_row(symbol: str, quantity: str) -> dict[str, str]:
    return {
        "ovrs_pdno": symbol,
        "ovrs_item_name": symbol,
        "ovrs_excg_cd": "NASD",
        "ovrs_cblc_qty": quantity,
        "pchs_avg_pric": "100.5000",
        "now_pric2": "110.000000",
        "ovrs_stck_evlu_amt": "1100.00",
        "frcr_evlu_pfls_amt": "95.00",
        "evlu_pfls_rt": "9.45",
    }


def test_paper_balance_queries_each_exchange_with_paper_tr_id(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [
        ok({"output1": [make_row("AAPL", "10"), make_row("SOLD", "0")]}),
        ok({"output1": []}),
        ok({"output1": []}),
    ]
    client, _ = make_client(fake, tmp_path)

    holdings = client.get_balance()

    assert [h.symbol for h in holdings] == ["AAPL"]
    assert holdings[0].quantity == 10
    assert holdings[0].avg_price == Decimal("100.5000")
    exchanges = [r.url.params["OVRS_EXCG_CD"] for r in fake.api_requests]
    assert exchanges == ["NASD", "NYSE", "AMEX"]
    assert {r.headers["tr_id"] for r in fake.api_requests} == {"VTTS3012R"}
    assert fake.api_requests[0].url.params["CANO"] == "12345678"
    assert fake.api_requests[0].url.params["ACNT_PRDT_CD"] == "01"


def test_live_balance_follows_pages(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [
        ok(
            {"output1": [make_row("AAPL", "1")], "ctx_area_fk200": "FK", "ctx_area_nk200": "NK"},
            tr_cont="M",
        ),
        ok({"output1": [make_row("MSFT", "2")]}, tr_cont="D"),
    ]
    settings = make_settings(trading_env="live", live_confirm="5678")
    client, _ = make_client(fake, tmp_path, settings)

    holdings = client.get_balance()

    assert [h.symbol for h in holdings] == ["AAPL", "MSFT"]
    first, second = fake.api_requests
    assert first.headers["tr_id"] == "TTTS3012R"
    assert first.headers["tr_cont"] == ""
    assert second.headers["tr_cont"] == "N"
    assert second.url.params["CTX_AREA_NK200"] == "NK"


def test_missing_keys_are_rejected() -> None:
    with pytest.raises(KisError) as error:
        KisClient(make_settings(kis_app_key=""))
    assert error.value.code == "CONFIG"


def test_price_with_non_numeric_value_is_rejected(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [ok({"output": {"last": "N/A", "base": "1", "tvol": "1"}})]
    client, _ = make_client(fake, tmp_path)

    with pytest.raises(KisError) as error:
        client.get_price("AAPL", "NAS")
    assert error.value.code == "PARSE"


def test_balance_row_without_quantity_field_is_rejected(tmp_path: Path) -> None:
    row = make_row("AAPL", "10")
    del row["ovrs_cblc_qty"]
    fake = FakeKis()
    fake.responses = [ok({"output1": [row]})]
    client, _ = make_client(fake, tmp_path)

    with pytest.raises(KisError) as error:
        client.get_balance()
    assert error.value.code == "PARSE"
    assert "ovrs_cblc_qty" in error.value.message


def test_balance_counts_duplicated_holding_once(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [
        ok({"output1": [make_row("AAPL", "10")]}),
        ok({"output1": [make_row("AAPL", "10")]}),
        ok({"output1": []}),
    ]
    client, _ = make_client(fake, tmp_path)

    assert [h.symbol for h in client.get_balance()] == ["AAPL"]


def test_balance_stops_when_pages_never_end(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [ok({"output1": []}, tr_cont="M") for _ in range(30)]
    client, _ = make_client(fake, tmp_path)

    with pytest.raises(KisError) as error:
        client.get_balance()
    assert error.value.code == "PAGING"


def test_token_network_failure_is_reported_as_kis_error(tmp_path: Path) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    settings = make_settings()
    http = httpx.Client(base_url=settings.kis_base_url, transport=httpx.MockTransport(refuse))
    client = KisClient(settings, http=http, token_path=tmp_path / "token.json", min_interval=0)

    with pytest.raises(KisError) as error:
        client.get_price("AAPL", "NAS")
    assert error.value.code == "NETWORK"
