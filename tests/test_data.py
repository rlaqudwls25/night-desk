from datetime import date

import httpx
import pandas as pd
import pytest

from app.data.fred import FredError, fetch_series
from app.data.yahoo import normalize_bars


def make_raw(rows: list[tuple[str, float, float, float, float, int]]) -> pd.DataFrame:
    index = pd.DatetimeIndex([row[0] for row in rows], tz="America/New_York")
    return pd.DataFrame(
        [row[1:] for row in rows],
        index=index,
        columns=["Open", "High", "Low", "Close", "Volume"],
    ).assign(Dividends=0.0)


def test_normalize_bars_keeps_trading_dates_and_ohlcv() -> None:
    raw = make_raw([("2026-11-25", 10, 12, 9, 11, 100), ("2026-11-27", 11, 13, 10, 12, 200)])

    bars = normalize_bars("AAPL", raw)

    assert list(bars.columns) == ["open", "high", "low", "close", "volume"]
    assert bars.index.tolist() == [pd.Timestamp("2026-11-25"), pd.Timestamp("2026-11-27")]
    assert bars.index.tz is None
    assert bars["close"].tolist() == [11, 12]


def test_normalize_bars_rejects_empty_result() -> None:
    with pytest.raises(ValueError, match="받지 못했습니다"):
        normalize_bars("NOPE", make_raw([]))


def test_normalize_bars_rejects_missing_values() -> None:
    raw = make_raw([("2026-11-25", 10, 12, 9, float("nan"), 100)])
    with pytest.raises(ValueError, match="빈 값"):
        normalize_bars("AAPL", raw)


def test_normalize_bars_rejects_high_below_low() -> None:
    raw = make_raw([("2026-11-25", 10, 8, 9, 9, 100)])
    with pytest.raises(ValueError, match="고가·저가"):
        normalize_bars("AAPL", raw)


def test_normalize_bars_rejects_unsorted_dates() -> None:
    raw = make_raw([("2026-11-27", 10, 12, 9, 11, 100), ("2026-11-25", 11, 13, 10, 12, 200)])
    with pytest.raises(ValueError, match="정렬"):
        normalize_bars("AAPL", raw)


def make_fred_client(response: httpx.Response) -> tuple[httpx.Client, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response

    return httpx.Client(transport=httpx.MockTransport(handle)), requests


def test_fetch_series_skips_missing_days() -> None:
    body = {
        "observations": [
            {"date": "2026-11-25", "value": "14.2"},
            {"date": "2026-11-26", "value": "."},
            {"date": "2026-11-27", "value": "15.1"},
        ]
    }
    client, requests = make_fred_client(httpx.Response(200, json=body))

    series = fetch_series("VIXCLS", "fred-key", date(2026, 11, 1), http=client)

    assert series.tolist() == [14.2, 15.1]
    assert series.index.tolist() == [pd.Timestamp("2026-11-25"), pd.Timestamp("2026-11-27")]
    assert requests[0].url.params["series_id"] == "VIXCLS"
    assert requests[0].url.params["observation_start"] == "2026-11-01"


def test_fetch_series_requires_api_key() -> None:
    with pytest.raises(FredError, match="FRED_API_KEY"):
        fetch_series("VIXCLS", "", date(2026, 11, 1))


def test_fetch_series_error_does_not_leak_key() -> None:
    client, _ = make_fred_client(httpx.Response(400, json={"error_message": "bad"}))
    with pytest.raises(FredError) as error:
        fetch_series("VIXCLS", "fred-key", date(2026, 11, 1), http=client)
    assert "fred-key" not in str(error.value)
    assert "HTTP 400" in str(error.value)


def test_fetch_series_rejects_empty_result() -> None:
    client, _ = make_fred_client(httpx.Response(200, json={"observations": []}))
    with pytest.raises(FredError, match="값이 없습니다"):
        fetch_series("VIXCLS", "fred-key", date(2026, 11, 1), http=client)


def test_fetch_series_rejects_unexpected_body() -> None:
    client, _ = make_fred_client(httpx.Response(200, text="<html>maintenance</html>"))
    with pytest.raises(FredError, match="형식"):
        fetch_series("VIXCLS", "fred-key", date(2026, 11, 1), http=client)
