FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml ./
COPY apps/api/src ./apps/api/src
RUN pip install --no-cache-dir .

RUN useradd --create-home --uid 10001 pathik
USER pathik
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/healthz')"
CMD ["uvicorn", "pathik.api.main:app", "--app-dir", "apps/api/src", "--host", "0.0.0.0", "--port", "8000"]
