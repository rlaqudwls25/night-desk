from datetime import date

import pandas as pd
import yfinance as yf

BAR_COLUMNS = ["open", "high", "low", "close", "volume"]


def fetch_daily_bars(symbol: str, start: date, end: date | None = None) -> pd.DataFrame:
    # 분할·배당을 반영한 수정주가로 받는다. 지표가 분할일에 튀지 않게 하기 위함이다.
    raw = yf.Ticker(symbol).history(
        start=start.isoformat(),
        end=end.isoformat() if end else None,
        interval="1d",
        auto_adjust=True,
    )
    return normalize_bars(symbol, raw)


def normalize_bars(symbol: str, raw: pd.DataFrame) -> pd.DataFrame:
    if raw.empty:
        raise ValueError(f"{symbol} 일봉을 받지 못했습니다. 종목 코드와 기간을 확인해 주세요.")
    bars = raw.rename(columns=str.lower)[BAR_COLUMNS].copy()
    # 뉴욕 시각 기준 거래일만 남긴다.
    bars.index = pd.DatetimeIndex(bars.index).tz_localize(None).normalize()
    bars.index.name = "date"
    validate_bars(symbol, bars)
    return bars


def validate_bars(symbol: str, bars: pd.DataFrame) -> None:
    missing = int(bars[BAR_COLUMNS].isna().any(axis=1).sum())
    if missing:
        raise ValueError(f"{symbol} 일봉에 빈 값이 있습니다. (빈 행 {missing}개)")
    if not bars.index.is_monotonic_increasing or not bars.index.is_unique:
        raise ValueError(f"{symbol} 일봉의 날짜가 정렬돼 있지 않거나 중복됩니다.")
    broken = int(((bars["high"] < bars["low"]) | (bars["low"] <= 0)).sum())
    if broken:
        raise ValueError(f"{symbol} 일봉에 고가·저가가 맞지 않는 행이 있습니다. (행 {broken}개)")
