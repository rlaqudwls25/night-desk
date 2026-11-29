from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

BAR_COLUMNS = ["open", "high", "low", "close", "volume"]
PRICE_COLUMNS = ["open", "high", "low", "close"]
NEW_YORK = ZoneInfo("America/New_York")
# 정규장 마감(16:00) 뒤 확정 값이 올라올 여유를 둔다.
BAR_FINAL_TIME = time(16, 30)
# 수정주가 환산에서 생기는 미세한 오차는 허용한다.
PRICE_TOLERANCE = 1e-4


def fetch_daily_bars(
    symbol: str, start: date, end: date | None = None, *, now: datetime | None = None
) -> pd.DataFrame:
    # 분할·배당을 반영한 수정주가로 받는다. end 날짜 당일은 포함되지 않는다.
    raw = yf.Ticker(symbol).history(
        start=start.isoformat(),
        end=end.isoformat() if end else None,
        interval="1d",
        auto_adjust=True,
    )
    bars = drop_unfinished_bar(normalize_bars(symbol, raw), now or datetime.now(NEW_YORK))
    if bars.empty:
        raise ValueError(f"{symbol}의 완결된 일봉이 없습니다. 기간을 확인해 주세요.")
    return bars


def normalize_bars(symbol: str, raw: pd.DataFrame) -> pd.DataFrame:
    if raw.empty:
        raise ValueError(
            f"{symbol} 일봉을 받지 못했습니다. 종목 코드와 기간, 네트워크 상태를 확인해 주세요."
        )
    bars = raw.rename(columns=str.lower)[BAR_COLUMNS].copy()
    # 뉴욕 시각 기준 거래일만 남긴다.
    bars.index = pd.DatetimeIndex(bars.index).tz_localize(None).normalize()
    bars.index.name = "date"
    validate_bars(symbol, bars)
    return bars


def drop_unfinished_bar(bars: pd.DataFrame, now: datetime) -> pd.DataFrame:
    # 장중에 받으면 마지막 행이 아직 끝나지 않은 오늘 봉이라 종가와 거래량이 계속 바뀐다.
    now_new_york = now.astimezone(NEW_YORK)
    if now_new_york.time() >= BAR_FINAL_TIME:
        return bars
    return bars[bars.index < pd.Timestamp(now_new_york.date())]


def validate_bars(symbol: str, bars: pd.DataFrame) -> None:
    missing = int(bars[BAR_COLUMNS].isna().any(axis=1).sum())
    if missing:
        raise ValueError(f"{symbol} 일봉에 빈 값이 있습니다. (빈 행 {missing}개)")
    if not bars.index.is_monotonic_increasing or not bars.index.is_unique:
        raise ValueError(f"{symbol} 일봉의 날짜가 정렬돼 있지 않거나 중복됩니다.")
    prices = bars[PRICE_COLUMNS]
    broken = int(
        (
            (prices <= 0).any(axis=1)
            | (bars["volume"] < 0)
            | (bars["high"] < bars["low"])
            | (prices.max(axis=1) > bars["high"] * (1 + PRICE_TOLERANCE))
            | (prices.min(axis=1) < bars["low"] * (1 - PRICE_TOLERANCE))
        ).sum()
    )
    if broken:
        raise ValueError(f"{symbol} 일봉에 고가·저가가 맞지 않는 행이 있습니다. (행 {broken}개)")
