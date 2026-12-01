# minicuzdan

**minicuzdan**, hesap açma, bakiye sorgulama ve para transferi yapan küçük bir cüzdan API'si. Asıl odak uygulamanın kendisi değil, onu çalıştıran altyapı.

Bu projede bir servisi baştan sona ayağa kaldırmayı denedim. Önce Docker ile paketleyip bir Linux sunucuya kurdum ve veritabanının düzenli yedeğini aldım. Ardından GitHub Actions ile her değişiklikte testlerin çalışmasını ve image'ın otomatik yayınlanmasını sağladım. Son olarak servisi Kubernetes'te çalıştırdım, Prometheus ve Grafana ile izledim. Bilerek bir veritabanı arızası çıkarıp nasıl fark edildiğini ve çözüldüğünü olay raporu olarak yazdım.

Junior System & Cloud Engineer rolüne hazırlanırken ev laboratuvarımda kurdum.

![Grafana paneli](docs/img/grafana-normal.png)

## Neler yaptım

### Uygulama
Django REST Framework ve PostgreSQL ile yazılmış küçük bir API. Para transferi tek bir veritabanı işlemi (transaction) içinde yapılıyor: ya iki hesap birden güncelleniyor ya da hiçbiri. Aynı anda gelen iki transfer birbirini ezmesin diye ilgili satırlar kilitleniyor. Kilitler her zaman id sırasıyla alındığı için iki işlemin sonsuza kadar birbirini beklemesi (deadlock) de önleniyor.

Tutarlar küsurat hatası olmasın diye `float` değil `Decimal` olarak tutuluyor. Bakiyenin eksiye düşmemesi hem kodda hem de veritabanındaki bir kısıtla garanti ediliyor. Toplam 9 test var; bunlardan biri, transfer yarıda hata verirse paranın geri alındığını (rollback) kontrol ediyor.

📁 `wallet/`

### Container
Uygulama iki aşamalı (multi-stage) bir Dockerfile ile paketleniyor. Bağımlılıklar ilk aşamada kuruluyor, son image'a sadece çalışmak için gerekenler giriyor. Container içinde uygulama root olarak değil, yetkisi kısıtlı ayrı bir kullanıcıyla (uid 10001) çalışıyor ve kendi kod dosyalarını değiştiremiyor.

Şifre, gizli anahtar gibi ayarlar koda yazılmıyor, ortam değişkenlerinden okunuyor (12-factor). Debug modu varsayılan olarak kapalı. Gizli anahtar verilmezse uygulama hiç açılmıyor; yanlış ayarla sessizce çalışmaktansa baştan hata veriyor.

📁 `Dockerfile`, `config/settings.py`

### Yerel ortam
Docker Compose ile dört servis sırayla ayağa kalkıyor: önce veritabanı, sonra bir kerelik migration, sonra uygulama, en son nginx. Her servis bir öncekinin gerçekten hazır olmasını (healthcheck) bekliyor. Veritabanının portu dışarıya açılmıyor; ona sadece uygulama ulaşabiliyor.

📁 `compose.yaml`

### Sunucu
Hyper-V üzerinde bir Ubuntu Server 24.04 sanal makinesi kurdum ve ona kendi NAT ağında sabit bir IP verdim. SSH'a sadece anahtarla girilebiliyor; şifreyle ve root olarak giriş kapalı. Güvenlik duvarı (ufw) dışarıya yalnızca 22 (SSH) ve 443 (HTTPS) portlarını açıyor.

Uygulama, sudo yetkisi olmayan ayrı bir `deploy` kullanıcısıyla, systemd servisi olarak çalışıyor. Sunucu yeniden başladığında kendiliğinden açılıyor. Önünde TLS ile çalışan bir nginx var (self-signed sertifika).

📁 `compose.prod.yaml`, `nginx/prod.conf`

