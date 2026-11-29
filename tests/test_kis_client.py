import json
import stat
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.broker.kis_client import KST, KisClient, KisError, make_key_id
from app.config import Settings


def make_settings(**values: str) -> Settings:
    defaults = {
        "kis_app_key": "test-key",
        "kis_app_secret": "test-secret",
        "kis_account_no": "12345678-01",
    }
    return Settings(**{**defaults, **values})  # type: ignore[arg-type]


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
        json.dumps(
            {
                "key_id": make_key_id("test-key", "12345678-01"),
                "access_token": "old",
                "expires_at": expires_at.isoformat(),
            }
        )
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


@pytest.mark.parametrize("missing", ["kis_app_key", "kis_app_secret"])
def test_missing_keys_are_rejected(missing: str) -> None:
    with pytest.raises(KisError) as error:
        KisClient(make_settings(**{missing: ""}))
    assert error.value.code == "CONFIG"


def test_missing_account_is_rejected() -> None:
    with pytest.raises(KisError) as error:
        KisClient(make_settings(kis_account_no=""))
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


def write_token(path: Path, *, key_id: str, expires_at: str, token: str = "cached") -> None:
    path.write_text(json.dumps({"key_id": key_id, "access_token": token, "expires_at": expires_at}))


def test_valid_cached_token_is_used_without_issuing(tmp_path: Path) -> None:
    expires_at = (datetime.now(KST) + timedelta(hours=10)).isoformat()
    write_token(
        tmp_path / "token.json",
        key_id=make_key_id("test-key", "12345678-01"),
        expires_at=expires_at,
    )
    fake = FakeKis()
    fake.responses = [ok(PRICE_OK)]
    client, _ = make_client(fake, tmp_path)

    client.get_price("AAPL", "NAS")

    assert fake.token_count == 0
    assert fake.api_requests[0].headers["authorization"] == "Bearer cached"


def test_cached_token_of_another_key_is_ignored(tmp_path: Path) -> None:
    expires_at = (datetime.now(KST) + timedelta(hours=10)).isoformat()
    write_token(
        tmp_path / "token.json",
        key_id=make_key_id("old-key", "12345678-01"),
        expires_at=expires_at,
    )
    fake = FakeKis()
    fake.responses = [ok(PRICE_OK)]
    client, _ = make_client(fake, tmp_path)

    client.get_price("AAPL", "NAS")

    assert fake.token_count == 1
    assert fake.api_requests[0].headers["authorization"] == "Bearer token-1"


@pytest.mark.parametrize(
    "content",
    ["[1, 2]", '"text"', "{broken", '{"key_id": "x", "access_token": "t", "expires_at": null}'],
)
def test_corrupt_token_cache_is_replaced(tmp_path: Path, content: str) -> None:
    (tmp_path / "token.json").write_text(content)
    fake = FakeKis()
    fake.responses = [ok(PRICE_OK)]
    client, _ = make_client(fake, tmp_path)

    client.get_price("AAPL", "NAS")

    assert fake.token_count == 1


def test_cached_token_without_timezone_is_ignored(tmp_path: Path) -> None:
    write_token(
        tmp_path / "token.json",
        key_id=make_key_id("test-key", "12345678-01"),
        expires_at="2099-01-01T00:00:00",
    )
    fake = FakeKis()
    fake.responses = [ok(PRICE_OK)]
    client, _ = make_client(fake, tmp_path)

    client.get_price("AAPL", "NAS")

    assert fake.token_count == 1


