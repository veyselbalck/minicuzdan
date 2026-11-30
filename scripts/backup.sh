#!/usr/bin/env bash
# minicuzdan Postgres yedeği: pg_dump (custom format) + doğrulama + saklama süresi.
# VM'de deploy kullanıcısı çalıştırır (systemd timer: deploy/minicuzdan-backup.timer).
set -euo pipefail   # hata olursa dur, tanımsız değişken hata, boru hattında hata yutulmasın

APP_DIR="${APP_DIR:-/opt/minicuzdan}"              # compose.yaml ve .env burada
BACKUP_DIR="${BACKUP_DIR:-/var/backups/minicuzdan}"
RETENTION_DAYS="${RETENTION_DAYS:-7}"

cd "$APP_DIR"
umask 077   # yeni dosyalar sadece sahibine açık (600): yedekte müşteri verisi var

STAMP="$(date +%F_%H%M%S)"
TARGET="$BACKUP_DIR/minicuzdan-$STAMP.dump"
TMP="$TARGET.partial"
trap 'rm -f "$TMP"' EXIT   # yarıda kalırsa yarım dosya "yedek" gibi ortada kalmasın

# pg_dump container'ın İÇİNDE çalışır (VM'e Postgres istemcisi kurmaya gerek yok).
# Tek tırnak: $POSTGRES_USER/$POSTGRES_DB container'ın kendi ortamından okunur, şifre ekrana/loga düşmez.
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' > "$TMP"

# Boş ya da bozuk dosyayı yedek sayma: pg_restore içindekileri listeleyebiliyor mu?
docker compose exec -T db pg_restore --list < "$TMP" > /dev/null

mv "$TMP" "$TARGET"   # sadece doğrulanmış dosya gerçek adını alır
echo "yedek tamam: $TARGET ($(du -h "$TARGET" | cut -f1))"

# Saklama: RETENTION_DAYS günden eski yedekleri sil (disk dolmasın)
find "$BACKUP_DIR" -name 'minicuzdan-*.dump' -type f -mtime +"$RETENTION_DAYS" -print -delete
