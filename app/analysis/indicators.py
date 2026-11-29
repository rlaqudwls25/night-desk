from __future__ import annotations

import numpy as np
import pandas as pd


def smooth_seeded(values: pd.Series[float], period: int, alpha: float) -> pd.Series[float]:
    # 첫 period개의 단순평균에서 시작하는 교과서 방식이라 차트 값과 처음부터 일치한다.
    data = values.to_numpy(dtype=float)
    result = np.full(len(data), np.nan)
    filled = ~np.isnan(data)
    if filled.any():
        start = int(filled.argmax())
        # 중간의 빈 값을 건너뛰면 틀린 지표가 조용히 나온다.
        if np.isnan(data[start:]).any():
            raise ValueError("지표 입력 중간에 빈 값이 있습니다. 데이터를 확인해 주세요.")
        if len(data) - start >= period:
            level = float(data[start : start + period].mean())
            result[start + period - 1] = level
            for position in range(start + period, len(data)):
                level += alpha * (data[position] - level)
                result[position] = level
    return pd.Series(result, index=values.index)


def compute_sma(values: pd.Series[float], period: int) -> pd.Series[float]:
    return values.rolling(period).mean()


def compute_ema(values: pd.Series[float], period: int) -> pd.Series[float]:
    return smooth_seeded(values, period, 2 / (period + 1))


def smooth_wilder(values: pd.Series[float], period: int) -> pd.Series[float]:
    # RSI·ATR·ADX가 쓰는 와일더 평활(알파 = 1/기간)
    return smooth_seeded(values, period, 1 / period)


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
    # 전일 종가가 없는 첫 행과 빈 값이 있는 행은 비워 둔다.
    return ranges.max(axis=1, skipna=False)


def compute_atr(
    high: pd.Series[float], low: pd.Series[float], close: pd.Series[float], period: int = 14
) -> pd.Series[float]:
    return smooth_wilder(compute_true_range(high, low, close), period)


def compute_adx(
    high: pd.Series[float], low: pd.Series[float], close: pd.Series[float], period: int = 14
) -> pd.Series[float]:
    up = high.diff()
    down = -low.diff()
    known = up.notna() & down.notna()
    plus_dm = up.where((up > down) & (up > 0), 0.0).where(known)
    minus_dm = down.where((down > up) & (down > 0), 0.0).where(known)

    atr = compute_atr(high, low, close, period)
    plus_di = 100 * smooth_wilder(plus_dm, period) / atr
    minus_di = 100 * smooth_wilder(minus_dm, period) / atr
    di_sum = plus_di + minus_di
    dx = 100 * (plus_di - minus_di).abs() / di_sum
    # 움직임이 전혀 없는 구간은 0/0이라 추세 없음으로 둔다.
    dx = dx.mask((atr == 0) | (di_sum == 0), 0.0)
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
