#!/usr/bin/env bash
#
# Oturum bulucu - "böyle bir oturumumuz vardı, bulamıyorum" sorusunun cevabı.
#
# Neden ayrı bir script: Claude Code transkriptleri cwd'ye göre AYRI proje
# klasörlerine yazılır. Worktree'de başlatılan iş
# ~/.claude/projects/<ana-dizin>--claude-worktrees-<ad>/ altına düşer, ana
# dizinde /resume ya da editörün oturum listesi onu HİÇ göstermez. Klasör
# adının kendisi geri çözülemez ("ornek.com" -> "ornek-com": nokta
# ve eğik çizgi aynı tireye eziliyor) - o yüzden gerçek yol dizin adından
# değil, transkriptin İÇİNDEKİ `cwd` alanından okunur.
#
# İkinci incelik: cwd oturum boyunca DEĞİŞEBİLİR (ana dizinde başlayıp
# worktree'ye geçmek olağan). Doğru olan SON cwd'dir; ilkini almak insanı
# yanlış dizine gönderir.
#
# Üçüncüsü: arama yalnız İNSAN SÖZLERİNDE yapılır. "kurumsal eposta" ifadesi
# araç çıktılarında ve dosya içeriklerinde binlerce kez geçer; aradığın oturum
# senin o cümleyi KURDUĞUN oturumdur. Filtre dream/harvest.sh ile aynı:
#   type=="user" && isMeta!=true && isSidechain!=true && promptSource!=null
#
# Kullanım:
#   find-session.sh <terim> [terim...] [--days N] [--context N]
#                   [--roots PREFIX] [--all] [--deep] [--limit N]
#
#   terimler VE'lenir: hepsi aynı oturumda geçmeli (aynı mesajda olması şart
#   değil). Türkçe i/ı/İ/I ailesi otomatik birbirine denk sayılır.
#
#   --days N     kaç gün geriye bakılsın (varsayılan 30)
#   --context N  oturum başına gösterilecek eşleşme sayısı (varsayılan 3)
#   --roots P    yalnız bu önekli proje klasörleri (varsayılan: hepsi)
#   --all        alt ajan (subagent) transkriptlerini de tara
#   --deep       asistan cevaplarında da ara, yalnız insan sözlerinde değil
#   --limit N    en çok N oturum yazdır (varsayılan 10)

set -euo pipefail

DAYS=30
CONTEXT=3
LIMIT=10
ROOTS_PREFIX=""
DEEP=0
INCLUDE_SUBAGENTS=0
PROJECTS_DIR="${CLAUDE_PROJECTS_DIR:-$HOME/.claude/projects}"
TERMS=()

while [ $# -gt 0 ]; do
  case "$1" in
    --days|--context|--limit|--roots) [ $# -ge 2 ] || { echo "değer eksik: $1" >&2; exit 2; } ;;
  esac
  case "$1" in
    --days)    DAYS="$2"; shift 2 ;;
    --context) CONTEXT="$2"; shift 2 ;;
    --limit)   LIMIT="$2"; shift 2 ;;
    --roots)   ROOTS_PREFIX="$2"; shift 2 ;;
    --deep)    DEEP=1; shift ;;
    --all)     INCLUDE_SUBAGENTS=1; shift ;;
    -h|--help) sed -n '2,40p' "$0"; exit 0 ;;
    --*)       echo "bilinmeyen argüman: $1" >&2; exit 2 ;;
    *)         TERMS+=("$1"); shift ;;
  esac
done

[ "${#TERMS[@]}" -eq 0 ] && { echo "en az bir arama terimi gerekli. --help" >&2; exit 2; }
for value in "$DAYS" "$CONTEXT" "$LIMIT"; do
  [[ "$value" =~ ^[1-9][0-9]*$ ]] || { echo "pozitif tamsayı gerekli: $value" >&2; exit 2; }
done
for dep in jq find date sort mktemp basename wc tail pgrep; do
  command -v "$dep" >/dev/null || { echo "bağımlılık eksik: $dep" >&2; exit 3; }
