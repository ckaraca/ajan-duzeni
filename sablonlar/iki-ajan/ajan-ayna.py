#!/usr/bin/env python3
"""İki ajan (Claude Code, Codex), tek kaynak: talimat ve skill'lerin kopyası elle tutulmaz, üretilir ve denetlenir.

Kaynak tek: CLAUDE.md ve .claude/skills/. Codex CLAUDE.md'yi .codex/config.toml'daki
project_doc_fallback_filenames ile okur; skill'leri .agents/skills/ altında arar ve o dizin bu betiğin ürettiği
bayt-bayt kopyadır. Doğduğu olay: elle tutulan AGENTS.md ve skill kopyaları on gün içinde kaynaktan saptı
(eski sunucu adresi, eksik kurallar); ikinci ajan haftalarca eski kurallarla çalıştı ve kimse fark etmedi.

Denetler (--check):
  - .agents/skills/ = .claude/skills/ (eksik, fazla, farklı içerik, farklı çalıştırma izni yok)
  - hiçbir dizinde AGENTS.md / AGENTS.override.md yok: Codex kökten çalışılan dizine kadar hepsini okur
  - .codex/config.toml'da üst düzey, etkin project_doc_fallback_filenames CLAUDE.md'yi içeriyor
  - CLAUDE.md Codex'in talimat bütçesini aşmıyor: config'teki project_doc_max_bytes, yoksa --butce (32768 bayt)
Bağlar izlenmez: kaynakta dosya ya da dizin bağı, ayna yolunda bağ varsa hata verilir, hiçbir şey silinmez.
Üretim önce geçici bir dizine yazar, bitince yerine taşır; iki koşu aynı anda çalışmaz (.agents/.ayna-kilit).

Kullanım (proje kökünde; pre-commit'e --check):
  python3 -I ajan-ayna.py           # .agents/skills/'i yeniden üret
  python3 -I ajan-ayna.py --check   # yalnız denetle
  python3 -I ajan-ayna.py --kok <dizin> --butce 65536
Çıkış 1 = sapma ya da kural ihlali; sebepler stderr'e.
"""
import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", "__pycache__"}


class AynaHatasi(Exception):
    pass


def files(root):
    """(göreli yol -> dosya) ve bulunan bağların listesi. Bağlar izlenmez, kopyalanmaz."""
    out, links = {}, []
    if not root.is_dir():
        return out, links
    for d, dirs, names in os.walk(root, followlinks=False):
        base = Path(d)
        for n in list(dirs):
            if (base / n).is_symlink():
                links.append((base / n).relative_to(root).as_posix())
                dirs.remove(n)
            elif n in SKIP_DIRS:
                dirs.remove(n)
        for n in names:
            p = base / n
            if n == ".DS_Store":
                continue
            if p.is_symlink():
                links.append(p.relative_to(root).as_posix())
            else:
                out[p.relative_to(root).as_posix()] = p
    return dict(sorted(out.items())), sorted(links)


def executable(p):
    return bool(p.stat().st_mode & 0o111)


def drift(src, dst):
    (a, _), (b, blinks) = files(src), files(dst)
    out = [f"eksik: skills/{y}" for y in a if y not in b]
    out += [f"fazla: skills/{y}" for y in list(b) + blinks if y not in a]
    for y in a:
        if y in b and a[y].read_bytes() != b[y].read_bytes():
            out.append(f"farklı: skills/{y}")
        elif y in b and executable(a[y]) != executable(b[y]):
            out.append(f"izin: skills/{y} (çalıştırma izni farklı)")
    return out


def top_level_settings(text):
    """config.toml'un üst düzey anahtarları. tomllib (3.11+) yoksa yalnız bu iki anahtarın basit biçimi okunur."""
    try:
        import tomllib
    except ImportError:
        tomllib = None
    if tomllib:
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise AynaHatasi(f".codex/config.toml okunamadı: {e}")
        return {k: v for k, v in data.items() if not isinstance(v, dict)}
    out = {}
    for line in text.splitlines():
        s = line.split("#", 1)[0].strip()
        if s.startswith("["):
            break
        m = re.match(r"^([A-Za-z0-9_]+)\s*=\s*(.+)$", s)
        if m:
            try:
                out[m.group(1)] = json.loads(m.group(2))
            except ValueError:
                out[m.group(1)] = m.group(2)
    return out


