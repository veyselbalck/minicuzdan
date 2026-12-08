# minicuzdan

[English](README.md) | **Türkçe**

Hesap açma, bakiye sorgulama ve para transferi sunan bir cüzdan API'si ile bu servisi çalıştıran altyapı. Proje; container'laştırma, Linux sunucuya dağıtım, yapılandırma yönetimi, AWS S3'e yedekleme, CI, Kubernetes, izleme ve olay yönetimini uçtan uca kapsayan kişisel bir laboratuvar çalışmasıdır.

![Grafana paneli](docs/img/grafana-normal.png)

## Kapsam

### Uygulama
Django REST Framework ve PostgreSQL ile geliştirilmiş bir API. Transferler tek bir transaction içinde gerçekleşir; eşzamanlı isteklerde tutarlılık `select_for_update` ile satır kilitleme yoluyla sağlanır ve kilitler sabit sırayla alındığı için deadlock oluşmaz. Tutarlar `Decimal` olarak tutulur, negatif bakiye veritabanı kısıtıyla engellenir. Rollback senaryosu dahil 10 test bulunur.

### Container
Multi-stage Dockerfile ile son image yalnızca çalışma zamanı bağımlılıklarını içerir. Uygulama root olmayan bir kullanıcıyla çalışır ve kod dizinine yazamaz. Yapılandırma ve gizli bilgiler ortam değişkenlerinden okunur (12-factor); gizli anahtar tanımlı değilse uygulama başlamaz.

### Sunucu
Hyper-V üzerinde Ubuntu Server 24.04, ayrı bir NAT ağında sabit IP ile çalışır. SSH yalnızca anahtar ile erişilebilir, parola ve root girişi kapalıdır; ufw yalnızca 22 ve 443 portlarına izin verir. Servis, sudo yetkisi olmayan `deploy` kullanıcısıyla systemd altında çalışır ve önünde TLS sonlandıran nginx bulunur. Sunucu image derlemez; CI'ın test edip `ghcr.io`'ya yayınladığı image'ı commit sha etiketiyle çeker. Sunucudaki image digest'i registry'deki ile karşılaştırılarak aynı olduğu doğrulanmıştır.

### Yapılandırma yönetimi (Ansible)
Ubuntu Server 24.04 ve Rocky Linux 9 sunucuları tek bir Ansible playbook'uyla yönetilir. `baseline` rolü her sunucuya yetkili SSH anahtarlarını, parola ve root girişini kapatan sshd ayarını, güvenlik duvarını, UTC saat dilimini ve otomatik güvenlik güncellemelerini uygular. Dağıtım farkları (ufw / firewalld, unattended-upgrades / dnf-automatic, paket ve servis adları) `ansible_os_family` ile ayrılır. sshd ve Docker ayar dosyaları diske yazılmadan önce `sshd -t` ve `dockerd --validate` ile doğrulanır.

Her değişiklik önce `--check --diff` ile kuru çalıştırılır; ikinci çalıştırmada iki sunucuda da `changed=0` alınarak playbook'un idempotent olduğu doğrulanmıştır. Docker'ı yeniden başlatmak uygulamada kesinti demek olduğu için `daemon.json` değiştiğinde playbook yalnızca uyarır; yeniden başlatma açık bir izinle (`-e docker_restart_allowed=true`) bakım penceresine bırakılır.

### Yedekleme
Veritabanı her gece systemd timer ile `pg_dump` alınarak yedeklenir. Yedek önce geçici dosyaya yazılır, `pg_restore --list` ile doğrulanır ve ardından atomik olarak yeniden adlandırılır; böylece yarım kalan bir dosya geçerli yedek gibi görünmez. 7 günden eski yedekler silinir. Yedekler ayrı bir veritabanına geri yüklenerek test edilmiştir.

Doğrulanan yedek aynı iş içinde AWS S3'e (eu-north-1) kopyalanır; sunucunun diski kaybedilse de yedek sunucu dışında kalır. Sunucudaki IAM kullanıcısının tek yetkisi bucket'ın `postgres/` önekine dosya yazmaktır: yedekleri listeleyemez, okuyamaz, silemez. Sunucu ele geçirilse bile eski yedekler sızdırılamaz ve fidye yazılımının ilk hedefi olan yedek silme mümkün olmaz. Bu sınırlar negatif testlerle doğrulanmıştır (listeleme, okuma, silme ve HTTP üzerinden yükleme reddedilir). Saklama süresini sunucu değil S3 yönetir: lifecycle kuralı yedekleri 30 gün sonra siler, versioning sayesinde üzerine yazılan ya da silinen bir dosya 7 gün daha geri alınabilir. Bucket herkese kapalıdır, diskte şifrelenir ve HTTPS dışındaki istekleri reddeder. Bucket ve IAM kuralları `aws/` klasöründe tutulur.

Geri yükleme felaket senaryosuna göre denenmiştir: en son yedek, yönetici oturumuyla S3'ten başka bir makineye indirildi, aynı ana sürümdeki geçici bir PostgreSQL'e yüklendi ve bakiyeler sunucudakiyle karşılaştırıldı. Tatbikatın ardından geçici veritabanı ve indirilen dosya silindi.

