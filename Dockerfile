FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VPS_ROOT=/data/vps_checker \
    PORT=10000

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY config.json bot.py ./
RUN mkdir -p /data/vps_checker/hits /data/vps_checker/Results /data/vps_checker/extracted

EXPOSE 10000

CMD ["python", "bot.py"]
