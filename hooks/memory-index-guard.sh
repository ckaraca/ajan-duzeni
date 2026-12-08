#!/usr/bin/env bash
#
# PostToolUse uyarısı: otomatik hafıza indeksi (MEMORY.md) eşiği aşınca.
#
# Claude Code projenin hafıza indeksini (~/.claude/projects/<proje>/memory/MEMORY.md)
# her oturumun bağlamına yükler ve belli bir boyuttan sonra KESİK yükler. İndeks
# büyüdükçe her oturum bedel öder; kesildiğinde son satırlar hiç okunmaz. İndeksin
# işaret ettiği konu dosyaları yüklenmez, bedeli yoktur. Bu yüzden toplama bir
# indeks işidir: satırı taşı, dosyaya dokunma.
#
# Eşik aşılınca modele kural-kayıt ayrımını hatırlatır. Hiçbir zaman engellemez,
# hiçbir şeyi düzenlemez. jq gerekir; yoksa sessizce çıkar.
#
# Ayar: MEMORY_INDEX_MAX_BYTES (varsayılan 23500, kesilme sınırından ~1 KB önce).

set -uo pipefail
command -v jq >/dev/null 2>&1 || exit 0

THRESHOLD_BYTES="${MEMORY_INDEX_MAX_BYTES:-23500}"

payload=$(cat)
file=$(printf '%s' "$payload" | jq -r '.tool_input.file_path // .tool_response.filePath // empty' 2>/dev/null)

# Yalnız otomatik hafıza indeksi; projenin kökündeki kendi MEMORY.md'si değil.
case "$file" in
  */memory/MEMORY.md) ;;
  *) exit 0 ;;
esac
[ -f "$file" ] || exit 0

size=$(wc -c < "$file" 2>/dev/null | tr -d ' ')
[ -n "$size" ] || exit 0
[ "$size" -gt "$THRESHOLD_BYTES" ] || exit 0

archive="$(dirname "$file")/LEGEND.md"

read -r -d '' msg <<EOF || true
MEMORY.md ${size} bayt (eşik ${THRESHOLD_BYTES}). Toplama zamanı; kural-kayıt ayrımını uygula:

- Davranışı DEĞİŞTİREN satırlar MEMORY.md'de kalır: tuzaklar, geri bildirimler, kısıtlar, başvuru bilgileri, açık işler.
- Ne OLDUĞUNU anlatan ve KAPANMIŞ satırlar ${archive} dosyasına taşınır: çözülmüş olaylar, birleşmiş işler, biten dönemler.

GÜVENLİK KURALI: bir olay satırını, taşıdığı ders MEMORY.md'de ayrı bir satır olarak duruyorsa arşivle. Durmuyorsa önce dersi yaz.

Taşıma bir indeks işidir: konu dosyalarına dokunma, yalnız satırı taşı. Kural silerek küçültme; uzun satırı kısalt ya da konuya göre ikinci bir indekse böl.
EOF

jq -n --arg msg "$msg" '{hookSpecificOutput:{hookEventName:"PostToolUse",additionalContext:$msg}}'
