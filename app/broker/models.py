from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

# 시세 조회용 거래소 코드
PriceExchange = Literal["NAS", "NYS", "AMS"]


@dataclass(frozen=True)
class Quote:
    symbol: str
    last: Decimal
    prev_close: Decimal
    volume: int


@dataclass(frozen=True)
class Holding:
    symbol: str
    name: str
    exchange: str
    quantity: int
    avg_price: Decimal
    current_price: Decimal
    eval_amount: Decimal
    pnl_amount: Decimal
    pnl_rate: Decimal
