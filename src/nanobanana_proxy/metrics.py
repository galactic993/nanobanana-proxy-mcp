"""Prometheus metrics (/metrics)."""

from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

GENERATIONS = Counter(
    "nanobanana_image_generations_total",
    "Image generation attempts",
    ["result"],
)
LATENCY = Histogram(
    "nanobanana_generate_latency_seconds",
    "End-to-end generate_image latency",
    buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60),
)


def metrics_response() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
