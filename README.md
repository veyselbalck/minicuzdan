# minicuzdan

Küçük bir cüzdan API'si (hesap aç, bakiye, transfer) ve onu çalıştıran altyapı.
Amaç uygulamanın kendisi değil; bir servisi **paketlemek, sunucuya kurmak, yedeklemek, otomatik test edip yayınlamak, Kubernetes'te çalıştırmak, izlemek ve arıza anında teşhis etmek**. Junior System & Cloud Engineer rolüne hazırlık için uçtan uca kurduğum bir laboratuvar.

![Grafana paneli](docs/img/grafana-normal.png)

## Neler var

| Alan | Ne yaptım | Nerede |
|---|---|---|
| Uygulama | Django REST + Postgres. Transfer `transaction.atomic` + `select_for_update` (satırlar id sırasıyla kilitlenir, race condition ve deadlock'a karşı). Para `Decimal`, DB'de bakiye ≥ 0 kısıtı. 9 test (rollback testi dahil). | `wallet/` |
| Container | Multi-stage Dockerfile, root olmayan kullanıcı (uid 10001), kod salt okunur. Ayarlar ortam değişkenlerinden (12-factor), DEBUG varsayılan kapalı. | `Dockerfile`, `config/settings.py` |
| Yerel ortam | compose: db → migrate (tek seferlik) → app → nginx, healthcheck'lerle sıralı açılış. DB portu dışarıya kapalı. | `compose.yaml` |
| Sunucu | Hyper-V'de Ubuntu Server 24.04: kendi NAT ağı ve sabit IP, SSH sadece anahtarla, root girişi kapalı, ufw. Uygulama sudo'suz `deploy` hesabıyla systemd servisi olarak; nginx'te TLS, dışarıya sadece 22 ve 443. | `compose.prod.yaml`, `nginx/prod.conf` |
| Yedek | Her gece systemd timer ile `pg_dump`; geçici isimle yazılır, `pg_restore --list` ile doğrulanır, atomik olarak yeniden adlandırılır, 7 gün saklanır. Ayrı bir veritabanına geri yükleme tatbikatı yapıldı. | `scripts/backup.sh`, `deploy/` |
| CI | GitHub Actions: testler gerçek Postgres'e karşı + `check --deploy`; geçerse image commit sha'sıyla `ghcr.io`'ya. En az yetki (`packages: write` sadece image job'unda). | `.github/workflows/ci.yml` |
| Kubernetes | minikube: 2 replica, requests/limits, readiness (`/health`) ve liveness (TCP, bilerek DB'den bağımsız), Postgres StatefulSet + PVC, migration Job, ConfigMap/Secret, Ingress. Rolling update (`maxUnavailable: 0`) ve `kubectl rollout undo` denendi. | `k8s/` |
| İzleme | Uygulamaya Prometheus metrikleri (istek sayısı, gecikme histogramı, transfer sonucu; gunicorn çoklu worker desteğiyle). kube-prometheus-stack (Helm), ServiceMonitor, 2 alarm kuralı ve Grafana paneli git'te kod olarak. | `wallet/metrics.py`, `k8s/monitoring/` |
| Arıza tatbikatı | DB bilerek durduruldu; belirti → tespit → kök neden → çözüm → önlem raporu. | [`docs/incidents/001-db-down.md`](docs/incidents/001-db-down.md) |

## Mimari

```
                    ┌──────────── GitHub ────────────┐
   git push ──────► │ Actions: test (Postgres) ─► build ─► ghcr.io/veyselbalck/minicuzdan:sha-xxxxxxx
                    └────────────────────────────────┘                         │ image çekilir
                                                                               ▼
 Kubernetes (minikube)                                                          
   Ingress (nginx) ─► Service app ─► Deployment app ×2 ─► Service db ─► StatefulSet db-0 ─► PVC 1Gi
                                          ▲ /metrics
                     Prometheus ──────────┘ ─► Grafana paneli, alarm kuralları

 Sunucu (Hyper-V VM, 192.168.50.10)
   ufw 22/443 ─► nginx :443 TLS ─► app (gunicorn) ─► postgres (volume)   ← systemd: minicuzdan.service
                                                    └─ pg_dump her gece ← systemd: minicuzdan-backup.timer
```

## API

| Yöntem | Yol | Açıklama |
|---|---|---|
| `POST` | `/accounts` | `{"owner": "Ayse", "balance": "500.00"}` |
| `GET` | `/accounts/<id>` | Hesap ve bakiye |
| `POST` | `/transfers` | `{"from_account": 1, "to_account": 2, "amount": "120.00"}` (yetersiz bakiye → 400) |
| `GET` | `/health` | DB'ye `SELECT 1`; ulaşılamazsa 503 |
| `GET` | `/metrics` | Prometheus formatında metrikler |

## Çalıştırma

**Testler (yerel, SQLite):**
```bash
python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
DJANGO_DEBUG=1 python manage.py test
```

**compose (yerel, Postgres + nginx, http://localhost:8080):**
```bash
cp .env.example .env    # "degistir-beni" yazan değerleri doldur
docker compose up -d --build
curl -sS http://localhost:8080/health
```

**Kubernetes (minikube):**
```bash
minikube start --driver=docker --cpus=2 --memory=4096
minikube addons enable ingress
kubectl apply -f k8s/00-namespace.yaml -f k8s/10-config.yaml
# Sırlar git'te değil; o anda rastgele üretilip doğrudan cluster'a verilir
kubectl -n minicuzdan create secret generic minicuzdan-secrets \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 24)" \
  --from-literal=DJANGO_SECRET_KEY="$(openssl rand -base64 48)"
kubectl apply -f k8s/20-postgres.yaml && kubectl -n minicuzdan rollout status statefulset/db
kubectl apply -f k8s/30-migrate-job.yaml && kubectl -n minicuzdan wait --for=condition=complete job/migrate
kubectl apply -f k8s/40-app.yaml -f k8s/50-ingress.yaml && kubectl -n minicuzdan rollout status deployment/app
curl -sS --resolve minicuzdan.k8s.local:80:$(minikube ip) http://minicuzdan.k8s.local/health
```

**İzleme:**
```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm upgrade --install kps prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace -f k8s/monitoring/values.yaml --wait
kubectl apply -f k8s/monitoring/
kubectl -n monitoring port-forward svc/kps-grafana 3000:80    # http://localhost:3000, panel: "minicuzdan"
```

## Bilinçli tasarım kararları
- **Liveness DB'ye bakmıyor.** DB düşünce bütün app pod'larını yeniden başlatmak sorunu çözmez, büyütür. Readiness ise DB'ye bakar; ulaşılamayan pod trafikten çıkar. Tatbikatta doğrulandı: DB yokken RESTARTS 0 kaldı.
- **Migration ayrı iş** (compose'ta ayrı servis, Kubernetes'te Job): iki replica aynı anda migrate'e girip yarışmasın.
- **Image etiketi `latest` değil commit sha'sı:** hangi kodun çalıştığı belli, geri dönüş mümkün.
- **Metrik etiketlerinde URL değil URL kalıbı** (`accounts/<int:pk>`): her hesap id'si ayrı zaman serisi olmasın.
- **Docker publish ettiği portlarda ufw'yi atlar** (iptables DNAT). Sunucuda bu yüzden sadece 443 publish edildi, veritabanı hiç publish edilmedi.

## Bilinen eksikler / sıradakiler
Dürüst durum; bunlar henüz yapılmadı:
- **CD yok:** CI image üretiyor, deploy elle (`kubectl apply`). VM'deki kurulum ayrıca daha eski bir yerel build ile çalışıyor; ghcr.io'dan çekecek hale getirilmedi.
- Alertmanager kapalı; alarmlar sadece Prometheus arayüzünde görünüyor, bildirim kanalı yok.
- TLS sertifikası self-signed; Kubernetes Ingress'te TLS yok.
- `/metrics` Ingress üzerinden dışarıya da açık; üretimde sadece cluster içinden erişilmeli.
- Tek Postgres pod'u (yedekli değil); yedekler aynı sunucuda duruyor (başka bir yere kopyalanmıyor).
- Sonraki adımlar: Ansible ile sunucu kurulumu (Ubuntu + Rocky Linux), disk-dolu ve hatalı-deploy tatbikatları.
