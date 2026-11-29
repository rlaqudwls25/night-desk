from __future__ import annotations

import math
from datetime import date

import httpx
import pandas as pd

FRED_URL = "https://api.stlouisfed.org/fred/series/observations"

MACRO_SERIES = {
    "vix": "VIXCLS",
    "us10y": "DGS10",
    "us2y": "DGS2",
    "yield_spread": "T10Y2Y",
    "fed_funds": "FEDFUNDS",
    "cpi": "CPIAUCSL",
    "gdp": "GDP",
}


class FredError(Exception):
    pass


def fetch_series(
    series_id: str, api_key: str, start: date, *, http: httpx.Client | None = None
) -> pd.Series[float]:
    if not api_key:
        raise FredError("FRED_API_KEY를 .env에 입력해 주세요.")
    client = http or httpx.Client(timeout=10.0)
    try:
        response = client.get(
            FRED_URL,
            params={
                "series_id": series_id,
                "api_key": api_key,
                "file_type": "json",
                "observation_start": start.isoformat(),
            },
        )
    except httpx.TransportError as error:
        # 주소에 키가 들어 있어 예외 원문을 그대로 올리지 않는다.
        raise FredError(f"{series_id} 요청에 실패했습니다. ({type(error).__name__})") from None
    finally:
        if http is None:
            client.close()
    if response.status_code != 200:
        raise FredError(f"{series_id} 요청이 거부됐습니다. (HTTP {response.status_code})")

    values: dict[pd.Timestamp, float] = {}
    try:
        for row in response.json()["observations"]:
            # 휴일 등 값이 없는 날은 "."으로 온다.
            if row["value"] != ".":
                value = float(row["value"])
                if not math.isfinite(value):
                    raise ValueError(row["value"])
                values[pd.Timestamp(row["date"])] = value
    except (ValueError, KeyError, TypeError):
        raise FredError(f"{series_id} 응답 형식이 예상과 다릅니다.") from None
    if not values:
        raise FredError(f"{series_id}에 {start.isoformat()} 이후 값이 없습니다.")
    series = pd.Series(values, name=series_id, dtype=float)
    series.index.name = "date"
    return series
