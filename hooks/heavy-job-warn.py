#!/usr/bin/env python3
"""PreToolUse uyarısı: paylaşılan ya da canlı bir makinede ağır test/build işi.

Doğduğu olay: ajanların test koşuları, uygulamanın da koştuğu bir makinede yükü
çekirdek sayısının katlarına çıkardı, ters vekil uygulamanın rotasını kaybetti
ve site düştü. Kural "ağır iş ayrı test sunucusunda koşar" idi; nota yazılıydı
ve baskı altında atlandı.

Bu hook ENGELLEMEZ: izin kararı vermez, komut normal izin akışından geçer. Yalnız
modele bir bağlam notu, kullanıcıya bir satır uyarı ekler. Engelleyen sürüm
istersen `permissionDecision: "deny"` döndür; uyaran sürümle başlamak, yanlış
alarmları görmeden işi durdurmamak içindir.

Ağır sayılan:
- vitest: tam süit (yol yok), filtreli koşu, dizin ya da FILE_LIMIT'ten fazla dosya
- tam tsc (`tsc --noEmit`, `tsc -p ...`, dosya adı verilmemiş tsc, `pnpm typecheck`)
- build: `next build`, `pnpm build`, `npm run build`
- HEAVY_WARN_ENV içinde sayılan bir ortam değişkeniyle başlayan test koşusu

Ayarlar (ortam değişkeni):
  HEAVY_WARN_HOSTS       virgülle hostname listesi; "*" her makine. BOŞSA HOOK SUSAR.
  HEAVY_WARN_REMOTE      işi başka makineye taşıyan komut öneki, ör. "scripts/remote-test.sh --".
                         Komut bunu içeriyorsa uyarı yok; uyarı metni bunu önerir.
  HEAVY_WARN_FILE_LIMIT  varsayılan 15
  HEAVY_WARN_ENV         virgülle AD=DEĞER listesi, ör. "RUN_REAL_DB_TESTS=1"
"""
import json
import os
import re
import shlex
import socket
import sys

TEST_FILE_RE = re.compile(r"\.test\.[cm]?[jt]sx?$")
# Değer alan bayraklar: değerleri yol ya da filtre değildir (`-t subtracts`).
VALUED = {"-t", "--testNamePattern", "--project", "--shard", "--reporter", "--outputFile", "-c", "--config",
          "--dir", "--root", "-r", "--pool", "--maxWorkers", "--minWorkers", "--environment", "--mode",
          "--retry", "--configLoader", "--testTimeout", "--hookTimeout", "--bail", "--changed", "--exclude",
          "--include", "--sequence.seed", "--coverage.provider"}
RUNNERS = {"npx", "pnpm", "yarn", "npm", "exec", "bunx", "node", "dlx"}


def settings():
    hosts = [h.strip() for h in os.environ.get("HEAVY_WARN_HOSTS", "").split(",") if h.strip()]
    remote = os.environ.get("HEAVY_WARN_REMOTE", "").strip()
    try:
        limit = int(os.environ.get("HEAVY_WARN_FILE_LIMIT", "15"))
    except ValueError:
        limit = 15
    flags = {}
    for item in os.environ.get("HEAVY_WARN_ENV", "").split(","):
        k, sep, v = item.strip().partition("=")
        if k and sep:
            flags[k] = v
    return hosts, remote, limit, flags


def split_segments(command):
    """; & | && || ve satır sonlarından TIRNAK DIŞINDA böler: `grep -E "a|tsc"` tek parçadır."""
    segs, cur, quote, i = [], [], None, 0
    while i < len(command):
        ch = command[i]
        if quote:
            cur.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < len(command):
                cur.append(command[i + 1])
                i += 1
            elif ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            cur.append(ch)
        elif ch == "&" and ((cur and cur[-1] in "<>") or command[i + 1:i + 2] == ">"):
            cur.append(ch)  # yönlendirme (`2>&1`, `&>`), komut ayırıcı değil
        elif ch in ";&|\n":
            segs.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    segs.append("".join(cur))
    return segs


def tokens_of(segment):
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def count_tests(path, limit):
    n = 0
    for _root, dirs, names in os.walk(path):
        dirs[:] = [d for d in dirs if d != "node_modules"]
        n += sum(1 for name in names if TEST_FILE_RE.search(name))
        if n > limit:
            break
    return n


