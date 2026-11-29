import pytest

from app.config import Settings, get_settings

# 개발자의 실제 .env(키, 계좌번호)를 테스트가 읽지 않게 한다.
Settings.model_config["env_file"] = None

SETTING_NAMES = [
    "TRADING_ENV",
    "LIVE_CONFIRM",
    "KIS_APP_KEY",
    "KIS_APP_SECRET",
    "KIS_ACCOUNT_NO",
    "DATABASE_URL",
    "SLACK_WEBHOOK_URL",
    "SLACK_ALERT_WEBHOOK_URL",
    "ANTHROPIC_API_KEY",
    "FRED_API_KEY",
]


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in SETTING_NAMES:
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
