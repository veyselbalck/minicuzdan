# Olay 001: Veritabanına ulaşılamıyor (planlı tatbikat)

[English](001-db-down.md) | **Türkçe**

| | |
|---|---|
| Tarih | 2026-11-30 (UTC) |
| Ortam | minikube, namespace `minicuzdan` |
| Tür | Planlı arıza tatbikatı (DB bilerek durduruldu) |
| Etki | ~9,5 dk boyunca tüm istekler `503` (23:27:32 → ~23:37) |
| Veri kaybı | Yok (doğrulandı) |
| Önem | Kritik (servis tamamen kullanılamaz) |

## Özet
Postgres StatefulSet'i 0 replikaya indirildi. Uygulama pod'ları readiness kontrolünü geçemedi ve trafikten çıkarıldı; kullanıcılar Ingress'ten `503` aldı. `MinicuzdanHazirPodYok` alarmı ~1 dakika içinde ateşlendi. DB geri açılınca pod'lar yeniden başlatılmadan trafiğe döndü, veri kalıcı diskte (PVC) korunmuştu.

## Zaman çizelgesi (UTC)
| Saat | Olay |
|---|---|
| 23:27:32 | `kubectl -n minicuzdan scale statefulset db --replicas=0` |
| 23:28:02 | Ingress üzerinden `/health` → `503`. App pod'ları `0/1 Running`, **RESTARTS 0** |
| ~23:28:30 | `MinicuzdanHazirPodYok` **PENDING** (kural `for: 1m`) |
| ~23:29:30 | `MinicuzdanHazirPodYok` **FIRING**; `MinicuzdanYuksek5xx` PENDING |
| 23:36:49 | Çözüm: `scale statefulset db --replicas=1` |
| 23:36:52 | `db-0` ve iki app pod'u Ready. Aynı saniyede atılan istek **hâlâ 503** (aşağıda) |
| 23:47:15 | `/health` → `{"status":"ok","db":"ok"}`, alarmlar INACTIVE, veri doğrulandı |

## Belirti
- Kullanıcı: tüm isteklerde nginx'in `503 Service Temporarily Unavailable` sayfası.
- Grafana: "Hazır pod" **0**, `health 503` serisi belirdi.

![DB kapalıyken Grafana](../img/grafana-db-down.png)

![Prometheus alarmı](../img/prometheus-alert-firing.png)

## Tespit (katman katman)
1. **Etkiyi doğrula:** dışarıdan `curl` → `503`. Sorun gerçek ve kullanıcıya yansıyor.
2. **Pod durumu:** `kubectl get pods` → app pod'ları `Running` ama `0/1` (Ready değil), RESTARTS 0. Süreç ayakta, kendini "hazır değil" ilan ediyor → sorun uygulamanın bağımlılığında.
3. **Log:** `kubectl logs deploy/app` →
   `health: veritabanina ulasilamiyor: failed to resolve host 'db': [Errno -2] Name or service not known`
   "Bağlantı reddedildi" değil **DNS çözülemedi**: `db` headless Service'inin arkasında pod yok.
4. **Bağımlılığa bak:** `kubectl get pods` listesinde `db-0` yok; StatefulSet 0 replikada.

## Kök neden
`db` StatefulSet'inin 0 replikaya indirilmesi (tatbikat için bilerek). Gerçek hayattaki karşılıkları: DB pod'unun çökmesi, node arızası, yanlış bir `scale`/deploy.

## Çözüm ve doğrulama
- `kubectl -n minicuzdan scale statefulset db --replicas=1`, sonra `kubectl wait --for=condition=ready`.
- Veri: `wallet_transfer` tablosunda 265 kayıt; bakiyeler Ayse 116.00 + Ali 384.00 = **500.00**, başlangıçtaki toplamla aynı (para yoktan var olmadı ya da kaybolmadı).
- Alarmlar kendiliğinden INACTIVE'e döndü, Grafana'da hazır pod tekrar 2.

## Ne iyi çalıştı
- **Liveness probe DB'ye bağlı değil** (sadece TCP 8000). Bu sayede DB yokken app pod'ları yeniden başlatma döngüsüne (CrashLoop) girmedi; DB gelince saniyeler içinde kendiliğinden hazır oldu.
- Readiness probe sayesinde bozuk pod'lara trafik gitmedi.
- `/health` artık hatayı yutmuyor, sebebi logluyor; kök neden tek satırda göründü.
- Alarm `for: 1m` ile bir dakikada ateşlendi.
- PVC sayesinde pod silinmesi veri kaybı yaratmadı.

## Öğrenilenler / beklenmeyenler
1. **Pod Ready oldu ama ilk istek yine 503.** Kubernetes'in "hazır" demesiyle ingress-nginx'in yeni adresleri öğrenmesi arasında birkaç saniyelik gecikme var (dağıtık sistemlerde *eventual consistency*). Doğrulama tek bir isteğe değil, birkaç saniye arayla tekrarlanan kontrole dayanmalı.
2. **Uygulama metrikleri kullanıcının gördüğü hatayı tam göstermiyor.** Arıza sırasında kullanıcı istekleri app'e hiç ulaşmadı; 503'ü Ingress kendisi döndü. Paneldeki %17,3'lük 5xx sadece readiness probe'larından geliyordu. Kullanıcıya dönük hata oranı için Ingress seviyesinde de metrik gerekir.
3. `EndpointSlice` hazır olmayan pod adreslerini de listeler (yanında `ready: false`). Bir komutun çıktısını kanıt saymadan önce tam olarak neyi gösterdiğini bilmek gerekir.
4. `increase()` ile hesaplanan "son 1 saatte transfer" değeri gerçek sayıya yakın ama tam değil; kesin sayı için veritabanı. Metrikler trend ve alarm içindir, muhasebe için değil.

## Önlemler (yapılacaklar)
- [x] Alertmanager'ı açıp bir bildirim kanalına bağlamak. Tatbikat anında alarm sadece Prometheus arayüzünde görünüyordu; gece kimseye haber gitmezdi. **Yapıldı (2026-12-04):** Alertmanager → Telegram ekip grubu, tatbikat tekrarlanarak doğrulandı (README, "Bildirim" bölümü).
- [ ] DB için doğrudan alarm: `kube_statefulset_status_replicas_ready{statefulset="db"} < 1`.
- [ ] Alarm açıklamasına runbook linki (bu belge).
- [ ] ingress-nginx metriklerini toplayıp kullanıcıya dönük 5xx oranını panele eklemek.
- [ ] Üretimde tek Postgres pod'u yerine yedekli yapı (replika veya yönetilen veritabanı) ve prod namespace'inde `scale` yetkisini RBAC ile sınırlamak.
