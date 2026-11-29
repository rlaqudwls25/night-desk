from __future__ import annotations

import pandas as pd


def compute_sma(values: pd.Series[float], period: int) -> pd.Series[float]:
    return values.rolling(period).mean()


def compute_ema(values: pd.Series[float], period: int) -> pd.Series[float]:
    return values.ewm(span=period, adjust=False, min_periods=period).mean()


def smooth_wilder(values: pd.Series[float], period: int) -> pd.Series[float]:
    # RSI·ATR·ADX가 쓰는 와일더 평활(알파 = 1/기간)
    return values.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def compute_rsi(close: pd.Series[float], period: int = 14) -> pd.Series[float]:
    delta = close.diff()
    gain = smooth_wilder(delta.clip(lower=0), period)
    loss = smooth_wilder(-delta.clip(upper=0), period)
    rsi = 100 - 100 / (1 + gain / loss)
    # 오르지도 내리지도 않은 구간은 0/0이라 중립값으로 둔다.
    return rsi.mask((gain == 0) & (loss == 0), 50.0)


def compute_macd(
    close: pd.Series[float], fast: int = 12, slow: int = 26, signal: int = 9
) -> pd.DataFrame:
    macd = compute_ema(close, fast) - compute_ema(close, slow)
    macd_signal = compute_ema(macd, signal)
    return pd.DataFrame(
        {"macd": macd, "macd_signal": macd_signal, "macd_hist": macd - macd_signal}
    )


def compute_true_range(
    high: pd.Series[float], low: pd.Series[float], close: pd.Series[float]
) -> pd.Series[float]:
    prev_close = close.shift()
    ranges = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    )
    return ranges.max(axis=1)


def compute_atr(
    high: pd.Series[float], low: pd.Series[float], close: pd.Series[float], period: int = 14
) -> pd.Series[float]:
    return smooth_wilder(compute_true_range(high, low, close), period)


def compute_adx(
    high: pd.Series[float], low: pd.Series[float], close: pd.Series[float], period: int = 14
) -> pd.Series[float]:
    up = high.diff()
    down = -low.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)

    atr = compute_atr(high, low, close, period)
    plus_di = 100 * smooth_wilder(plus_dm, period) / atr
    minus_di = 100 * smooth_wilder(minus_dm, period) / atr
    di_sum = plus_di + minus_di
    dx = (100 * (plus_di - minus_di).abs() / di_sum).mask(di_sum == 0, 0.0)
    return smooth_wilder(dx, period)


def add_indicators(bars: pd.DataFrame) -> pd.DataFrame:
    high, low, close = bars["high"], bars["low"], bars["close"]
    indicators = bars.assign(
        sma20=compute_sma(close, 20),
        sma60=compute_sma(close, 60),
        sma200=compute_sma(close, 200),
        ema20=compute_ema(close, 20),
        rsi14=compute_rsi(close),
        atr14=compute_atr(high, low, close),
        adx14=compute_adx(high, low, close),
    )
    return indicators.join(compute_macd(close))
