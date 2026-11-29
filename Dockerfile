FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv

# constraints.txt에 적힌 버전으로만 설치해 PC와 서버의 라이브러리를 맞춘다.
COPY pyproject.toml README.md constraints.txt ./
COPY app ./app
RUN pip install -c constraints.txt .

# 토큰 캐시를 쓸 수 있게 실행 계정에 폴더를 준다.
RUN useradd --create-home desk && mkdir -p /srv/.cache && chown desk /srv/.cache
USER desk

# 워커는 1개로 둔다. 여러 개면 스케줄러 작업이 중복 실행된다.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
