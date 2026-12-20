FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY config.json proxy.txt ./
COPY src/ ./src/

RUN mkdir -p /app/cookies /app/failed /app/broken /app/Results

CMD ["python", "-m", "src.checker"]
