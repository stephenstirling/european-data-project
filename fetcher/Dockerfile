FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# FETCH_INTERVAL_SECONDS is set in docker-compose.yml / .env (default 30 min).
# A plain loop keeps this image small and avoids a cron daemon; logs go to
# stdout so `docker logs` / Synology's Container Manager log view show them.
CMD ["sh", "-c", "while true; do python run_all.py; echo \"sleeping ${FETCH_INTERVAL_SECONDS:-1800}s\"; sleep ${FETCH_INTERVAL_SECONDS:-1800}; done"]