done
[ -d "$PROJECTS_DIR" ] || { echo "proje dizini yok: $PROJECTS_DIR" >&2; exit 3; }

# Türkçe nokta sorunu: grep -i ve jq test(;"i") ö/Ö, ş/Ş için doğru çalışır ama
# i/İ ve ı/I çiftlerini birbirine katlamaz (Unicode katlaması İngilizce'dir).
# Terimdeki her i-ailesi karakterini sınıfa açarak tek gerçek boşluğu kapat.
build_re() {
  local s="$1" out="" ch i
  for (( i=0; i<${#s}; i++ )); do
    ch="${s:$i:1}"
    case "$ch" in
      i|ı|I|İ) out+="[iıIİ]" ;;
      '\'|'.'|'['|']'|'{'|'}'|'('|')'|'*'|'+'|'?'|'^'|'$'|'|') out+="\\${ch}" ;;
      *)       out+="$ch" ;;
    esac
  done
  printf '%s' "$out"
}

RES=()
for t in "${TERMS[@]}"; do RES+=("$(build_re "$t")"); done
RE_ANY=$(IFS='|'; printf '%s' "${RES[*]}")

# Dosya seviyesinde ucuz ön eleme. Alt ajanlar bir alt dizinde durur, o yüzden
# varsayılan derinlik 2; --all onları da alır.
DEPTH_ARGS=(-mindepth 2 -maxdepth 2)
[ "$INCLUDE_SUBAGENTS" -eq 1 ] && DEPTH_ARGS=(-mindepth 2)

TMP=$(mktemp -d) || exit 3
trap 'rm -rf "$TMP"' EXIT
if ! find "$PROJECTS_DIR" "${DEPTH_ARGS[@]}" -type f -name '*.jsonl' \
     -newermt "${DAYS} days ago" -print0 > "$TMP/files"; then
  echo "transkript taraması başarısız: $PROJECTS_DIR" >&2; exit 3
fi
FILES=()
while IFS= read -r -d '' f; do
  rel="${f#"$PROJECTS_DIR"/}"
  [[ "$rel" == "$ROOTS_PREFIX"* ]] && FILES+=("$f")
done < <(sort -z "$TMP/files")
[ "${#FILES[@]}" -eq 0 ] && { echo "Son ${DAYS} günde transkript yok."; exit 0; }

if [ "$DEEP" -eq 1 ]; then
  ROLE_SELECT='(.type=="user" or .type=="assistant")'
elif [ "$INCLUDE_SUBAGENTS" -eq 1 ]; then
  ROLE_SELECT='.type=="user" and (.isMeta!=true) and (.promptSource!=null or .isSidechain==true)'
else
  ROLE_SELECT='.type=="user" and (.isMeta!=true) and (.promptSource!=null)'
fi
if [ "$INCLUDE_SUBAGENTS" -eq 0 ]; then ROLE_SELECT+=' and (.isSidechain!=true)'; fi

JQ_PROG='
def body: .message.content | if type == "string" then . else [.[]? | select(.type == "text") | .text] | join(" ") end;
select('"$ROLE_SELECT"' and (.timestamp != null))
| { ts: .timestamp, cwd: (.cwd // ""), branch: (.gitBranch // "-"),
    who: (if .type == "assistant" then "AI" else "SEN" end), text: body }
| select((.text | length) > 0)
'

parse_errors=0
record_id=0
for f in "${FILES[@]}"; do
  sid=$(basename "$f" .jsonl)
  record_id=$((record_id + 1))
  recfile="$TMP/$record_id.recs"
  if ! jq -c "$JQ_PROG" "$f" > "$recfile"; then
    echo "transkript ayrıştırılamadı, sonuçlar eksik: $f" >&2
    parse_errors=1; continue
  fi
  [ -s "$recfile" ] || { rm -f "$recfile"; continue; }

  all_terms=1
  for re in "${RES[@]}"; do
    if ! jq -e -s --arg re "$re" 'any(.[]; .text | test($re;"i"))' "$recfile" >/dev/null; then
      all_terms=0; break
    fi
  done
  [ "$all_terms" -eq 1 ] || continue
  nhits=$(jq -r --arg re "$RE_ANY" 'select(.text | test($re;"i")) | .ts' "$recfile" | wc -l)
  [ "$nhits" -eq 0 ] && { rm -f "$recfile"; continue; }

  # SON cwd doğru cwd: oturum ana dizinde başlayıp worktree'ye geçmiş olabilir.
  cwd=$(jq -r 'select((.cwd | type) == "string" and .cwd != "") | .cwd' "$f" | tail -1)
  branch=$(jq -r 'select(.gitBranch != null) | .gitBranch' "$f" | tail -1)
  last_ts=$(jq -r 'select(.timestamp != null) | .timestamp' "$f" | tail -1)
  first_ts=$(jq -r '.ts' "$recfile" | sed -n '1p')
  ntotal=$(wc -l < "$recfile")

  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "$last_ts" "$sid" "${cwd:-?}" "${branch:--}" "$first_ts" "$ntotal" "$nhits" "$record_id" >> "$TMP/index"
done

if [ ! -f "$TMP/index" ]; then
  echo "Uygun mesajlarda tüm terimler eşleşmedi: ${TERMS[*]}"
  echo "Öneri: --deep ile asistan cevaplarını da tara."
  exit "$((parse_errors * 4))"
fi

fmt_ts() { date -d "$1" '+%d.%m %H:%M' 2>/dev/null || printf '%s' "$1"; }

nfound=$(wc -l < "$TMP/index")
printf 'Aranan: %s · son %s gün · %s oturum eşleşti%s\n' \
  "${TERMS[*]}" "$DAYS" "$nfound" \
  "$(if [ "$DEEP" -eq 1 ]; then echo ' (--deep: asistan cevapları dahil)'; fi)"

sort -r "$TMP/index" | sed -n "1,${LIMIT}p" | while IFS=$'\t' read -r lts sid cwd branch fts ntotal nhits record_id; do
  recfile="$TMP/$record_id.recs"
  printf '\n━━━ %s\n' "$sid"
  printf '  dizin     %s\n' "$cwd"
  printf '  dal       %s\n' "$branch"
  printf '  etkinlik  %s → %s · %s söz · %s eşleşme\n' \
    "$(fmt_ts "$fts")" "$(fmt_ts "$lts")" "$ntotal" "$nhits"

  if pgrep -af -- "--resume[= ]$sid" >/dev/null 2>&1; then
    printf '  durum     UYARI: bu oturum ŞU AN CANLI - ikinci kopya açma\n'
  fi
  case "$cwd" in
    */.claude/worktrees/*|*/worktrees/*)
      printf '  not       worktree oturumu - ana dizinin listesinde GÖRÜNMEZ\n' ;;
  esac

  # Alıntı eşleşmenin ETRAFINDAN kesilir, mesajın başından değil: yapıştırılmış
  # 5000 karakterlik bir PRD'nin ilk 150 karakteri neden eşleştiğini söylemez.
  printf '  eşleşmeler\n'
  jq -r --arg re "$RE_ANY" '
    (.text | gsub("\\s+";" ")) as $t
    | ($t | test($re;"i")) as $hit
    | select($hit)
    | ($t | match($re;"i").offset) as $off
    | (if $off > 60 then $off - 60 else 0 end) as $from
    | [ .ts, .who,
        (if $from > 0 then "…" else "" end) + $t[$from:$from+150]
        + (if ($t | length) > ($from + 150) then "…" else "" end) ]
    | @tsv' \
     "$recfile" | tail -n "$CONTEXT" |
  while IFS=$'\t' read -r ts who text; do
    printf '    [%s %s] %s\n' "$(fmt_ts "$ts")" "$who" "$text"
  done

  printf '  devam     cd %q && claude --resume %s\n' "$cwd" "$sid"
done

printf "Canlı oturum uyarısının yokluğu, oturumun kapalı olduğunu kanıtlamaz.\n"
exit "$((parse_errors * 4))"
