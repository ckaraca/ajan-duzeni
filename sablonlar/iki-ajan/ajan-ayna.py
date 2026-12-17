#!/usr/bin/env python3
"""İki ajan (Claude Code, Codex), tek kaynak: talimat ve skill'lerin kopyası elle tutulmaz, üretilir ve denetlenir.

Kaynak tek: CLAUDE.md ve .claude/skills/. Codex CLAUDE.md'yi .codex/config.toml'daki
project_doc_fallback_filenames ile okur; skill'leri .agents/skills/ altında arar ve o dizin bu betiğin ürettiği
bayt-bayt kopyadır. Doğduğu olay: elle tutulan AGENTS.md ve skill kopyaları on gün içinde kaynaktan saptı
(eski sunucu adresi, eksik kurallar); ikinci ajan haftalarca eski kurallarla çalıştı ve kimse fark etmedi.

Denetler (--check):
  - .agents/skills/ = .claude/skills/ (eksik, fazla, farklı dosya yok)
  - kökte AGENTS.md / AGENTS.override.md yok: varsa Codex CLAUDE.md yerine onu okur
  - .codex/config.toml CLAUDE.md'yi yedek talimat dosyası olarak gösteriyor
  - CLAUDE.md Codex'in talimat bütçesini (project_doc_max_bytes, varsayılan 32768 bayt) aşmıyor; aşarsa sonu kesilir

Kullanım (proje kökünde; pre-commit'e --check):
  python3 -I ajan-ayna.py           # .agents/skills/'i yeniden üret
  python3 -I ajan-ayna.py --check   # yalnız denetle
  python3 -I ajan-ayna.py --kok <dizin> --butce 65536
Çıkış 1 = sapma ya da kural ihlali; sebepler stderr'e.
"""
import argparse
import shutil
import sys
from pathlib import Path

FALLBACK = 'project_doc_fallback_filenames = ["CLAUDE.md"]'


def files(root):
    if not root.is_dir():
        return {}
    return {p.relative_to(root).as_posix(): p for p in sorted(root.rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts and p.name != ".DS_Store"}


def drift(src, dst):
    a, b = files(src), files(dst)
    out = [f"eksik: {dst.name}/{y}" for y in a if y not in b]
    out += [f"fazla: {dst.name}/{y}" for y in b if y not in a]
    out += [f"farklı: {dst.name}/{y}" for y in a if y in b and a[y].read_bytes() != b[y].read_bytes()]
    return out


def rules(root, budget):
    out = [f"{n} var: Codex CLAUDE.md yerine onu okur; kurallar yalnız CLAUDE.md'de durmalı"
           for n in ("AGENTS.md", "AGENTS.override.md") if (root / n).exists()]
    cfg = root / ".codex" / "config.toml"
    if not cfg.is_file() or FALLBACK not in cfg.read_text(encoding="utf-8"):
        out.append(f".codex/config.toml: '{FALLBACK}' satırı yok")
    doc = root / "CLAUDE.md"
    if not doc.is_file():
        out.append("CLAUDE.md yok")
    elif doc.stat().st_size > budget:
        out.append(f"CLAUDE.md {doc.stat().st_size} bayt > {budget}: Codex sonunu keser; ayrıntıyı başka belgeye taşı")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--kok", default=".")
    ap.add_argument("--butce", type=int, default=32768)
    a = ap.parse_args(argv)
    root = Path(a.kok).resolve()
    src, dst = root / ".claude" / "skills", root / ".agents" / "skills"
    errors = rules(root, a.butce)
    if a.check:
        errors += drift(src, dst)
    else:
        if dst.exists():
            shutil.rmtree(dst)
        for rel, p in files(src).items():
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst / rel)
        print(f".agents/skills/ yeniden üretildi ({len(files(dst))} dosya)")
    for e in errors:
        print("ajan-ayna: " + e, file=sys.stderr)
    if a.check and any(e.startswith(("eksik", "fazla", "farklı")) for e in errors):
        print("düzeltme: python3 -I ajan-ayna.py", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
