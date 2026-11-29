from fastapi.testclient import TestClient

from app.main import app


def test_health_reports_trading_env() -> None:
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["trading_env"] in ("paper", "live")