Yedek işi başarısız olursa (hata koduyla çıkış ya da 30 dakikalık zaman aşımı) systemd `OnFailure` ile bir bildirim servisi çalışır ve Kubernetes alarmlarının gittiği Telegram grubuna sunucu adını, sonucu ve o çalıştırmanın son log satırlarını gönderir. Bildirim servisi şablon bir unit'tir (`minicuzdan-notify@.service`); başka bir servise tek satırla bağlanabilir. Bot token'ı ortam değişkeni olarak verilmez: dosya root'a aittir, systemd onu `LoadCredential` ile yalnızca bu servisin görebildiği bir klasöre koyar ve token `ps` çıktısında görünmesin diye curl'e komut satırı yerine stdin'den verilir. Zincir, S3 bucket adını geçici bir drop-in ile bozan bir tatbikatla doğrulandı: yerel yedek alındı, S3 yüklemesi `NoSuchBucket` ile başarısız oldu ve bildirim iki saniye içinde geldi. Yerel yedeğin varlığı alarmı susturmaz; sunucu dışında kopyası olmayan bir yedek eksik sayılır.

![Yedek başarısızlığı bildirimi](docs/img/telegram-backup-failed.png)

### CI
Her push'ta GitHub Actions testleri gerçek bir PostgreSQL servisine karşı çalıştırır ve `manage.py check --deploy` ile güvenlik ayarlarını denetler. Testler geçerse image üretilir ve commit sha etiketiyle `ghcr.io`'ya yayınlanır. Paket yazma yetkisi yalnızca image job'una verilmiştir.

### CD (GitOps)
Kubernetes'teki uygulama Argo CD ile yönetilir. Argo CD, GitHub'daki `k8s/` klasörünü izler ve cluster'ı ona eşitler: sürüm yayınlamak image etiketini değiştiren bir commit, geri almak `git revert`'tür. Cluster'da elle yapılan değişiklikler (ör. `kubectl scale`) birkaç saniye içinde git'teki hale döndürülür. Migration bir sync hook'u olarak her senkronizasyonda veritabanından sonra, uygulamadan önce çalışır; başarısız olursa yeni sürüm yayınlanmaz. Yayınlama, geri alma ve kendiliğinden düzeltme ayrı ayrı denenmiştir; rolling update sırasında hazır pod sayısı 2'nin altına düşmemiştir.

Uygulamanın yanında iki Application daha vardır: izleme manifestleri (ServiceMonitor, alarm kuralları, Telegram yönlendirmesi, Grafana paneli) ve cert-manager'ın iç CA zinciri. Bir alarm eşiğini değiştirmek de böylece bir commit'tir. CA zincirinde otomatik silme (`prune`) bilerek kapalıdır: git'ten kaldırılan bir issuer silinmez, `OutOfSync` olarak görünür ve karar insana bırakılır.

![Argo CD: minicuzdan uygulama ağacı](docs/img/argocd-app-tree.png)
*Argo CD, `main` dalındaki commit'e (7087ddf) göre `Synced` ve `Healthy`. Ağaçta git'ten gelen kaynaklar ve Kubernetes'in onlardan ürettikleri (ReplicaSet, pod, PVC) görünür; çapa simgeli `migrate` Job'ı sync hook'udur. Eski ReplicaSet'ler `kubectl rollout undo` için saklanır.*

### Kubernetes
Uygulama minikube üzerinde 2 replika olarak, CPU ve bellek limitleriyle çalışır. Readiness probe `/health` üzerinden veritabanı erişimini, liveness probe ise yalnızca sürecin ayakta olduğunu kontrol eder. PostgreSQL kalıcı diskli bir StatefulSet, migration ayrı bir Job olarak çalışır; yapılandırma ConfigMap ve Secret ile, dış erişim Ingress ile sağlanır. Rolling update ve `kubectl rollout undo` ile geri alma test edilmiştir.

Ingress yalnızca HTTPS sunar; HTTP istekleri 308 ile yönlendirilir. Sertifikayı cert-manager, cluster içindeki kendi kök CA'sıyla imzalar. Uygulama sertifikası 90 gün geçerlidir ve bitişine 30 gün kala kendiliğinden yenilenir. İstemciler `-k` kullanmadan, yalnızca kök sertifikaya güvenerek doğrulama yapar.

Sertifikalar iki alarmla izlenir: bitişe 14 gün kalması (yenileme iki haftadır başarısız demektir) ve sertifikanın hazır olmaması. Alarm zinciri, eşiği 100 güne çeken geçici bir test kuralıyla Telegram'a kadar doğrulandı; test kuralı ardından silindi.

![Sertifika alarmı testi](docs/img/telegram-cert-test.png)

