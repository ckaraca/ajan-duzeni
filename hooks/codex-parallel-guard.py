#!/usr/bin/env python3
"""PreToolUse hook: aynı anda en fazla N paralel Codex işi.

Neden: paralel iş her birleşmede rebase ister, dalları birbirine düşürür ve
model kotasını hızla tüketir. Sınır bir rica olarak nota yazıldığında baskı
altında atlanır; hook olarak yazıldığında modelin ne düşündüğüne bakmadan
çalışır.

"Aktif iş" = son ACTIVE_WINDOW_MIN dakikada Codex rollout dosyası yazılmış bir
çalışma dizini. Rollout'un ilk satırı (session_meta) cwd'yi taşır; dosya iş
boyunca yazıldığı için değişiklik zamanı canlılığın iyi bir vekilidir.

Yeni bir Codex çağrısı (codex-plugin-cc companion task/review/adversarial-review
ya da `codex exec`), hedef dizin dışındaki aktif işler zaten sınırdaysa
reddedilir. Aynı dizinde süren iş (uygula -> incele -> düzelt) engellenmez.

Ayarlar (ortam değişkeni):
  CODEX_PARALLEL_LIMIT   varsayılan 2
  CODEX_ACTIVE_WINDOW    dakika, varsayılan 15
  CODEX_SESSIONS_DIR     varsayılan ~/.codex/sessions

Bozuk ya da beklenmeyen girdide hiçbir karar vermez (exit 0).
"""
import datetime
import json
import os
import re
import shlex
import sys
import time

COMPANION_RE = re.compile(r"codex-companion\.mjs\s+(task|review|adversarial-review)\b")
EXEC_RE = re.compile(r"(^|[\s;&|(])codex\s+exec\b")


def settings():
    try:
        limit = int(os.environ.get("CODEX_PARALLEL_LIMIT", "2"))
        window = int(os.environ.get("CODEX_ACTIVE_WINDOW", "15"))
    except ValueError:
        limit, window = 2, 15
    sessions = os.path.expanduser(os.environ.get("CODEX_SESSIONS_DIR", "~/.codex/sessions"))
    return limit, window, sessions


def target_cwd(command, default):
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    for flag in ("--cwd", "-C", "--cd"):
        if flag in tokens:
            i = tokens.index(flag)
            if i + 1 < len(tokens):
                return os.path.realpath(os.path.expanduser(tokens[i + 1]))
    return os.path.realpath(default)


def active_cwds(window_min, sessions):
    cutoff = time.time() - window_min * 60
    found = set()
    for delta in (0, 1):
        day = datetime.date.today() - datetime.timedelta(days=delta)
        d = os.path.join(sessions, f"{day:%Y}", f"{day:%m}", f"{day:%d}")
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            if not e.name.endswith(".jsonl"):
                continue
            try:
                if e.stat().st_mtime < cutoff:
                    continue
                with open(e.path, errors="ignore") as fh:
                    first = json.loads(fh.readline())
            except (OSError, ValueError):
                continue
            cwd = (first.get("payload") or {}).get("cwd")
            if cwd:
                found.add(os.path.realpath(cwd))
    return found


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict) or payload.get("tool_name") != "Bash":
        return 0
    command = (payload.get("tool_input") or {}).get("command") or ""
    if not isinstance(command, str) or not (COMPANION_RE.search(command) or EXEC_RE.search(command)):
        return 0

    limit, window, sessions = settings()
    target = target_cwd(command, payload.get("cwd") or os.getcwd())
    others = sorted(c for c in active_cwds(window, sessions) if c != target)
    if len(others) < limit:
        return 0

    names = ", ".join(os.path.basename(c) for c in others)
    reason = (
        f"Paralel iş sınırı ({limit}) dolu: son {window} dakikada şu dizinlerde Codex işi var: {names}. "
        "Yeni bir Codex işi başlatma; birinin bitmesini bekle ya da kullanıcıya hangisinin "
        "durdurulacağını sor. Sınırı yalnız kullanıcı değiştirir (CODEX_PARALLEL_LIMIT)."
    )
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
