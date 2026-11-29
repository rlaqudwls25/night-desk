import pytest
from pydantic import ValidationError

from app.config import KIS_BASE_URLS, Settings


def make_settings(**values: str) -> Settings:
    # 로컬 .env가 테스트 결과에 섞이지 않게 한다.
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_defaults_to_paper(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRADING_ENV", raising=False)
    settings = make_settings()
    assert settings.trading_env == "paper"
    assert settings.kis_base_url == KIS_BASE_URLS["paper"]


def test_live_requires_confirm() -> None:
    with pytest.raises(ValidationError):
        make_settings(trading_env="live", kis_account_no="12345678-01")


def test_live_rejects_wrong_confirm() -> None:
    with pytest.raises(ValidationError):
        make_settings(trading_env="live", kis_account_no="12345678-01", live_confirm="0000")


def test_live_starts_with_matching_confirm() -> None:
    settings = make_settings(
        trading_env="live", kis_account_no="12345678-01", live_confirm="5678"
    )
    assert settings.is_live
    assert settings.kis_base_url == KIS_BASE_URLS["live"]
