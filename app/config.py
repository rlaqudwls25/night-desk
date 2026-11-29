from functools import lru_cache
from typing import Literal, Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

TradingEnv = Literal["paper", "live"]

KIS_BASE_URLS: dict[TradingEnv, str] = {
    "paper": "https://openapivts.koreainvestment.com:29443",
    "live": "https://openapi.koreainvestment.com:9443",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    trading_env: TradingEnv = "paper"
    live_confirm: str = ""

    kis_app_key: SecretStr = SecretStr("")
    kis_app_secret: SecretStr = SecretStr("")
    kis_account_no: str = ""

    database_url: SecretStr = SecretStr("")
    slack_webhook_url: SecretStr = SecretStr("")
    slack_alert_webhook_url: SecretStr = SecretStr("")
    anthropic_api_key: SecretStr = SecretStr("")
    fred_api_key: SecretStr = SecretStr("")

    @property
    def is_live(self) -> bool:
        return self.trading_env == "live"

    @property
    def kis_base_url(self) -> str:
        return KIS_BASE_URLS[self.trading_env]

    @model_validator(mode="after")
    def check_live_confirm(self) -> Self:
        # 설정 실수로 실전 주문이 나가는 일을 막는다.
        if not self.is_live:
            return self
        account_tail = self.kis_account_no.split("-")[0][-4:]
        if len(account_tail) != 4 or self.live_confirm != account_tail:
            raise ValueError(
                "TRADING_ENV=live로 시작하려면 LIVE_CONFIRM에 "
                "계좌번호 앞 8자리의 마지막 4자리를 입력해 주세요."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