### Yedekleme
Her gece bir systemd timer veritabanının yedeğini (`pg_dump`) alıyor. Yedek önce geçici bir isimle yazılıyor, sonra okunabilir olduğu kontrol ediliyor ve ancak o zaman asıl adına çevriliyor. Böylece yarım kalmış bir dosya hiçbir zaman sağlam bir yedek gibi görünmüyor. 7 günden eski yedekler otomatik olarak siliniyor.

Yedeğin gerçekten işe yaradığını görmek için onu ayrı bir veritabanına geri yükleyip verileri kontrol ettim (restore tatbikatı).

📁 `scripts/backup.sh`, `deploy/`

### CI (sürekli entegrasyon)
Her push'ta GitHub Actions testleri gerçek bir PostgreSQL'e karşı çalıştırıyor ve Django'nun güvenlik kontrolünden (`check --deploy`) geçiriyor. Testler geçerse image üretiliyor ve commit kimliğiyle (sha) `ghcr.io`'ya yükleniyor. Image yükleme yetkisi sadece bu işi yapan adıma verildi (en az yetki ilkesi).

📁 `.github/workflows/ci.yml`

### Kubernetes
Uygulamayı minikube üzerinde iki kopya (replica) halinde çalıştırdım. Her pod'un ne kadar CPU ve bellek kullanabileceği sınırlı. Kubernetes her pod için iki ayrı kontrol yapıyor: readiness, pod'un trafik almaya hazır olup olmadığına `/health` ile bakıyor; liveness ise sadece sürecin ayakta olup olmadığına bakıyor. Neden ayrı olduklarını aşağıda anlattım.

Veritabanı kalıcı diski olan bir StatefulSet olarak, migration ise ayrı bir Job olarak çalışıyor. Ayarlar ConfigMap'te, şifreler Secret'ta duruyor; dışarıdan erişim Ingress üzerinden. Yeni sürümü kesinti olmadan yayınlamayı (rolling update) ve `kubectl rollout undo` ile eski sürüme geri dönmeyi denedim.

📁 `k8s/`

### İzleme
Uygulama, Prometheus'un okuyabileceği metrikler üretiyor: istek sayısı, yanıt süresi ve başarılı/başarısız transfer sayısı. Gunicorn birden fazla worker ile çalıştığı için metrikler tüm worker'lardan birlikte toplanıyor.

Prometheus ve Grafana'yı Helm ile kurdum (kube-prometheus-stack). Prometheus'un uygulamayı bulması için gereken tanım (ServiceMonitor), iki alarm kuralı ve Grafana paneli git'te kod olarak duruyor; arayüzden elle tıklanarak oluşturulmadı.

📁 `wallet/metrics.py`, `k8s/monitoring/`

### Arıza tatbikatı
Veritabanını bilerek durdurdum ve sistemin bunu nasıl gösterdiğini izledim. Belirtiyi, nasıl tespit ettiğimi, kök nedeni, çözümü ve bir daha olmaması için alınabilecek önlemleri bir olay raporunda yazdım.

📄 [`docs/incidents/001-db-down.md`](docs/incidents/001-db-down.md)

## Mimari

Aynı uygulama iki ayrı ortamda çalışıyor: Kubernetes'te (minikube) ve Hyper-V'deki sunucuda. Image'lar GitHub Actions tarafından üretilip `ghcr.io`'ya konuyor.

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

API'de beş uç nokta var. Hesap açılırken başlangıç bakiyesi verilebiliyor.

| Yöntem | Yol | Açıklama |
|---|---|---|
| `POST` | `/accounts` | Hesap açar. Örnek: `{"owner": "Ayse", "balance": "500.00"}` |
| `GET` | `/accounts/<id>` | Hesabı ve bakiyesini döner. |
| `POST` | `/transfers` | Para gönderir. Örnek: `{"from_account": 1, "to_account": 2, "amount": "120.00"}`. Bakiye yetmezse 400 döner. |
| `GET` | `/health` | Veritabanına `SELECT 1` gönderir. Ulaşamazsa 503 döner. |
| `GET` | `/metrics` | Prometheus formatında metrikleri döner. |

