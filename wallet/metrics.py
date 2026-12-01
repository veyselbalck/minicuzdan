"""Prometheus metrikleri: /metrics endpoint'i ve istek sayan middleware.

gunicorn birden çok worker (ayrı süreç) çalıştırıyor. Her süreç kendi sayacını tutar;
PROMETHEUS_MULTIPROC_DIR verilmişse süreçler sayaçlarını o klasöre yazar ve /metrics
hepsini toplayıp tek sonuç döner. Verilmemişse (testler, runserver) normal tek süreç modu.
"""
import os
import time

from django.http import Http404, HttpResponse
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    REGISTRY,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
    multiprocess,
)

REQUESTS = Counter(
    "minicuzdan_http_requests",
    "HTTP istek sayısı",
    ["method", "route", "status"],
)
LATENCY = Histogram(
    "minicuzdan_http_request_duration_seconds",
    "HTTP istek süresi (saniye)",
    ["method", "route"],
)
TRANSFERS = Counter(
    "minicuzdan_transfers",
    "Transfer denemeleri, sonuca göre",
    ["result"],
)


class MetricsMiddleware:
    """Her isteğin süresini ve durum kodunu sayar."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start = time.perf_counter()
        response = self.get_response(request)
        match = getattr(request, "resolver_match", None)
        # URL'nin kendisi değil kalıbı ("accounts/<int:pk>"): her hesap id'si ayrı bir
        # zaman serisi olmasın (etiket patlaması Prometheus'u şişirir).
        route = match.route if match else "unmatched"
        if route != "metrics":
            LATENCY.labels(request.method, route).observe(time.perf_counter() - start)
            REQUESTS.labels(request.method, route, str(response.status_code)).inc()
        return response


# Metrikler sadece bu porttan verilir. SERVER_PORT, isteğin geldiği dinleme soketinin
# portudur (gunicorn doldurur, Host başlığından gelmez), yani dışarıdan taklit edilemez.
METRICS_PORT = os.environ.get("METRICS_PORT", "9100")


def metrics_view(request):
    # Uygulama portundan (8000) gelen /metrics isteği: yokmuş gibi davran.
    # Böylece nginx ve Ingress /metrics'i dışarıya taşıyamaz.
    if request.META.get("SERVER_PORT") != METRICS_PORT:
        raise Http404()
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
    else:
        registry = REGISTRY
    return HttpResponse(generate_latest(registry), content_type=CONTENT_TYPE_LATEST)
