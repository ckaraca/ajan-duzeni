#!/usr/bin/env bash
# hafiza.sh: cron ve hook için sarmalayıcı.
# Cron'un PATH'i /usr/bin:/bin'dir; claude çoğu kurulumda ~/.local/bin altındadır.
# Bağımlılık eksikse bunu sessizce değil günlüğe ve durum dosyasına yazarak bildirir
# (eski gece işi bağımlılık kontrolünde günlüğe yazmadan çıkıyordu ve aylarca
# kimse fark etmedi).
set -u
export PATH="$HOME/.local/bin:$HOME/bin:/usr/local/bin:$PATH"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HAFIZA_HOME="${HAFIZA_HOME:-$HOME/.claude/hafiza}"
mkdir -p "$HAFIZA_HOME/log"
logf="$HAFIZA_HOME/log/hafiza.log"

if [ "${1:-}" = "hook" ]; then
  # Hook asla bloklamaz ve asla hata vermez.
  command -v python3 >/dev/null 2>&1 || exit 0
  python3 "$here/scripts/hafiza.py" hook 2>/dev/null || true
  exit 0
fi

missing=""
command -v python3 >/dev/null 2>&1 || missing="python3"
if [ "${HAFIZA_FAKE_MODEL:-}" != "1" ]; then
  command -v "${HAFIZA_CLAUDE:-claude}" >/dev/null 2>&1 || missing="$missing claude"
fi
if [ -n "$missing" ]; then
  stamp="$(date '+%Y-%m-%d %H:%M:%S')"
  echo "[$stamp] HATA: bağımlılık yok:$missing (PATH=$PATH)" >> "$logf"
  printf '{"gunluk":{"son_hata":"%s","hata":"bağımlılık yok:%s"}}\n' "$(date -Iseconds)" "$missing" \
    > "$HAFIZA_HOME/durum.json.eksik"
  exit 2
fi
rm -f "$HAFIZA_HOME/durum.json.eksik"
exec python3 "$here/scripts/hafiza.py" "$@"
