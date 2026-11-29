import pandas as pd
import pytest

from app.analysis.indicators import (
    add_indicators,
    compute_adx,
    compute_atr,
    compute_ema,
    compute_macd,
    compute_rsi,
    compute_sma,
)


def make_series(values: list[float]) -> "pd.Series[float]":
    return pd.Series(values, dtype=float)


def make_bars(closes: list[float], spread: float = 1.0) -> pd.DataFrame:
    close = make_series(closes)
    return pd.DataFrame(
        {
            "open": close,
            "high": close + spread,
            "low": close - spread,
            "close": close,
            "volume": 1000,
        }
    )


def test_sma_averages_last_n_values() -> None:
    sma = compute_sma(make_series([1, 2, 3, 4, 5]), 3)
    assert sma.isna().tolist() == [True, True, False, False, False]
    assert sma.tolist()[2:] == [2.0, 3.0, 4.0]


def test_ema_weights_recent_values() -> None:
    # 기간 3이면 알파 0.5: 1 → 1.5 → 2.25
    ema = compute_ema(make_series([1, 2, 3]), 3)
    assert ema.iloc[-1] == pytest.approx(2.25)
    assert ema.iloc[:2].isna().all()


def test_rsi_is_100_when_only_rising() -> None:
    rsi = compute_rsi(make_series([float(i) for i in range(1, 40)]))
    assert rsi.iloc[-1] == pytest.approx(100.0)


def test_rsi_is_0_when_only_falling() -> None:
    rsi = compute_rsi(make_series([float(i) for i in range(40, 1, -1)]))
    assert rsi.iloc[-1] == pytest.approx(0.0)


def test_rsi_is_neutral_when_flat() -> None:
    rsi = compute_rsi(make_series([10.0] * 30))
    assert rsi.iloc[-1] == pytest.approx(50.0)


def test_rsi_is_50_when_gains_equal_losses() -> None:
    rsi = compute_rsi(make_series([10.0, 11.0] * 200))
    assert rsi.iloc[-1] == pytest.approx(50.0, abs=2.0)


def test_rsi_matches_hand_calculation() -> None:
    # 기간 2, 변화 +1, +1, -1: 상승 평균 0.5, 하락 평균 0.5 → 50
    rsi = compute_rsi(make_series([1, 2, 3, 2]), period=2)
    assert rsi.iloc[-1] == pytest.approx(50.0)


def test_macd_is_zero_for_flat_prices() -> None:
    macd = compute_macd(make_series([100.0] * 60))
    assert macd["macd"].iloc[-1] == pytest.approx(0.0)
    assert macd["macd_hist"].iloc[-1] == pytest.approx(0.0)


def test_macd_is_positive_in_uptrend() -> None:
    macd = compute_macd(make_series([100.0 + i for i in range(80)]))
    assert macd["macd"].iloc[-1] > 0


def test_atr_equals_constant_daily_range() -> None:
    bars = make_bars([100.0] * 40, spread=1.5)
    atr = compute_atr(bars["high"], bars["low"], bars["close"])
    assert atr.iloc[-1] == pytest.approx(3.0)


def test_atr_includes_gap_from_previous_close() -> None:
    # 전일 종가 100에서 110~112로 갭 상승: 당일 범위 2가 아니라 12를 써야 한다.
    high = make_series([101.0, 112.0])
    low = make_series([99.0, 110.0])
    close = make_series([100.0, 111.0])
    atr = compute_atr(high, low, close, period=1)
    assert atr.iloc[-1] == pytest.approx(12.0)


def test_adx_is_high_in_steady_trend_and_low_when_flat() -> None:
    trend = make_bars([100.0 + 2 * i for i in range(80)])
    flat = make_bars([100.0] * 80)
    assert compute_adx(trend["high"], trend["low"], trend["close"]).iloc[-1] > 90
    assert compute_adx(flat["high"], flat["low"], flat["close"]).iloc[-1] == pytest.approx(0.0)


def test_adx_ignores_direction() -> None:
    up = make_bars([100.0 + 2 * i for i in range(80)])
    down = make_bars([300.0 - 2 * i for i in range(80)])
    adx_up = compute_adx(up["high"], up["low"], up["close"]).iloc[-1]
    adx_down = compute_adx(down["high"], down["low"], down["close"]).iloc[-1]
    assert adx_up == pytest.approx(adx_down)


def test_add_indicators_keeps_bars_and_adds_columns() -> None:
    bars = make_bars([100.0 + i for i in range(250)])
    result = add_indicators(bars)
    expected = {
        "sma20", "sma60", "sma200", "ema20", "rsi14",
        "atr14", "adx14", "macd", "macd_signal", "macd_hist",
    }
    assert expected <= set(result.columns)
    assert len(result) == len(bars)
    assert not result.iloc[-1].isna().any()
    assert "sma20" not in bars.columns
