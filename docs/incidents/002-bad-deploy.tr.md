# Olay 002: Hatalı deploy, yeni sürüm açılmıyor (planlı tatbikat)

[English](002-bad-deploy.md) | **Türkçe**

| | |
|---|---|
| Tarih | 2026-12-05 (UTC) |
| Ortam | minikube, namespace `minicuzdan`, Argo CD ile GitOps |
| Tür | Planlı tatbikat: yanlış yapılandırılmış sürüm git'e push edildi |
| Etki | Kullanıcıya etki yok: hatalı sürüm boyunca 1855 isteğin tamamı `200` |
| Tespit | İlk bildirim 11 dk, rollout'un takıldığını söyleyen bildirim ~26 dk sonra |
| Geri alma | `git revert`; push'tan cluster'a uygulanmasına ~3 dk, yeni pod açılmadı |
| Önem | Uyarı (servis çalışıyor, yayınlama hattı tıkalı) |

## Özet
Uygulama Deployment'ına `DJANGO_SECRET_KEY` değişkenini boş veren bir değişiklik push edildi. Kubernetes'te `env:` altındaki değer `envFrom:` ile Secret'tan gelen değeri ezer; yeni pod anahtarı boş gördü ve uygulama tasarlandığı gibi açılmayı reddetti (`ImproperlyConfigured`). Pod `CrashLoopBackOff` döngüsüne girdi. Readiness kontrolü geçilmediği ve `maxUnavailable: 0` olduğu için eski iki pod silinmedi, trafiği taşımaya devam etti. Rollout yarıda takılı kaldı, Argo CD uygulamayı `Synced` ama `Degraded` gösterdi. `git revert` ile önceki duruma dönüldü.

