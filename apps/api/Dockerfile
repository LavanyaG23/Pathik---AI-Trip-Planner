FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

WORKDIR /app
COPY pyproject.toml ./
COPY apps/api/src ./apps/api/src
COPY apps/api/alembic.ini ./apps/api/alembic.ini
COPY apps/api/migrations ./apps/api/migrations
RUN pip install --no-cache-dir .

RUN useradd --create-home --uid 10001 pathik
USER pathik
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD python -c "import os; from urllib.request import urlopen; urlopen('http://127.0.0.1:' + os.getenv('PORT', '8000') + '/healthz')"
CMD ["sh", "-c", "exec uvicorn pathik.api.main:app --app-dir apps/api/src --host 0.0.0.0 --port ${PORT:-8000}"]