### İzleme
Uygulama istek sayısı, gecikme histogramı ve transfer sonuçlarına ait Prometheus metrikleri üretir; gunicorn'un çoklu worker yapısında metrikler birleştirilir. Prometheus ve Grafana kube-prometheus-stack (Helm) ile kurulur. Alarmlar Alertmanager üzerinden bir Telegram ekip grubuna gönderilir; sorun düzeldiğinde ayrıca çözüldü bildirimi gelir. ServiceMonitor, alarm kuralları, bildirim yönlendirmesi ve Grafana paneli repoda kod olarak tutulur; bot token'ı yalnızca Kubernetes Secret'ta bulunur.

## Mimari

```
                    ┌──────────── GitHub ────────────┐
   git push ──────► │ Actions: test (Postgres) ─► build ─► ghcr.io/veyselbalck/minicuzdan:sha-xxxxxxx
                    └────────────────────────────────┘                         │ image çekilir
        k8s/*.yaml (git) ◄── izler ── Argo CD ── eşitler ──┐                     ▼
 Kubernetes (minikube)                                     ▼
   Ingress (nginx, :443 TLS) ─► Service app ─► Deployment app ×2 ─► Service db ─► StatefulSet db-0 ─► PVC 1Gi
                                          ▲ :9100/metrics (yalnızca cluster içi)
                     Prometheus ──────────┘ ─► Grafana paneli
                         │ alarm kuralları
                         ▼
                     Alertmanager ─► Telegram (ekip grubu: FIRING / RESOLVED)

 Sunucu (Hyper-V VM, 192.168.50.10)
   ufw 22/443 ─► nginx :443 TLS ─► app (gunicorn) ─► postgres (volume)   ← systemd: minicuzdan.service
                                                    └─ pg_dump her gece ← systemd: minicuzdan-backup.timer
                                                         │ yerel kopya 7 gün
                                                         ▼ HTTPS, yalnızca s3:PutObject
                                                    AWS S3 (eu-north-1): versioning, lifecycle 30 gün

 Ansible (WSL) ── SSH ──► Ubuntu VM (192.168.50.10) + Rocky Linux VM (192.168.50.11)
                          baseline: sshd, ufw | firewalld, otomatik güvenlik güncellemeleri, UTC
                          docker_host (yalnızca Ubuntu VM): daemon.json adres havuzu
```

## Arıza tatbikatı: veritabanı kesintisi

Veritabanı planlı olarak durduruldu. Readiness kontrolü başarısız olan pod'lar yeniden başlatılmadan trafikten çıkarıldı ve alarm yaklaşık bir dakika içinde tetiklendi. Veritabanı geri açıldığında servis veri kaybı olmadan normale döndü.

Zaman çizelgesi, kök neden ve önlemler: [`docs/incidents/001-db-down.tr.md`](docs/incidents/001-db-down.tr.md)

### Grafana: kesinti sırasında panel
Hazır pod sayısı 0'a düştü, 5xx oranı yükseldi ve transfer trafiği kesildi. Pod bellek kullanımı sabit kaldı; pod'lar yeniden başlatılmadı.

![Kesinti sırasında Grafana paneli](docs/img/grafana-db-down.png)

### Prometheus: alarm durumu
- **`MinicuzdanHazirPodYok` — FIRING (kırmızı):** Hazır app pod'u 1 dakikadan uzun süre kalmadığı için tetiklendi.
- **`MinicuzdanYuksek5xx` — PENDING (sarı):** 5xx oranı %5 eşiğini aştı; alarma dönüşmeden önce 5 dakikalık bekleme süresi doluyordu.

![Prometheus alarm durumu](docs/img/prometheus-alert-firing.png)

### Toparlanma: kesintinin tamamı
Veritabanı 02:27'de durduruldu, 02:37'de yeniden başlatıldı (saatler UTC+3; olay raporunda UTC). Hazır pod sayısı 2 → 0 → 2 seyretti, `/health` yanıtları 503'ten tekrar 200'e döndü ve 5xx oranı %0'a indi. App pod'larının bellek serisi kesintisizdir, yani pod'lar yeniden başlatılmadı; `db-0` serisindeki boşluk veritabanının kapalı kaldığı süreyi gösterir. Kesinti sonrasında bakiyeler kontrol edildi, veri kaybı yoktu.

![Toparlanma sonrası Grafana paneli](docs/img/grafana-recovery.png)

### Bildirim: Alertmanager → Telegram
Tatbikat Alertmanager kurulduktan sonra iki kez tekrarlandı.

**Birinci tekrar** iki sorunu ortaya çıkardı:
- Bildirimde metriği toplayan aracın etiketleri (`pod=kps-kube-state-metrics-…`, `instance=10.244.0.4:8080`) yer alıyordu. Bu bilgi nöbetçiyi arızalı servis yerine izleme bileşenine yönlendirebilirdi.
- 5xx alarmı, veritabanı düzeldikten yaklaşık iki dakika sonra tetiklendi. Hataların tamamı kubelet'in `/health` readiness kontrollerinden geliyordu, kullanıcı trafiği yoktu. 5 dakikalık `rate` penceresi kesinti bittikten sonra da hataları içermeye devam ettiği için alarm geç çaldı.