def judge_vitest(args, cwd, env_vars, limit, flags):
    for k, v in flags.items():
        if env_vars.get(k) == v:
            return f"{k}={v} ile test koşusu"
    pos, skip = [], False
    for a in args:
        if re.match(r"^\d*[<>]", a) or a.startswith("&>"):
            break  # yönlendirme vitest argümanlarını bitirir
        if skip:
            skip = False
        elif a.startswith("-"):
            skip = a in VALUED
        else:
            pos.append(a)
    if not pos:
        return "tam vitest süiti"
    files, filters = 0, []
    for p in pos:
        full = os.path.join(cwd, p)
        if os.path.isdir(full):
            files += count_tests(full, limit)
        elif ".test." in p:
            files += 1
        else:
            filters.append(p)
    if filters:
        return f"filtreli vitest koşusu ({', '.join(filters)[:40]})"
    if files > limit:
        return f"{files}+ dosyalık vitest koşusu"
    return None


def judge_segment(segment, cwd, limit, flags):
    toks = tokens_of(segment)
    env_vars = {}
    while toks and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]):
        k, _, v = toks.pop(0).partition("=")
        env_vars[k] = v
    if toks and toks[0] == "env":
        toks.pop(0)
        while toks and "=" in toks[0] and not toks[0].startswith("-"):
            k, _, v = toks.pop(0).partition("=")
            env_vars[k] = v
    if toks and toks[0] == "timeout":
        toks.pop(0)
        while toks and (toks[0].startswith("-") or re.match(r"^\d+[smhd]?$", toks[0])):
            toks.pop(0)
    if not toks:
        return None
    joined = " ".join(toks)

    # Derleyici ya da test koşucusu yalnız KOMUT konumunda sayılır: ilk kelime ya da bir
    # koşucudan (`npx`, `pnpm exec`, ...) hemen sonra. `for` listesindeki bir kelime koşu değildir.
    base = [os.path.basename(t) for t in toks]
    lead = 0
    while lead < len(base) and base[lead] in RUNNERS:
        lead += 1
    base = base[:lead + 1] + ["" for _ in base[lead + 1:]]
    if base[lead:lead + 1] == ["next"] and toks[lead + 1:lead + 2] == ["build"]:
        return "build (next build)"
    if re.match(r"^(pnpm|npm|yarn)( run)? build\b", joined):
        return "build"
    if re.match(r"^(pnpm|npm|yarn)( run)? typecheck\b", joined):
        return "tam tip denetimi (typecheck)"
    if "tsc" in base:
        rest = toks[base.index("tsc") + 1:]
        if any(r in ("--version", "-v", "--help", "-h") for r in rest):
            return None
        if not any(re.search(r"\.[cm]?tsx?$", r) for r in rest if not r.startswith("-")):
            return "tam tsc"
        return None

    if "vitest" in base or any(b.endswith("vitest.mjs") for b in base):
        idx = next(i for i, b in enumerate(base) if b == "vitest" or b.endswith("vitest.mjs"))
        rest = toks[idx + 1:]
        if rest and rest[0] == "run":
            rest = rest[1:]
        elif rest and rest[0] in ("watch", "dev", "list"):
            return None
        return judge_vitest(rest, cwd, env_vars, limit, flags)
    m = re.match(r"^(pnpm|npm|yarn)( run)? (test:run|test)\b(.*)$", joined)
    if m:
        rest = tokens_of(m.group(4))
        if rest and rest[0] == "--":
            rest = rest[1:]
        return judge_vitest(rest, cwd, env_vars, limit, flags)
    return None


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict) or payload.get("tool_name") != "Bash":
        return 0
    hosts, remote, limit, flags = settings()
    if not hosts or ("*" not in hosts and socket.gethostname() not in hosts):
        return 0
    command = (payload.get("tool_input") or {}).get("command") or ""
    if not isinstance(command, str) or (remote and remote.split()[0] in command):
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    reasons = []
    for seg in split_segments(command):
        seg = seg.strip().lstrip("(").strip()
        if not seg:
            continue
        cd = re.match(r"^cd\s+(\S+)$", seg)
        if cd:
            cwd = os.path.join(cwd, os.path.expanduser(cd.group(1).strip("'\"")))
            continue
        why = judge_segment(seg, cwd, limit, flags)
        if why:
            reasons.append(why)
    if not reasons:
        return 0
    what = "; ".join(dict.fromkeys(reasons))
    where = f"Komutu şöyle gönder: {remote} <aynı komut>. " if remote else ""
    context = (
        f"UYARI: bu komut ağır işin koşmaması gereken bir makinede ağır bir iş başlatıyor ({what}). "
        f"Kural: tam süit, filtreli ya da {limit}+ dosyalık test, tam tip denetimi ve build ayrı "
        f"test makinesinde koşar. {where}"
        "Bu bir uyarıdır, engel değildir. Bir alt ajana yaptırıyorsan talimatına aynı kuralı ekle."
    )
    print(json.dumps({
        "systemMessage": f"Uyarı: bu makinede ağır iş: {what}",
        "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": context},
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
