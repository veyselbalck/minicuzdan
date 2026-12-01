# ---------- 1. aşama: builder (paketleri kuran atölye) ----------
FROM python:3.12-slim AS builder

# Paketleri ayrı bir venv'e kur, sonra bu klasörü olduğu gibi taşıyacağız
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Önce SADECE requirements.txt: kod değişince bu katman önbellekten gelir, pip tekrar çalışmaz
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt


# ---------- 2. aşama: runtime (sadece çalışmak için gerekenler) ----------
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    PROMETHEUS_MULTIPROC_DIR=/tmp/prometheus

# Root olmayan sistem kullanıcısı (sabit UID: Kubernetes'te runAsUser ile eşleşsin).
# Ev klasörü /home/app: gunicorn oraya kontrol dosyası yazıyor; kod (/app) yine salt okunur.
RUN useradd --system --uid 10001 --create-home app

WORKDIR /app

# Atölyeden sadece hazır venv'i al
COPY --from=builder /opt/venv /opt/venv

# Kod root'a ait kalır; app kullanıcısı okuyabilir ama değiştiremez
COPY . .

USER app

# 8000 uygulama, 9100 sadece metrik (belgeleme amaçlı; dışarı açmak için ayrıca publish gerekir)
EXPOSE 8000 9100

# bind, worker sayısı ve metrik klasörü hazırlığı gunicorn.conf.py'de
CMD ["gunicorn", "-c", "gunicorn.conf.py", "config.wsgi:application"]
