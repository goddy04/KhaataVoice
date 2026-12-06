FROM python:3.12-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Cloud Run injects PORT (default 8080); forwarded-allow-ips ensures wss/https headers work
CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --forwarded-allow-ips='*'