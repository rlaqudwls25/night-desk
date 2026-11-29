import random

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


def make_series(values: list[float]) -> pd.Series[float]:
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


def test_ema_starts_from_average_of_first_period() -> None:
    # 기간 3, 알파 0.5: 첫 값은 (1+2+3)/3 = 2, 다음은 2 + 0.5×(6−2) = 4
    ema = compute_ema(make_series([1, 2, 3, 6]), 3)
    assert ema.iloc[:2].isna().all()
    assert ema.iloc[2] == pytest.approx(2.0)
    assert ema.iloc[3] == pytest.approx(4.0)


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


# ---- 반복문으로 따로 짠 교과서 구현과의 대조 ----


def smooth_reference(values: list[float], period: int, alpha: float) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    level = sum(values[:period]) / period
    result[period - 1] = level
    for position in range(period, len(values)):
        level += alpha * (values[position] - level)
        result[position] = level
    return result


def make_random_market(length: int) -> tuple[list[float], list[float], list[float]]:
    random.seed(7)
    close = [100.0]
    for _ in range(length - 1):
        close.append(max(1.0, close[-1] * (1 + random.gauss(0.0004, 0.02))))
    high = [price * (1 + abs(random.gauss(0, 0.01))) for price in close]
    low = [price * (1 - abs(random.gauss(0, 0.01))) for price in close]
    return high, low, close


def assert_matches(ours: pd.Series[float], reference: list[float | None]) -> None:
    assert len(ours) == len(reference)
    for position, expected in enumerate(reference):
        if expected is None:
            assert pd.isna(ours.iloc[position]), f"{position}번째가 비어 있어야 한다"
        else:
            assert ours.iloc[position] == pytest.approx(expected, abs=1e-9), f"{position}번째"


def test_indicators_match_reference_implementation_on_every_bar() -> None:
    period = 14
    high, low, close = make_random_market(300)
    count = len(close)

    change = [close[i] - close[i - 1] for i in range(1, count)]
    gain = smooth_reference([max(value, 0.0) for value in change], period, 1 / period)
    loss = smooth_reference([max(-value, 0.0) for value in change], period, 1 / period)
    rsi: list[float | None] = [None]
    for up, down in zip(gain, loss, strict=True):
        if up is None or down is None:
            rsi.append(None)
        else:
            rsi.append(100.0 if down == 0 else 100 - 100 / (1 + up / down))

    true_range = [
        max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
        for i in range(1, count)
    ]
    atr_tail = smooth_reference(true_range, period, 1 / period)
    atr: list[float | None] = [None, *atr_tail]

    plus_dm, minus_dm = [], []
    for i in range(1, count):
        up_move, down_move = high[i] - high[i - 1], low[i - 1] - low[i]
        plus_dm.append(up_move if up_move > down_move and up_move > 0 else 0.0)
        minus_dm.append(down_move if down_move > up_move and down_move > 0 else 0.0)
    plus = smooth_reference(plus_dm, period, 1 / period)
    minus = smooth_reference(minus_dm, period, 1 / period)
    dx = []
    for up, down, spread in zip(plus, minus, atr_tail, strict=True):
        if up is None or down is None or spread is None:
            continue
        plus_di, minus_di = 100 * up / spread, 100 * down / spread
        dx.append(100 * abs(plus_di - minus_di) / (plus_di + minus_di))
    adx_tail = smooth_reference(dx, period, 1 / period)
    adx: list[float | None] = [None] * (count - len(adx_tail)) + adx_tail

    fast = smooth_reference(close, 12, 2 / 13)
    slow = smooth_reference(close, 26, 2 / 27)
    macd = [None if a is None or b is None else a - b for a, b in zip(fast, slow, strict=True)]
    known = [value for value in macd if value is not None]
    signal_tail = smooth_reference(known, 9, 2 / 10)
    signal: list[float | None] = [None] * (count - len(signal_tail)) + signal_tail

    highs, lows, closes = make_series(high), make_series(low), make_series(close)
    assert_matches(compute_rsi(closes), rsi)
    assert_matches(compute_atr(highs, lows, closes), atr)
    assert_matches(compute_adx(highs, lows, closes), adx)
    ours_macd = compute_macd(closes)
    assert_matches(ours_macd["macd"], macd)
    assert_matches(ours_macd["macd_signal"], signal)


def test_indicator_rejects_missing_value_in_the_middle() -> None:
    closes = [100.0 + i for i in range(60)]
    closes[30] = float("nan")
    with pytest.raises(ValueError, match="빈 값"):
        compute_rsi(make_series(closes))
    bars = make_bars(closes)
    with pytest.raises(ValueError, match="빈 값"):
        compute_atr(bars["high"], bars["low"], bars["close"])


def test_adx_is_zero_when_price_does_not_move_at_all() -> None:
    bars = make_bars([100.0] * 60, spread=0.0)
    adx = compute_adx(bars["high"], bars["low"], bars["close"])
    assert adx.iloc[-1] == pytest.approx(0.0)


def test_indicators_stay_empty_when_data_is_shorter_than_period() -> None:
    assert compute_rsi(make_series([1.0, 2.0, 3.0])).isna().all()