Kurallar buna göre düzeltildi: hazır pod alarmı yalnızca `namespace` ve `deployment` etiketlerini taşıyor, 5xx oranı ise `/health` dışındaki isteklerden hesaplanıyor; sağlık durumu zaten hazır pod alarmının kapsamında.

**İkinci tekrar** düzeltmeyi doğruladı. Veritabanı 15:53'te durduruldu, bildirim 15:54'te geldi; 15:55'te açıldı, çözüldü bildirimi 15:59'da geldi. 5xx alarmı tetiklenmedi.

| Tetiklendi | Çözüldü |
|---|---|
| ![Telegram FIRING bildirimi](docs/img/telegram-firing.png) | ![Telegram RESOLVED bildirimi](docs/img/telegram-resolved.png) |

Çözüldü bildiriminde iki kayıt görünür: üstteki, kural düzeltilmeden önce oluşan alarmın eski etiketleri; alttaki ise yeni ve sade hali. Alertmanager alarmları etiket kümesiyle tanımlar, bu yüzden etiketlerin değişmesi yeni bir alarm kimliği oluşturdu. Çözüldü bildiriminin gecikmesi `groupInterval: 5m` ayarından gelir; bu ayar, kısa aralıklarla gidip gelen bir arızada nöbetçinin onlarca mesaj almasını önler.

## Arıza tatbikatı: hatalı deploy

Uygulamanın gizli anahtarını boş veren bir Deployment değişikliği git'e push edildi ve Argo CD tarafından yayınlandı. Yeni pod tasarlandığı gibi açılmayı reddetti (`ImproperlyConfigured`) ve `CrashLoopBackOff` döngüsüne girdi. Readiness kontrolünü geçemediği ve `maxUnavailable: 0` olduğu için eski iki pod silinmedi; rollout yarıda kaldı, Argo CD uygulamayı `Synced` ama `Degraded` gösterdi. Olay boyunca saniyede bir atılan 1855 kullanıcı isteğinin tamamı `200` döndü. Kök neden `kubectl logs --previous` ile bulundu, `git revert` ile geri alındı; Kubernetes eski ReplicaSet'i sakladığı için geri dönüşte yeni pod açılmadı.

Tatbikat bir eksiği de gösterdi: kullanıcı etkilenmediği halde hatalı sürüm 11 dakika boyunca kimseye bildirilmedi, rollout'un takıldığını söyleyen alarm ~26 dakika sonra geldi. Deploy sonrası anında bildirim ve duman testi yapılacaklar listesinde.

Zaman çizelgesi, teşhis adımları ve önlemler: [`docs/incidents/002-bad-deploy.tr.md`](docs/incidents/002-bad-deploy.tr.md)

## Tasarım kararları

