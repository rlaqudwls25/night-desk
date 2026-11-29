from fastapi import FastAPI

from app.config import get_settings

app = FastAPI(title="night-desk")


@app.get("/health")
def read_health() -> dict[str, str]:
    return {"status": "ok", "trading_env": get_settings().trading_env}
