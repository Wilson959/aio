FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates tzdata \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY nf_checker.py bot.py ./

RUN useradd -m -u 10001 bot \
 && mkdir -p /app/jobs \
 && chown -R bot:bot /app
USER bot

EXPOSE 8080
CMD ["python", "bot.py"]