def rules(root, budget):
    out = []
    for d, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [n for n in dirs if n not in SKIP_DIRS]
        for n in ("AGENTS.md", "AGENTS.override.md"):
            if n in names:
                rel = (Path(d) / n).relative_to(root).as_posix()
                out.append(f"{rel} var: Codex CLAUDE.md'nin yanında onu da okur; kurallar yalnız CLAUDE.md'de durmalı")
    cfg = root / ".codex" / "config.toml"
    settings = top_level_settings(cfg.read_text(encoding="utf-8")) if cfg.is_file() else {}
    fallback = settings.get("project_doc_fallback_filenames")
    if not isinstance(fallback, list) or "CLAUDE.md" not in fallback:
        out.append('.codex/config.toml: üst düzeyde etkin project_doc_fallback_filenames = ["CLAUDE.md"] yok')
    limit = settings.get("project_doc_max_bytes")
    if isinstance(limit, int) and limit > 0:
        budget = min(budget, limit)
    doc = root / "CLAUDE.md"
    if not doc.is_file():
        out.append("CLAUDE.md yok")
    elif doc.stat().st_size > budget:
        out.append(f"CLAUDE.md {doc.stat().st_size} bayt > {budget}: Codex sonunu keser; ayrıntıyı başka belgeye taşı")
    return out


def check_paths(root, src, dst):
    for p in (root / ".claude", src, root / ".agents", dst):
        if p.is_symlink():
            raise AynaHatasi(f"{p.relative_to(root).as_posix()} bir bağ: ayna bağ üzerinden yazmaz ya da silmez")
    if not src.is_dir():
        raise AynaHatasi(".claude/skills yok: kaynak olmadan ayna üretilmez, var olan ayna silinmez")


def generate(root, src, dst):
    check_paths(root, src, dst)
    srcfiles, links = files(src)
    if links:
        raise AynaHatasi("kaynakta bağ var, kopyalanmaz: " + ", ".join(f"skills/{x}" for x in links))
    dst.parent.mkdir(exist_ok=True)
    lock = dst.parent / ".ayna-kilit"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise AynaHatasi(f"başka bir ayna koşusu sürüyor ({lock}); takılı kaldıysa dosyayı silin")
    new, old = dst.parent / f".skills-yeni-{os.getpid()}", dst.parent / f".skills-eski-{os.getpid()}"
    try:
        for rel, p in srcfiles.items():
            (new / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, new / rel)
        new.mkdir(exist_ok=True)
        if dst.exists():
            os.replace(dst, old)
        os.replace(new, dst)
    finally:
        shutil.rmtree(new, True)
        shutil.rmtree(old, True)
        os.close(fd)
        lock.unlink()
    return len(srcfiles)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--kok", default=".")
    ap.add_argument("--butce", type=int, default=32768)
    a = ap.parse_args(argv)
    root = Path(a.kok).resolve()
    src, dst = root / ".claude" / "skills", root / ".agents" / "skills"
    try:
        errors = rules(root, a.butce)
        if a.check:
            check_paths(root, src, dst)
            errors += [f"bağ: skills/{x} (kopyalanmaz)" for x in files(src)[1]] + drift(src, dst)
        else:
            print(f".agents/skills/ yeniden üretildi ({generate(root, src, dst)} dosya)")
    except AynaHatasi as e:
        errors = [str(e)]
    for e in errors:
        print("ajan-ayna: " + e, file=sys.stderr)
    if a.check and any(e.startswith(("eksik", "fazla", "farklı", "izin")) for e in errors):
        print("düzeltme: python3 -I ajan-ayna.py", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