## Çalıştırma

**Testler.** Yerelde SQLite ile, Docker olmadan çalışır:
```bash
python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
DJANGO_DEBUG=1 python manage.py test
```

**Docker Compose.** PostgreSQL ve nginx ile birlikte açılır, adres http://localhost:8080 olur:
```bash
cp .env.example .env    # "degistir-beni" yazan değerleri doldur
docker compose up -d --build
curl -sS http://localhost:8080/health
```

**Kubernetes (minikube).** Şifreler git'te tutulmuyor; kurulum sırasında rastgele üretilip doğrudan cluster'a veriliyor:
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

**İzleme.** Prometheus ve Grafana Helm ile kurulur, panel ve alarmlar git'ten uygulanır:
```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm upgrade --install kps prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace -f k8s/monitoring/values.yaml --wait
kubectl apply -f k8s/monitoring/
kubectl -n monitoring port-forward svc/kps-grafana 3000:80    # http://localhost:3000, panel: "minicuzdan"
```

## Bilinçli tasarım kararları

**Liveness veritabanına bakmıyor.** Veritabanı çöktüğünde uygulama pod'larını yeniden başlatmak sorunu çözmez, aksine büyütür. Bu yüzden liveness sadece uygulamanın ayakta olup olmadığına bakıyor. Readiness ise veritabanını kontrol ediyor: veritabanına ulaşamayan pod yeniden başlatılmıyor, sadece trafikten çıkarılıyor. Tatbikatta bunu doğruladım; veritabanı yokken pod'lar hiç yeniden başlamadı (RESTARTS 0).

**Migration ayrı bir iş olarak çalışıyor.** Compose'ta ayrı bir servis, Kubernetes'te bir Job. Migration uygulamanın içinde olsaydı, iki kopya aynı anda veritabanı şemasını değiştirmeye çalışıp birbirine karışabilirdi.

**Image etiketi `latest` değil, commit sha'sı.** Böylece hangi kodun çalıştığı her zaman belli oluyor. Sorun çıkarsa belirli bir sürüme geri dönülebiliyor.

**Metriklerde URL'nin kendisi değil kalıbı kullanılıyor.** `/accounts/5` yerine `accounts/<int:pk>` kaydediliyor. Aksi halde her hesap numarası Prometheus'ta ayrı bir zaman serisi oluşturur ve veri gereksiz yere şişer.

**Docker, açtığı portlarda ufw'yi atlıyor.** Docker kendi iptables kurallarını ufw'den önce işlettiği için ufw'de kapalı görünen bir port yine de erişilebilir olabiliyor. Bu yüzden sunucuda dışarıya sadece 443 açıldı, veritabanının portu hiç açılmadı.

## Bilinen eksikler ve sıradakiler

Bunlar henüz yapılmadı:

- **Otomatik deploy (CD) yok.** CI image'ı üretiyor ama yayına alma elle yapılıyor (`kubectl apply`). Sunucudaki kurulum da hâlâ yerelde build edilmiş daha eski bir image ile çalışıyor; `ghcr.io`'dan çekecek hale getirilmedi.
- **Alarmlar kimseye bildirilmiyor.** Alertmanager kapalı, alarmlar sadece Prometheus arayüzünde görünüyor.
- **Sertifika self-signed.** Kubernetes tarafındaki Ingress'te ise TLS hiç yok.
- **`/metrics` dışarıya açık.** Ingress üzerinden herkes erişebiliyor. Gerçek bir ortamda sadece cluster içinden erişilebilmeli.
- **Veritabanı tek kopya, yedekler aynı sunucuda.** Sunucu kaybolursa yedekler de gider, çünkü başka bir yere kopyalanmıyorlar.
- **Sıradakiler:** Ansible ile sunucu kurulumu (Ubuntu ve Rocky Linux), disk dolması ve hatalı deploy tatbikatları.