- **Liveness veritabanından bağımsız.** Veritabanı kesintisinde pod'lar yeniden başlatma döngüsüne girmez; readiness pod'u yalnızca trafikten çıkarır. Tatbikatta pod'lar hiç yeniden başlamadı (RESTARTS 0).
- **Migration ayrı bir iş olarak çalışır** (Compose'ta servis, Kubernetes'te Job). Replikalar aynı anda şema değiştirmeye çalışmaz.
- **Image etiketi `latest` değil, commit sha.** Çalışan sürüm izlenebilir ve geri alınabilir.
- **Metrik etiketlerinde URL değil URL kalıbı** (`accounts/<int:pk>`). Her hesap için ayrı zaman serisi oluşmasının (yüksek kardinalite) önüne geçer.
- **Migration'ın sırası sync dalgalarıyla belirlenir.** Veritabanı (dalga 0) → migration Job'ı (dalga 1) → uygulama (dalga 2); her dalga bir öncekinin sağlıklı olmasını bekler. Böylece yeni şema yeni koddan önce hazır olur. `PreSync` hook'u bilerek kullanılmadı: boş bir cluster'da veritabanı oluşmadan çalışır ve kurulum takılırdı.
- **Elle yapılan değişiklikler geri alınır (self-heal).** Acil bir ölçeklendirme de git üzerinden yapılır; gerçek çözüm, replika sayısını HPA'ya bırakıp Argo CD'ye bu alanı yok saydırmaktır (projede HPA yok).
- **Image bir kez derlenir (build once, deploy many).** Sunucu ve Kubernetes aynı CI image'ını çalıştırır. Sunucuda sürüm değiştirmek ve geri almak aynı işlemdir: `.env` içindeki `APP_IMAGE_TAG` değiştirilir, `docker compose pull app migrate && docker compose up -d` çalıştırılır. Etiket tanımlı değilse Compose başlamaz.
- **Docker'ın yayınladığı portlar ufw'yi atlar** (iptables DNAT). Bu nedenle sunucuda yalnızca 443 yayınlanır, veritabanı portu açılmaz.
- **Docker'ın iç ağları çakışmayan bir aralıkta.** Varsayılan `172.17–172.18.0.0/16` aralıkları kurumsal ağlar ve VPN'lerle sıkça çakışır; sunucuda `bip` ve `default-address-pools` `10.199.0.0/24` ve `10.200.0.0/16` olarak ayarlıdır.
- **Sunucular UTC'de çalışır.** Farklı sunucuların logları aynı saatle karşılaştırılabilir; yerel saat yalnızca gösterimde (Grafana) kullanılır.
- **Güvenlik duvarında yalnızca gerekli servisler.** Rocky Linux'un varsayılan olarak izin verdiği `cockpit` ve `dhcpv6-client` kapatılır; kullanılmayan servis kurulmaz, kurulu olsa bile güvenlik duvarına güvenilmez (savunma derinliği).
- **Kubernetes'te iç CA, kısa ömürlü sertifika.** Kök sertifika 5 yıl, uygulama sertifikası 90 gün geçerli. Bir uygulama anahtarı sızarsa etkisi kısa sürer; sık yenileme ise ancak otomasyonla sürdürülebilir. `.local` alan adı internette doğrulanamadığı için Let's Encrypt kullanılamaz. Kurumsal bir ortamda kök anahtar cluster'da tutulmaz, Vault veya HSM'de saklanır ve cluster'a yalnızca bir ara CA verilir.
- **Yedeği yazan kimlik okuyamaz (görevler ayrılığı).** Sunucu yalnızca yükler; geri yükleme nadir ve kritik bir iş olduğu için insan kararıyla, ayrı ve daha yetkili bir kimlikle yapılır.
- **Sırlar ortam değişkeninde değil.** Sunucudaki bildirim servisi Telegram token'ını systemd credential olarak alır; ortam değişkenleri alt süreçlere aktarılır ve `/proc` üzerinden okunabilir. Yedek işinin süre sınırı da bilerek konuldu: `oneshot` servislerde varsayılan sınır yoktur ve asılı kalan bir yedek, alarm üretmeden sonsuza kadar "çalışıyor" görünür.
- **Yönetim için kalıcı erişim anahtarı yok.** Yönetici işlemleri `aws login` ile alınan, kendiliğinden yenilenen geçici kimlikle yapılır. Tek kalıcı anahtar sunucudaki yükleme kullanıcısınındır; oluşturulurken ekrana basılmadan SSH üzerinden doğrudan sunucuya aktarıldı ve yalnızca `deploy` kullanıcısının okuyabileceği bir dosyada durur.
- **Metrikler ayrı portta (9100).** Uygulama portunda (8000) `/metrics` 404 döner; nginx ve Ingress yalnızca 8000'e yönlendirdiği için metrikler dışarıdan görünmez, Prometheus pod'a doğrudan bağlanır. Bir test bu davranışı korur.

## API

| Yöntem | Yol | Açıklama |
|---|---|---|
| `POST` | `/accounts` | Hesap açar: `{"owner": "Ayse", "balance": "500.00"}` |
| `GET` | `/accounts/<id>` | Hesap ve bakiye |
| `POST` | `/transfers` | Transfer: `{"from_account": 1, "to_account": 2, "amount": "120.00"}`. Yetersiz bakiyede 400. |
| `GET` | `/health` | Veritabanı kontrolü. Ulaşılamazsa 503. |
| `GET` | `/metrics` | Prometheus metrikleri. Yalnızca 9100 portunda; uygulama portunda 404. |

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
<summary>Sunucuda sürüm güncelleme / geri alma</summary>

```bash
# deploy kullanıcısı, /opt/minicuzdan (git checkout)
git pull
sed -i 's/^APP_IMAGE_TAG=.*/APP_IMAGE_TAG=sha-xxxxxxx/' .env
docker compose pull app migrate && docker compose up -d
curl -k https://minicuzdan.local/health
```
</details>

<details>
<summary>Off-site yedek (AWS S3)</summary>

```bash
# Yönetici makinesi, geçici kimlik: aws login
BUCKET=minicuzdan-backup-xxxxxx
aws s3api create-bucket --bucket "$BUCKET" --region eu-north-1 --create-bucket-configuration LocationConstraint=eu-north-1
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" --lifecycle-configuration file://aws/s3-lifecycle.json
aws s3api put-bucket-policy --bucket "$BUCKET" --policy "$(sed "s/__BUCKET__/$BUCKET/g" aws/s3-bucket-policy.json)"
aws iam create-user --user-name minicuzdan-backup-uploader
aws iam put-user-policy --user-name minicuzdan-backup-uploader --policy-name s3-sadece-yukle \
  --policy-document "$(sed "s/__BUCKET__/$BUCKET/g" aws/iam-backup-uploader-policy.json)"
# Anahtar ekrana basılmadan sunucuya; orada /home/deploy/.aws/credentials (600) olarak yerleştirilir
aws iam create-access-key --user-name minicuzdan-backup-uploader \
  --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text | ssh <sunucu> '...'
# Sunucuda: .env içine S3_BUCKET=$BUCKET, ardından
sudo systemctl start minicuzdan-backup.service && journalctl -u minicuzdan-backup.service -n 5
```
</details>

