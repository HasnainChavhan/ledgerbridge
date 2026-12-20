FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=8000 LEDGERBRIDGE_DB=/tmp/ledgerbridge/sandbox.sqlite
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 ledgerbridge && mkdir -p /tmp/ledgerbridge && chown ledgerbridge:ledgerbridge /tmp/ledgerbridge
COPY ledgerbridge ./ledgerbridge
COPY static ./static
USER ledgerbridge
EXPOSE 8000
CMD ["sh","-c","exec uvicorn ledgerbridge.app:app --host 0.0.0.0 --port ${PORT:-8000}"]
