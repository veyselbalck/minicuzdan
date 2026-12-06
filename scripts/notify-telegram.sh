#!/usr/bin/env bash
# Başarısız olan bir systemd unit'ini Telegram alarm grubuna bildirir.
# Elle çağrılmaz: unit'teki OnFailure=minicuzdan-notify@%n.service tetikler,
# o da bu script'i başarısız unit'in adıyla çalıştırır.
set -euo pipefail

UNIT="${1:?kullanim: notify-telegram.sh <unit-adi>}"
# Token ortam değişkeninde değil, systemd'nin sadece bu servise açtığı dosyada (LoadCredential).
TOKEN_FILE="${CREDENTIALS_DIRECTORY:?LoadCredential tanimli degil}/telegram-token"
CHAT_ID="${TELEGRAM_CHAT_ID:?TELEGRAM_CHAT_ID tanimli degil}"

RESULT="$(systemctl show -p Result --value "$UNIT")"            # exit-code, timeout, signal...
INVOCATION="$(systemctl show -p InvocationID --value "$UNIT")"  # başarısız olan çalıştırmanın kimliği
# Sadece o çalıştırmanın son 15 log satırı: nöbetçi telefondan sorunu görebilsin.
if [ -n "$INVOCATION" ]; then
  LOGS="$(journalctl _SYSTEMD_INVOCATION_ID="$INVOCATION" -n 15 --no-pager -o cat 2>&1 || true)"
else
  LOGS="$(journalctl -u "$UNIT" -n 15 --no-pager -o cat 2>&1 || true)"
fi

TEXT="🔴 ${UNIT} BAŞARISIZ
Sunucu: $(hostname)
Sonuç: ${RESULT:-bilinmiyor}
Zaman: $(date -u '+%F %T') UTC

Son loglar:
${LOGS:-(log yok)}"

# Token URL'nin içinde. Komut satırına yazılsaydı `ps` ile sunucudaki herkes görebilirdi;
# bu yüzden URL curl'e stdin'den config olarak verilir.
printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$(cat "$TOKEN_FILE")" |
  curl --config - -sS --fail --max-time 15 --retry 3 \
    --data-urlencode "chat_id=${CHAT_ID}" \
    --data-urlencode "text=${TEXT}" \
    -o /dev/null
echo "bildirim gönderildi: $UNIT ($RESULT)"
