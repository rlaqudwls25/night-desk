from fastapi import FastAPI

from app.config import get_settings

# 설정이 잘못됐으면 요청을 받기 전에, 뜨는 시점에 바로 실패한다.
get_settings()

app = FastAPI(title="night-desk")


@app.get("/health")
def read_health() -> dict[str, str]:
    return {"status": "ok", "trading_env": get_settings().trading_env}