<details>
<summary>Yedek başarısızlığı bildirimi (Telegram)</summary>

```bash
# Sunucuda, root olarak. Token root'a ait ve 600; chat_id ayrı dosyada (repoda değil)
install -d -m 755 /etc/minicuzdan
install -m 600 -o root -g root <token-dosyası> /etc/minicuzdan/telegram-token
echo 'TELEGRAM_CHAT_ID=<grup-id>' > /etc/minicuzdan/notify.env
install -m 644 deploy/minicuzdan-notify@.service deploy/minicuzdan-backup.service /etc/systemd/system/
systemctl daemon-reload

# Tatbikat: geçici (/run, yeniden başlatmada silinir) drop-in ile S3 adını boz, bildirimi bekle, geri al
mkdir -p /run/systemd/system/minicuzdan-backup.service.d
printf '[Service]
Environment=S3_BUCKET=olmayan-bucket
' > /run/systemd/system/minicuzdan-backup.service.d/tatbikat.conf
systemctl daemon-reload && systemctl start minicuzdan-backup.service
journalctl -u 'minicuzdan-notify@*' -n 5
rm -r /run/systemd/system/minicuzdan-backup.service.d && systemctl daemon-reload
```
</details>

<details>
<summary>Sunucu yapılandırması (Ansible)</summary>

```bash
cd ansible
# Ansible'a ayrılmış anahtar; passphrase oturum başında bir kez sorulur
eval "$(ssh-agent -s)" && ssh-add ~/.ssh/ansible_ed25519
ansible servers -m ping
ansible-playbook site.yml --check --diff -K    # kuru çalıştırma: ne değişeceğini gösterir
ansible-playbook site.yml --diff -K
```
</details>

<details>
<summary>Kubernetes (minikube)</summary>

```bash
# 5,5 GB: kube-prometheus-stack + cert-manager + Argo CD birlikte 4 GB'a sığmıyor
minikube start --driver=docker --cpus=2 --memory=5632
minikube addons enable ingress
kubectl apply -f k8s/00-namespace.yaml
# Gizli bilgiler git'te değil; Argo CD bu Secret'a dokunmaz:
kubectl -n minicuzdan create secret generic minicuzdan-secrets \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 24)" \
  --from-literal=DJANGO_SECRET_KEY="$(openssl rand -base64 48)"
```
</details>

<details>
<summary>cert-manager ve iç CA</summary>

```bash
helm repo add jetstack https://charts.jetstack.io
helm upgrade --install cert-manager jetstack/cert-manager --version v1.21.3 \
  -n cert-manager --create-namespace -f k8s/cert-manager/values.yaml --wait
```
</details>

<details>
<summary>Argo CD ve uygulama</summary>

```bash
helm repo add argo https://argoproj.github.io/argo-helm
helm upgrade --install argocd argo/argo-cd --version 10.20.4 \
  -n argocd --create-namespace -f k8s/argocd/values.yaml --wait
# Bundan sonra manifestleri Argo CD uygular: iç CA zinciri ve k8s/*.yaml (db → migrate → app, Ingress)
kubectl apply -f k8s/argocd/app-cert-manager-issuers.yaml -f k8s/argocd/app-minicuzdan.yaml
kubectl -n argocd wait --for=jsonpath='{.status.health.status}'=Healthy application/minicuzdan --timeout=300s
kubectl -n minicuzdan wait --for=condition=Ready certificate/minicuzdan-tls --timeout=60s
sleep 10   # ingress-nginx'in yeni Secret'ı yüklemesi birkaç saniye sürer
# İstemcinin güveneceği kök sertifika (yalnızca açık kısmı):
kubectl -n cert-manager get secret minicuzdan-ca -o jsonpath='{.data.ca\.crt}' | base64 -d > ~/minicuzdan-ca.crt
curl -sS --resolve minicuzdan.k8s.local:443:$(minikube ip) --cacert ~/minicuzdan-ca.crt \
  https://minicuzdan.k8s.local/health
```

Yeni sürüm: `k8s/30-migrate-job.yaml` ve `k8s/40-app.yaml` içindeki image etiketi değiştirilip push edilir. Geri alma: `git revert`. Argo CD git'i yaklaşık 3 dakikada bir kontrol eder; hemen kontrol ettirmek için:
`kubectl -n argocd annotate application minicuzdan argocd.argoproj.io/refresh=normal --overwrite`
</details>

