# minicuzdan

Hesap açma, bakiye sorgulama ve para transferi sunan bir cüzdan API'si ile bu servisi çalıştıran altyapı. Proje; container'laştırma, Linux sunucuya dağıtım, yedekleme, CI, Kubernetes, izleme ve olay yönetimini uçtan uca kapsayan kişisel bir laboratuvar çalışmasıdır.

![Grafana paneli](docs/img/grafana-normal.png)

## Kapsam

| Alan | Uygulama |
|---|---|
| Uygulama | Django REST Framework, PostgreSQL. Transferler `transaction.atomic` ve `select_for_update` ile; deadlock'a karşı sıralı kilitleme. |
| Container | Multi-stage Dockerfile, root olmayan kullanıcı, ortam değişkenleriyle yapılandırma (12-factor). |
| Sunucu | Ubuntu Server 24.04 (Hyper-V). Anahtar tabanlı SSH, ufw (22/443), nginx ile TLS, systemd servisi. |
| Yedekleme | Gecelik `pg_dump` (systemd timer), bütünlük doğrulaması, 7 gün saklama. Geri yükleme testi yapıldı. |
| CI | GitHub Actions: PostgreSQL'e karşı test, image build, commit sha etiketiyle `ghcr.io`'ya yayın. |
| Kubernetes | minikube. 2 replika, readiness/liveness probe, StatefulSet + PVC, migration Job, Ingress, rolling update ve rollback. |
| İzleme | Prometheus metrikleri, kube-prometheus-stack, ServiceMonitor, alarm kuralları ve Grafana paneli (kod olarak). |
| Olay yönetimi | Planlı veritabanı kesintisi tatbikatı ve olay raporu. |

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

## Arıza tatbikatı: veritabanı kesintisi

Veritabanı planlı olarak durduruldu. Readiness kontrolü başarısız olan pod'lar yeniden başlatılmadan trafikten çıkarıldı ve `MinicuzdanHazirPodYok` alarmı yaklaşık bir dakika içinde tetiklendi. Veritabanı geri açıldığında servis veri kaybı olmadan normale döndü.

Zaman çizelgesi, kök neden ve önlemler: [`docs/incidents/001-db-down.md`](docs/incidents/001-db-down.md)

![Kesinti sırasında Grafana](docs/img/grafana-db-down.png)

![Prometheus alarm durumu](docs/img/prometheus-alert-firing.png)

## Tasarım kararları

- **Liveness veritabanından bağımsız.** Veritabanı kesintisinde pod'lar yeniden başlatma döngüsüne girmez; readiness pod'u yalnızca trafikten çıkarır.
- **Migration ayrı bir iş olarak çalışır** (Compose'ta servis, Kubernetes'te Job). Replikalar aynı anda şema değiştirmeye çalışmaz.
- **Image etiketi `latest` değil, commit sha.** Çalışan sürüm izlenebilir ve geri alınabilir.
- **Metrik etiketlerinde URL değil URL kalıbı** (`accounts/<int:pk>`). Yüksek kardinalitenin önüne geçer.
- **Docker'ın yayınladığı portlar ufw'yi atlar** (iptables DNAT). Sunucuda yalnızca 443 yayınlanır, veritabanı portu açılmaz.

## API

| Yöntem | Yol | Açıklama |
|---|---|---|
| `POST` | `/accounts` | Hesap açar: `{"owner": "Ayse", "balance": "500.00"}` |
| `GET` | `/accounts/<id>` | Hesap ve bakiye |
| `POST` | `/transfers` | Transfer: `{"from_account": 1, "to_account": 2, "amount": "120.00"}`. Yetersiz bakiyede 400. |
| `GET` | `/health` | Veritabanı kontrolü. Ulaşılamazsa 503. |
| `GET` | `/metrics` | Prometheus metrikleri |

## Çalıştırma

<details>
<summary>Testler (SQLite)</summary>

```bash
python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
DJANGO_DEBUG=1 python manage.py test
```
</details>

<details>
<summary>Docker Compose (http://localhost:8080)</summary>

```bash
cp .env.example .env    # "degistir-beni" değerlerini doldurun
docker compose up -d --build
curl -sS http://localhost:8080/health
```
</details>

<details>
<summary>Kubernetes (minikube)</summary>

```bash
minikube start --driver=docker --cpus=2 --memory=4096
minikube addons enable ingress
kubectl apply -f k8s/00-namespace.yaml -f k8s/10-config.yaml
kubectl -n minicuzdan create secret generic minicuzdan-secrets \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 24)" \
  --from-literal=DJANGO_SECRET_KEY="$(openssl rand -base64 48)"
kubectl apply -f k8s/20-postgres.yaml && kubectl -n minicuzdan rollout status statefulset/db
kubectl apply -f k8s/30-migrate-job.yaml && kubectl -n minicuzdan wait --for=condition=complete job/migrate
kubectl apply -f k8s/40-app.yaml -f k8s/50-ingress.yaml && kubectl -n minicuzdan rollout status deployment/app
curl -sS --resolve minicuzdan.k8s.local:80:$(minikube ip) http://minicuzdan.k8s.local/health
```
</details>

<details>
<summary>İzleme (Prometheus + Grafana)</summary>

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm upgrade --install kps prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace -f k8s/monitoring/values.yaml --wait
kubectl apply -f k8s/monitoring/
kubectl -n monitoring port-forward svc/kps-grafana 3000:80    # http://localhost:3000
```
</details>

## Bilinen kısıtlar

- CD yok; dağıtım manuel. Sunucu henüz `ghcr.io` image'ına geçirilmedi.
- Alertmanager devre dışı; bildirim kanalı yok.
- Self-signed sertifika; Kubernetes Ingress'te TLS yok.
- `/metrics` Ingress üzerinden erişilebilir durumda.
- Tek PostgreSQL instance; yedekler sunucu dışına kopyalanmıyor.

**Yol haritası:** Ansible ile sunucu kurulumu (Ubuntu, Rocky Linux), disk doluluğu ve hatalı deploy tatbikatları.
