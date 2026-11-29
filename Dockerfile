FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv

COPY pyproject.toml README.md ./
COPY app ./app
RUN pip install .

RUN useradd --create-home desk
USER desk

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
