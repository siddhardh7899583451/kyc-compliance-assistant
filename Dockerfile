FROM python:3.13-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend/src \
    KYC_PROJECT_ROOT=/app

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend/pyproject.toml README.md ./backend/
COPY backend/src ./backend/src
COPY frontend ./frontend

RUN python -m kyc_assistant.fixtures.cli --seed 42 --out /app/data/specimens \
    && useradd --create-home --shell /bin/sh appuser \
    && chown -R appuser:appuser /app/data

USER appuser
EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/ready', timeout=3)"

CMD ["uvicorn", "kyc_assistant.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8001"]
