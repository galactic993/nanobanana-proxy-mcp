# Cloud Run — Python 3.11
FROM python:3.11-slim-bookworm

WORKDIR /app

RUN useradd --create-home --uid 65532 appuser

COPY pyproject.toml ./
COPY src ./src

RUN pip install --no-cache-dir .

USER appuser
ENV PYTHONUNBUFFERED=1
EXPOSE 8080

CMD ["nanobanana-proxy"]