def test_short_lived_token_is_not_reissued_on_every_call(tmp_path: Path) -> None:
    issued = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal issued
        if request.url.path == "/oauth2/tokenP":
            issued += 1
            expires = (datetime.now(KST) + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
            return httpx.Response(
                200, json={"access_token": "short", "access_token_token_expired": expires}
            )
        return ok(PRICE_OK)

    settings = make_settings()
    http = httpx.Client(base_url=settings.kis_base_url, transport=httpx.MockTransport(handle))
    client = KisClient(settings, http=http, token_path=tmp_path / "token.json", min_interval=0)

    for _ in range(5):
        client.get_price("AAPL", "NAS")

    assert issued == 1


def test_already_expired_token_from_server_is_rejected(tmp_path: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        expires = (datetime.now(KST) - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        return httpx.Response(
            200, json={"access_token": "dead", "access_token_token_expired": expires}
        )

    settings = make_settings()
    http = httpx.Client(base_url=settings.kis_base_url, transport=httpx.MockTransport(handle))
    client = KisClient(settings, http=http, token_path=tmp_path / "token.json", min_interval=0)

    with pytest.raises(KisError) as error:
        client.get_price("AAPL", "NAS")
    assert error.value.code == "TOKEN"


def test_token_file_permission_is_narrowed_when_it_already_exists(tmp_path: Path) -> None:
    path = tmp_path / "token.json"
    path.write_text("{}")
    path.chmod(0o644)
    fake = FakeKis()
    fake.responses = [ok(PRICE_OK)]
    client, _ = make_client(fake, tmp_path)

    client.get_price("AAPL", "NAS")

    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_token_error_on_last_attempt_still_retries_with_new_token(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [
        fail(500, "EGW00201", "초과"),
        fail(500, "EGW00201", "초과"),
        fail(500, "EGW00123", "기간이 만료된 token"),
        ok(PRICE_OK),
    ]
    client, _ = make_client(fake, tmp_path)

    quote = client.get_price("AAPL", "NAS")

    assert quote.last == Decimal("189.9500")
    assert fake.api_requests[-1].headers["authorization"] == "Bearer token-2"


def test_no_sleep_after_final_failed_attempt(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [fail(500, "EGW00201", "초과") for _ in range(3)]
    client, sleeps = make_client(fake, tmp_path)

    with pytest.raises(KisError):
        client.get_price("AAPL", "NAS")
    assert sleeps == [0.5, 1.0]


def test_http_429_without_body_is_retried(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [httpx.Response(429, text="slow down"), ok(PRICE_OK)]
    client, sleeps = make_client(fake, tmp_path)

    client.get_price("AAPL", "NAS")

    assert sleeps == [0.5]


def test_calls_are_spaced_by_minimum_interval(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [ok(PRICE_OK), ok(PRICE_OK)]
    settings = make_settings()
    sleeps: list[float] = []
    http = httpx.Client(base_url=settings.kis_base_url, transport=httpx.MockTransport(fake.handle))
    client = KisClient(settings, http=http, token_path=tmp_path / "token.json", sleep=sleeps.append)

    client.get_price("AAPL", "NAS")
    client.get_price("AAPL", "NAS")

    # 모의투자 기본 간격은 0.6초이고, 첫 호출은 기다리지 않는다.
    assert len(sleeps) == 1
    assert 0.5 < sleeps[0] <= 0.6


def test_price_without_previous_close_is_rejected(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [ok({"output": {"last": "10"}})]
    client, _ = make_client(fake, tmp_path)

    with pytest.raises(KisError) as error:
        client.get_price("AAPL", "NAS")
    assert error.value.code == "PARSE"


def test_price_output_of_unexpected_shape_is_rejected(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [ok({"output": [{"last": "10"}]})]
    client, _ = make_client(fake, tmp_path)

    with pytest.raises(KisError) as error:
        client.get_price("AAPL", "NAS")
    assert error.value.code == "PARSE"


@pytest.mark.parametrize("quantity", ["0.5", "10.9", ""])
def test_balance_with_fractional_or_empty_quantity_is_rejected(
    tmp_path: Path, quantity: str
) -> None:
    fake = FakeKis()
    fake.responses = [ok({"output1": [make_row("AAPL", quantity)]})]
    client, _ = make_client(fake, tmp_path)

    with pytest.raises(KisError) as error:
        client.get_balance()
    assert error.value.code == "PARSE"


def test_balance_accepts_quantity_written_with_decimals(tmp_path: Path) -> None:
    fake = FakeKis()
    fake.responses = [
        ok({"output1": [make_row("AAPL", "10.00")]}),
        ok({"output1": []}),
        ok({"output1": []}),
    ]
    client, _ = make_client(fake, tmp_path)

    assert client.get_balance()[0].quantity == 10


def test_balance_without_rows_container_is_rejected(tmp_path: Path) -> None:
    # output1 이름이 바뀌면 "보유 없음"으로 읽히면 안 된다.
    fake = FakeKis()
    fake.responses = [ok({"output": []})]
    client, _ = make_client(fake, tmp_path)

    with pytest.raises(KisError) as error:
        client.get_balance()
    assert error.value.code == "PARSE"
    assert "output1" in error.value.message


def test_balance_with_empty_average_price_is_rejected(tmp_path: Path) -> None:
    row = make_row("AAPL", "10")
    row["pchs_avg_pric"] = ""
    fake = FakeKis()
    fake.responses = [ok({"output1": [row]})]
    client, _ = make_client(fake, tmp_path)

    with pytest.raises(KisError) as error:
        client.get_balance()
    assert error.value.code == "PARSE"
