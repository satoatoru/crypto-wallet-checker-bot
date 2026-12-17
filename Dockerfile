FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY wallet_monitor ./wallet_monitor
# The database lives in /data; mount a volume there. Secrets come from --env-file.
ENV DB_PATH=/data/wallets.db
VOLUME /data
CMD ["python", "-m", "wallet_monitor"]
