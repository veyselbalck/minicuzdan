# gunicorn ayarları (Dockerfile'daki CMD bunu okur).
import os
import shutil

from prometheus_client import multiprocess

# 8000: uygulama trafiği (nginx / Ingress buraya gelir).
# 9100: sadece /metrics (Prometheus pod'a doğrudan gelir). Dışarıya hiç yayınlanmaz.
bind = ["0.0.0.0:8000", "0.0.0.0:9100"]
workers = int(os.environ.get("GUNICORN_WORKERS", "2"))
accesslog = "-"


def on_starting(server):
    # Worker'lar metrik dosyalarını bu klasöre yazar. Açılışta eski sayaçları temizle.
    path = os.environ.get("PROMETHEUS_MULTIPROC_DIR")
    if path:
        shutil.rmtree(path, ignore_errors=True)
        os.makedirs(path, exist_ok=True)


def child_exit(server, worker):
    # Ölen worker'ın dosyalarını "kapandı" olarak işaretle
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        multiprocess.mark_process_dead(worker.pid)
