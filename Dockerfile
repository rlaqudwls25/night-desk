FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv

COPY pyproject.toml README.md ./
COPY app ./app
RUN pip install .

# 토큰 캐시를 쓸 수 있게 실행 계정에 폴더를 준다.
RUN useradd --create-home desk && mkdir -p /srv/.cache && chown desk /srv/.cache
USER desk

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
