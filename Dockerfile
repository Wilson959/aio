FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=UTC \
    DATA_DIR=/var/data \
    BOT_MODE=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends unzip tzdata ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot.py .
RUN chmod +x main.py && mkdir -p /var/data

VOLUME ["/var/data"]
EXPOSE 8080

CMD ["python", "-u", "main.py"]
