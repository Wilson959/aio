FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install --no-cache-dir -r requirements.txt

COPY main.py ./
COPY config.json* proxy.txt* ./

RUN mkdir -p /app/cookies /app/failed /app/broken /app/Results

CMD ["python", "main.py"]