<details>
<summary>İzleme (Prometheus + Grafana)</summary>

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm upgrade --install kps prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace -f k8s/monitoring/values.yaml --wait
# Telegram bot token'ı (BotFather'dan alınır) repoda tutulmaz:
kubectl -n minicuzdan create secret generic telegram-bot --from-literal=token="$TELEGRAM_BOT_TOKEN"
# ServiceMonitor, alarm kuralları, Telegram yönlendirmesi ve panel Argo CD ile (values.yaml hariç):
kubectl apply -f k8s/argocd/app-monitoring.yaml
kubectl -n monitoring port-forward svc/kps-grafana 3000:80    # http://localhost:3000
```
</details>

## Karşılaşılan sorunlar ve çözümleri

| Sorun | Teşhis | Çözüm |
|---|---|---|
| ufw'de kapalı olan 443 portuna dışarıdan erişilebiliyordu. | `iptables -t nat -L DOCKER` çıktısında Docker'ın DNAT kuralları ufw'den önce işletiliyordu. | Yalnızca gerekli port yayınlandı, veritabanı portu hiç yayınlanmadı. |
| Hyper-V VM'inin IP adresi her yeniden başlatmada değişiyordu. | Default Switch'in DHCP ile adres dağıttığı tespit edildi. | Internal switch + NAT kuruldu, VM'e netplan ile sabit IP verildi. |
| `reboot` sonrası VM donmuş görünüyordu, SSH şifreden sonra kopuyordu. | Heartbeat ve `uptime` ile VM'in donmadığı, kapanma sürecinin yarıda kaldığı görüldü. | Kontrollü yeniden başlatma, checkpoint alındı; sonraki reboot'lar sorunsuz. |
| Container'da gunicorn root olmayan kullanıcıyla başlamıyordu. | gunicorn'un ev dizininde kontrol soketi oluşturmak istediği görüldü. | Kullanıcı ev diziniyle oluşturuldu; kod dizini yine salt okunur kaldı. |
| İlk CI çalışması başarısız oldu. | `check --deploy` kullanılmayan bir e-posta ayarı için `mail.E001` hatası verdi. | Gereksiz ayar kaldırıldı, pipeline yeşile döndü. |
| Kubernetes'e `apply` sırasında `etcdserver: request timed out` hatası alındı. | Cluster yeni açılmıştı; Service'in yine de güncellendiği `kubectl get svc` ile görüldü. Zaman aşımı, işlemin olmadığı anlamına gelmiyordu. | `apply` idempotent olduğu için tekrar çalıştırıldı, `unchanged` sonucuyla doğrulandı. |
| DB geri açıldıktan hemen sonra istekler hâlâ 503 dönüyordu. | Pod hazır olsa da Ingress endpoint listesinin güncellenmesinin birkaç saniye sürdüğü görüldü. | Toparlanma, readiness geçişi ve trafik dönüşü ayrı ayrı doğrulanarak raporlandı. |
| Alertmanager kurulurken 5xx alarmının bildirime dönüşmeyeceği fark edildi. | Kuraldaki düz `sum()` bütün etiketleri siliyordu. `namespace` etiketi olmayan bir alarm, Alertmanager'ın namespace eşleşmesine uymaz ve kimseye gönderilmez. | `sum by (namespace)` ile etiket korundu; ilk tatbikatta 5xx alarmı Telegram'a ulaştı. |
| cert-manager sertifikayı hazır bildirdikten hemen sonra curl `self-signed certificate` hatası verdi. | `openssl s_client` ile sunulan sertifikaya bakıldı; birkaç saniye sonra issuer `minicuzdan Root CA` idi. ingress-nginx yeni Secret'ı yükleyene kadar kendi varsayılan sertifikasını sunmuştu. | Kod değişikliği gerekmedi; doğrulama adımlarına kısa bir bekleme eklendi. Secret silinip yeniden üretildiğinde seri numarasının değiştiği ve servisin kesintisiz yanıt verdiği görüldü. |
| Argo CD'ye geçerken migration Job'ının uygulamadan eski bir image'la (`sha-ffb263e`) kaldığı görüldü. | Job elle yönetiliyordu ve değiştirilemez olduğu için image güncellemelerinde atlanmıştı; yeni bir migration Kubernetes'te hiç çalışmayacaktı. | Job aynı image'a alındı ve her sync'te yeniden çalışan bir Argo CD hook'u yapıldı. |
| Argo CD kurulmadan önce minikube'de `free` 7,8 GB, Kubernetes ise bellek isteklerini %16 gösteriyordu. | `docker stats` ile gerçek sınırın 4 GiB ve kullanımın %89 olduğu görüldü: container içindeki `free` cgroup sınırını değil host'u gösterir. Pod bazında ölçümde Grafana'nın limitsiz 655 MiB kullandığı bulundu. | minikube container'ının sınırı `docker update` ile 5,5 GiB'a çıkarıldı; Argo CD her bileşeni için requests/limits ile kuruldu. |
| 5xx alarmı, kesinti bittikten sonra tetiklendi. | Hataların kubelet'in `/health` kontrollerinden geldiği, 5 dakikalık `rate` penceresinin kesinti sonrasında da hataları içerdiği görüldü. | 5xx oranı `/health` hariç hesaplanıyor; tatbikat tekrarlanarak doğrulandı. |
| Ansible'ı çalıştıran makineden (WSL) Ubuntu sunucusuna SSH zaman aşımına uğruyordu; aynı ağdaki Rocky sunucusuna ise erişilebiliyordu. | Önce Windows'un iki sanal ağ arasında paket yönlendirmediği (`Forwarding: Disabled`) bulundu ve yalnızca bu iki arayüzde açıldı. Ubuntu'ya erişim yine olmayınca sunucuda `ip route get 172.18.144.1` ile cevapların `eth0` yerine Docker köprüsüne gittiği görüldü: Compose ağı (`172.18.0.0/16`) WSL ağını (`172.18.144.0/20`) kapsıyordu. | Docker'ın adres havuzu `daemon.json` ile `10.200.0.0/16` aralığına alındı, ağlar planlı kısa bir kesintiyle yeniden oluşturuldu. Ayar Ansible şablonuna eklendi; ilk çalıştırmada sunucudaki dosyayla birebir aynı çıktı (`ok`). |
| Yedek scriptine S3 adımı eklendikten sonra `git diff`'te içerikten başka bir değişiklik daha vardı: `old mode 100755 → new mode 100644`. | Dosya Windows tarafından (WSL dosya sistemi üzerinden) düzenlenmiş, çalıştırma izni düşmüştü. Bu haliyle sunucuya gitseydi systemd scripti çalıştıramayacak (`203/EXEC`) ve gece yedeği alınmayacaktı. | `chmod +x` ile izin geri verildi, `git diff --summary` boş çıktı. Commit öncesi diff okumanın neden gerekli olduğunun somut örneği. |

## Bilinen eksikler

- Yeni image etiketini git'e yazmak elle bir commit (CI bunu otomatik yapmıyor). Sunucuda (VM) deploy manuel.
- Helm ile kurulan araçların kendisi (kube-prometheus-stack, cert-manager, Argo CD) Argo CD'ye bağlı değil; sürüm yükseltmeleri `helm upgrade` ile yapılıyor. Bu araçlar için repodaki manifestler (izleme, iç CA) Argo CD ile yönetiliyor.
- minikube'ün bellek sınırı (5,5 GiB) %87 dolu; yeni bir bileşen eklemeden önce kapasite artırılmalı.
- Boş bir cluster'a Argo CD ile sıfırdan kurulum uçtan uca denenmedi.
- Sunucudaki (VM) sertifika elle üretilmiş self-signed bir sertifika; yenilemesi manuel ve bitiş tarihi izlenmiyor.
- Tek PostgreSQL instance ve günlük `pg_dump`: kurtarma noktası hedefi (RPO) 24 saat. Production için WAL arşivleme ile zamana göre geri dönüş (PITR) ve replika gerekir. Yeni bir sunucuda baştan geri yükleme süresi (RTO) uçtan uca ölçülmedi.
- Sunucu (VM) metrik olarak izlenmiyor (CPU, bellek, disk doluluğu).
- Yedek alarmı olay tabanlıdır: yalnızca başarısız bir çalıştırmada gelir. Sunucu kapalıysa ya da zamanlayıcı hiç tetiklenmezse alarm da gelmez ve düzelme bildirimi yoktur. Son başarılı yedeğin yaşını sunucu dışından kontrol eden bir dead man's switch (ör. her başarılı yedekte bir izleme servisine sinyal, ya da S3'teki son nesnenin yaşını kontrol eden bir alarm) henüz yok.
- S3 yükleme kullanıcısının erişim anahtarı kalıcı ve rotasyonu elle; Telegram bot token'ı da iki yerde (Kubernetes Secret ve sunucu) duruyor, değiştiğinde ikisi de elle güncellenmeli. Sunucu AWS dışında olduğu için rol kullanılamadı; IAM Roles Anywhere ile sertifikaya dayalı geçici kimlik değerlendirilmedi. Yedekler Object Lock ile değiştirilemez (WORM) hale getirilmedi.
- Ansible sunucuların taban ayarlarını ve Docker daemon ayarını yönetiyor. Docker ve AWS CLI kurulumu, `deploy` kullanıcısı, uygulama servisi, yedek timer'ı ve bildirim servisi elle kurulmuştu ve henüz playbook'ta değil; boş bir sunucunun baştan sona Ansible ile kurulması denenmedi.
- Otomatik güvenlik güncellemeleri kernel güncellemesinden sonra sunucuyu yeniden başlatmaz. Yeniden başlatma gerekip gerekmediğinin izlenmesi (`/var/run/reboot-required`, `dnf needs-restarting -r`) ve planlı yeniden başlatma henüz yok.
- Windows'ta WSL ile sunucu ağı arasındaki yönlendirme ayarı kalıcı hale getirilmedi; Windows yeniden başladıktan sonra tekrar açılması gerekebilir.
- Hatalı bir sürüm kullanıcıyı etkilemese de deploy yapan kişiye anında bildirilmiyor (Argo CD Notifications kapalı); deploy sonrası duman testi ve otomatik geri alma yok.

**Yol haritası:** Disk doluluğu tatbikatı, sunucu izleme ve yedek tazeliği kontrolü (dead man's switch), sunucunun baştan sona Ansible ile kurulması ve geri yükleme süresinin (RTO) ölçülmesi.
