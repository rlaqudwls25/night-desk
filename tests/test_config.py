import pytest
from pydantic import ValidationError

from app.config import KIS_BASE_URLS, Settings


def test_defaults_to_paper() -> None:
    settings = Settings()
    assert settings.trading_env == "paper"
    assert settings.kis_base_url == KIS_BASE_URLS["paper"]


def test_settings_do_not_read_developer_env_file() -> None:
    assert Settings.model_config["env_file"] is None
    assert Settings().kis_app_key.get_secret_value() == ""


def test_live_requires_confirm() -> None:
    with pytest.raises(ValidationError):
        Settings(trading_env="live", kis_account_no="12345678-01")  # type: ignore[arg-type]


def test_live_rejects_wrong_confirm() -> None:
    with pytest.raises(ValidationError):
        Settings(trading_env="live", kis_account_no="12345678-01", live_confirm="0000")  # type: ignore[arg-type]


def test_live_starts_with_matching_confirm() -> None:
    settings = Settings(trading_env="live", kis_account_no="12345678-01", live_confirm="5678")  # type: ignore[arg-type]
    assert settings.is_live
    assert settings.kis_base_url == KIS_BASE_URLS["live"]


@pytest.mark.parametrize(
    ("account", "confirm"),
    [("5678", "5678"), ("abcd-01", "abcd"), ("1234567-01", "4567"), ("abcdefgh-zz", "efgh")],
)
def test_live_rejects_malformed_account_even_when_confirm_matches(
    account: str, confirm: str
) -> None:
    with pytest.raises(ValidationError):
        Settings(trading_env="live", kis_account_no=account, live_confirm=confirm)  # type: ignore[arg-type]


def test_paper_also_rejects_malformed_account() -> None:
    with pytest.raises(ValidationError):
        Settings(kis_account_no="1234-01")  # type: ignore[arg-type]


def test_validation_error_hides_account_and_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    # 실제 운영처럼 환경 변수의 원문 문자열로 넣는다.
    monkeypatch.setenv("TRADING_ENV", "live")
    monkeypatch.setenv("KIS_ACCOUNT_NO", "99998888-01")
    monkeypatch.setenv("KIS_APP_SECRET", "very-secret-value")
    monkeypatch.setenv("LIVE_CONFIRM", "0000")

    with pytest.raises(ValidationError) as error:
        Settings()

    assert "99998888" not in str(error.value)
    assert "very-secret-value" not in str(error.value)


def test_repr_hides_account_and_keys() -> None:
    settings = Settings(kis_account_no="99998888-01", kis_app_key="key-value")  # type: ignore[arg-type]
    assert "99998888" not in repr(settings)
    assert "key-value" not in repr(settings)