## Zaman çizelgesi (UTC)
| Saat | Olay |
|---|---|
| 21:29:05 | Kullanıcı gözünden izleme başladı: saniyede bir `GET /accounts/1` (Ingress, HTTPS), sonuç dosyaya |
| 21:30:04 | Push: `e4aec48` (Deployment'a boş `DJANGO_SECRET_KEY`), Argo CD'ye refresh |
| ~21:30:10 | Argo CD sync: `migrate` Job'ı 3 sn'de tamamlandı; yeni ReplicaSet `755d57fb84`'ten 1 pod açıldı (`maxSurge: 1`) |
| ~21:30:13 | Yeni pod `Error` (exit code 1); kısa süre sonra `CrashLoopBackOff`, yeniden deneme aralığı giderek uzuyor |
| 21:30:36 | Prometheus: `TargetDown`, `KubePodNotReady` PENDING |
| 21:32 | Teşhis: `logs --previous` → `ImproperlyConfigured: DJANGO_SECRET_KEY ayarlanmamış` |
| ~21:40 | Deployment `Progressing=False ProgressDeadlineExceeded` (10 dk), Argo CD `Degraded`; `KubeDeploymentRolloutStuck` PENDING |
| 21:41 | Telegram: **TargetDown** (Prometheus 3 hedefin 1'inden metrik alamıyor) |
| 21:46 | Telegram: **KubePodNotReady** (15 dk) |
| 21:47 | Telegram: **KubePodCrashLooping** |
| ~21:56 | Telegram: **KubeDeploymentRolloutStuck** |
| 21:57:23 | Çözüm: `git revert` → `d2b8fe4`, push, refresh |
| 22:00:44 | Argo CD `d2b8fe4`'ü uyguladı; `rollout status` başarılı, `Synced` `Healthy`; hatalı ReplicaSet 0'a indi |
| 22:01 | Telegram: TargetDown, RolloutStuck, PodNotReady için **RESOLVED** |

## Belirti
- Kullanıcı: yok. İzleme kaydında push ile geri alma arasında 1855 istek, `200` dışında cevap yok.
- Cluster: `kubectl get pods` → yeni pod `0/1 CrashLoopBackOff`, eski iki pod `1/1 Running`.
- Deployment: `READY 2/2, UP-TO-DATE 1, AVAILABLE 2`. Argo CD: `Synced` / `Progressing`, 10 dk sonra `Degraded`.

## Tespit (katman katman)
1. **Etkiyi ölç:** izleme kaydında 200 olmayan satır sayısı `0`. Kullanıcı etkilenmiyor; acil durum değil, yayınlama sorunu.
2. **ReplicaSet'ler:** `kubectl get rs` → eski `6d5998dd4c` 2/2 hazır, yeni `755d57fb84` 1 pod, 0 hazır. Rollout ilerlemiyor.
3. **Pod olayları:** `kubectl describe pod` → `Exit Code: 1` (bellek değil, uygulamanın kendi hatası; OOM olsaydı 137), readiness `connection refused`, `Back-off restarting failed container`.
4. **Log:** `kubectl logs --previous` (çöken bir önceki denemenin logu). Son satırlar yalnızca sonucu gösteriyordu: `gunicorn.errors.HaltServer: 'Worker failed to boot.'`. Kök neden traceback'in yukarısındaydı: `grep -m3 -E 'Improperly|Error'` → `ImproperlyConfigured: DJANGO_SECRET_KEY ayarlanmamış (DEBUG kapalıyken zorunlu)`.
5. **Değişiklik:** son commit `e4aec48`, Deployment'a boş değerli `DJANGO_SECRET_KEY` ekliyor.

## Kök neden
Deployment manifestinde `env:` altında `DJANGO_SECRET_KEY: ""` tanımlandı (tatbikat için bilerek). `env:`, `envFrom:` ile Secret'tan gelen aynı adlı değeri ezer. Gerçek hayattaki karşılıkları: değişken adında yazım hatası, yanlış Secret anahtarı, ortamlar arası kopyalanan eksik yapılandırma.

`migrate` Job'ı bu hatayı yakalamadı: Job aynı image'ı ama Deployment'tan bağımsız bir ortam tanımını kullanıyor; hatalı satır yalnızca Deployment'taydı. Sync hook'u, yalnızca Job'ın kendisi başarısız olursa yeni sürümü durdurur.

## Çözüm ve doğrulama
- `git revert --no-edit HEAD` → `d2b8fe4`, push. Hatalı commit silinmedi; geri alınması da geçmişte ayrı bir kayıt olarak duruyor.
- Argo CD yeni commit'i uyguladı; pod şablonu eski ReplicaSet'inkiyle birebir aynı olduğu için Kubernetes **yeni pod açmadı**: hatalı ReplicaSet 0'a indirildi, eski ReplicaSet zaten 2/2 hazırdı.
- `rollout status` başarılı, Argo CD `Synced` / `Healthy`, izleme kaydında yine 200 dışında cevap yok, alarmlar RESOLVED.

## Ne iyi çalıştı
- **Fail-fast:** Uygulama eksik gizli anahtarla açılmayı reddetti. Hata yayınlama anında, yüksek sesle ortaya çıktı; yanlış ayarla sessizce çalışıp müşteri işleminin ortasında patlamadı.
- **Readiness + `maxUnavailable: 0`:** Hazır olmayan pod'a trafik gitmedi, eski pod'lar silinmedi. **`maxSurge: 1`** hatalı sürümden en fazla bir pod açılmasını sağladı.
- **`git revert` ile geri alma:** Kubernetes eski ReplicaSet'leri sakladığı için geri dönüş yeni pod gerektirmedi.
- **Alarm yönlendirmesi:** kube-prometheus-stack'in hazır kuralları (`TargetDown`, `KubePodNotReady`, `KubePodCrashLooping`, `KubeDeploymentRolloutStuck`) `namespace=minicuzdan` etiketiyle Telegram'a ulaştı. Aynı anda ateşlenen minikube kontrol düzlemi alarmları (`etcdMembersDown`, `KubeSchedulerInstanceUnreachable` vb.) yönlendirme kuralına uymadığı için gruba düşmedi.
- **Ölçülmüş iddia:** "Kesinti olmadı" sonucu, olaydan önce başlatılan ve kendisi doğrulanan bir izleme kaydına dayanıyor.

## Öğrenilenler / beklenmeyenler
1. **`Synced`, "çalışıyor" demek değil.** Argo CD git'teki hatalı tanımı sadakatle uyguladı; sağlık durumu ayrı bir eksen. GitOps yanlış bir commit'i de yayınlar, kalite kapısı başka bir yerde olmalı.
2. **Hatalı sürüm 11 dakika bildirimsiz kaldı.** Kullanıcı etkilenmediği için kimseyi uyandırmak gerekmiyordu (`warning` doğru seviye), ama deploy'u yapan kişi bunu hemen öğrenmeliydi. Rollout'un takıldığını doğrudan söyleyen alarm ~26 dk sonra geldi (10 dk `progressDeadlineSeconds` + 15 dk `for`).
3. **Log'un sonu sonucu, başı sebebi gösterir.** `--tail` ile gelen satırlar gunicorn'un "worker açılamadı" mesajıydı; asıl hata traceback'in yukarısındaydı.
4. **Asenkron adımlarda "komut döndü" ≠ "iş bitti".** Refresh annotation'ı hemen döner; hemen ardından çalışan `rollout status` Deployment'ın eski halini gördü ve "deadline aşıldı" diyerek çıktı. Doğru yöntem, Argo CD'nin uyguladığı commit'in (`status.sync.revision`) değişmesini beklemek.
5. **İzleme aracını önce doğrula.** İzleme döngüsü ilk denemede yanlış terminalde (sunucu VM'inde) başlatıldı; `minikube` bulunamadığı için her satır `000` yazdı. Sağlıklı sistemde yeşil görmeden bir izlemeye güvenilmez.
6. **Hazır kuralların etiketleri gürültülü.** `KubePodCrashLooping` bildirimi metriği toplayan aracın (`kube-state-metrics`) pod ve IP etiketlerini taşıyor; 001'de kendi kurallarımızda düzelttiğimiz sorunun aynısı.

## Önlemler (yapılacaklar)
- [ ] Argo CD Notifications: sync sonrası `Degraded` olduğunda Telegram'a anında bildirim (deploy yapan kişi dakikalar içinde haberdar olsun).
- [ ] `progressDeadlineSeconds` değerini uygulamanın gerçek açılış süresine göre düşürmek (ör. 120 sn); takılan rollout daha erken görünür.
- [ ] Deploy sonrası duman testi: yeni sürümün `/health` ve temel bir isteğe cevap verdiğini doğrulayan Argo CD `PostSync` hook'u.
- [ ] Otomatik geri alma: Argo Rollouts ile kademeli yayınlama (canary) ve metrik analizine bağlı otomatik rollback.
- [ ] minikube'de erişilemeyen kontrol düzlemi bileşenlerinin (etcd, scheduler, controller-manager) izlenmesini kube-prometheus-stack ayarlarında kapatmak; sürekli ateşlenen alarm, gerçek alarmları gizler.
