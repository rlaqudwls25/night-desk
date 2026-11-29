"""연결 확인용: python -m app.broker [종목] [거래소]"""

import sys

from app.broker.kis_client import KisClient, KisError
from app.config import get_settings


def main() -> int:
    settings = get_settings()
    symbol = sys.argv[1] if len(sys.argv) > 1 else "AAPL"
    exchange = sys.argv[2] if len(sys.argv) > 2 else "NAS"
    if exchange not in ("NAS", "NYS", "AMS"):
        print("거래소는 NAS, NYS, AMS 중 하나로 입력해 주세요.")
        return 1
    print(f"모드: {settings.trading_env} / 계좌: ****{settings.kis_account_no[4:8]}")
    try:
        client = KisClient(settings)
        quote = client.get_price(symbol, exchange)  # type: ignore[arg-type]
        print(f"{symbol} 현재가 {quote.last} (전일 종가 {quote.prev_close}, 거래량 {quote.volume})")
        holdings = client.get_balance()
    except KisError as error:
        print(f"실패: {error}")
        return 1
    if not holdings:
        print("보유 종목 없음")
    for holding in holdings:
        print(
            f"{holding.symbol} {holding.quantity}주 평단 {holding.avg_price} "
            f"현재 {holding.current_price} 손익 {holding.pnl_amount} ({holding.pnl_rate}%)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
