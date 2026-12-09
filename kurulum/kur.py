#!/usr/bin/env python3
"""kur: ajan-duzeni skill ve hook'larını ~/.claude altına kurar.

Tekrar koşulabilir: ikinci koşu hiçbir şeyi değiştirmez, hiçbir şeyi iki kez eklemez.

  ./kur.sh                      varsayılan skill'ler + hook'lar + gece işi
  ./kur.sh --dry-run            ne yapacağını söyler, hiçbir şey yazmaz
  ./kur.sh --hooks hafiza       yalnız adı verilen hook'ları bağlar (all | none | liste)
  ./kur.sh --skills all         bütün skill'ler (varsayılan: hafiza, tdd-strict-tr, find-session)
  ./kur.sh --no-schedule        gece işini kurmaz
  ./kur.sh --overwrite          sende farklı duran dosyanın üzerine yazar (eskisi saklanır)

Üç söz verir:
- Sende farklı duran bir dosyaya --overwrite olmadan dokunmaz; farkı söyler.
- settings.json'a yalnız ekler: var olan hook'ların, izinlerin ve ayarların yerinde kalır,
  değişiklikten önce yedeği alınır. Dosya okunamıyorsa hiçbir şey yazmadan durur.
- Gece işini bir kez kurar: Linux'ta crontab satırı, macOS'ta launchd işi. İkisi de
  claude ve python3'ün kurulum anındaki yerini PATH'e yazar (cron ve launchd'nin PATH'i
  dardır; eski gece işi bu yüzden iki ay sessizce hiç çalışmadı). Kaydı elle
  değiştirdiysen ona da --overwrite olmadan dokunmaz.

Yalnız Python standart kütüphanesi kullanır (3.9+).
"""
from __future__ import annotations

import argparse
import datetime as dt
import filecmp
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = REPO / "hooks" / "settings.example.json"

DEFAULT_SKILLS = ["hafiza", "tdd-strict-tr", "find-session"]

# Hook adı -> (komutta aranan iz, kopyalanan dosya, gereken skill).
# İz hem settings.example.json'daki komutu ada bağlar hem de "zaten bağlı mı" sorusunu
# yanıtlar: aynı betiği başka tırnaklama ya da zaman aşımıyla bağlamış biri ikinci kez almaz.
HOOKS = {
    "hafiza": ("skills/hafiza/hafiza.sh", None, "hafiza"),
    "memory-sync": ("skills/memory-sync/sync.py", None, "memory-sync"),
    "codex-parallel-guard": ("hooks/codex-parallel-guard.py", "codex-parallel-guard.py", None),
    "heavy-job-warn": ("hooks/heavy-job-warn.py", "heavy-job-warn.py", None),
    "secret-guard": ("hooks/secret-guard.py", "secret-guard.py", None),
    "memory-index-guard": ("hooks/memory-index-guard.sh", "memory-index-guard.sh", None),
}

SKIP_NAMES = {"__pycache__", ".DS_Store"}
JOB_MARK = "skills/hafiza/hafiza.sh"
LAUNCHD_LABEL = "com.ajan-duzeni.hafiza"


class Vazgec(Exception):
    """Kurulumu hiçbir şey yazmadan durduran durum."""


# --- dosya kopyalama -------------------------------------------------------------

def _skipped(p: Path) -> bool:
    return p.name in SKIP_NAMES or p.suffix == ".pyc" or ".onceki-" in p.name


def repo_files(src: Path) -> list[Path]:
    if src.is_file():
        return [src]
    return sorted(p for p in src.rglob("*")
                  if p.is_file() and not any(_skipped(x) for x in [p, *p.relative_to(src).parents]))


def place(src: Path, dst: Path, overwrite: bool, dry: bool, stamp: str) -> str:
    """Tek dosya. Dönüş: kuruldu | ayni | farkli | yazildi."""
    if not dst.exists():
        if not dry:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        return "kuruldu"
    if filecmp.cmp(src, dst, shallow=False):
        return "ayni"
    if not overwrite:
        return "farkli"
    if not dry:
        shutil.copy2(dst, dst.with_name(dst.name + f".onceki-{stamp}"))
        shutil.copy2(src, dst)
    return "yazildi"


def install_tree(src: Path, dst: Path, overwrite: bool, dry: bool, stamp: str) -> dict[str, list[str]]:
    """Bir skill dizini ya da tek bir hook dosyası.

    Hep ya da hiç: tek dosyası bile farklıysa ve --overwrite yoksa hiçbir dosya yazılmaz.
    Eksikleri tamamlayıp farklıları bırakmak, yarısı senin yarısı deponun olan bir skill üretirdi.
    """
    pairs = [(f, dst if src.is_file() else dst / f.relative_to(src)) for f in repo_files(src)]
    differs = [t for f, t in pairs if t.exists() and not filecmp.cmp(f, t, shallow=False)]
    out: dict[str, list[str]] = {"kuruldu": [], "ayni": [], "farkli": [], "yazildi": [], "bekleyen": []}
    if differs and not overwrite:
        out["farkli"] = [str(t) for t in differs]
        out["bekleyen"] = [str(t) for f, t in pairs if not t.exists()]
        out["ayni"] = [str(t) for f, t in pairs if t.exists() and t not in differs]
        return out
    for f, target in pairs:
        out[place(f, target, overwrite, dry, stamp)].append(str(target))
    return out


# --- settings.json ---------------------------------------------------------------

def hook_name(command: str) -> str | None:
    for name, (mark, _, _) in HOOKS.items():
        if mark in command:
            return name
    return None


def wanted_hooks(selected: set[str]) -> dict[str, list[dict]]:
    """settings.example.json'dan yalnız seçilen hook'ları taşıyan bloklar."""
    example = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    out: dict[str, list[dict]] = {}
    for event, groups in example["hooks"].items():
        for g in groups:
            keep = [h for h in g["hooks"] if hook_name(h["command"]) in selected]
            if keep:
                block = {"matcher": g["matcher"]} if g.get("matcher") else {}
                block["hooks"] = keep
                out.setdefault(event, []).append(block)
    return out


def load_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise Vazgec(f"{path} geçerli JSON değil ({e}); elle düzeltmeden hiçbir şey yazılmadı")
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise Vazgec(f"{path} beklenen biçimde değil (nesne ve içinde 'hooks' nesnesi); hiçbir şey yazılmadı")
    for event, groups in data.get("hooks", {}).items():
        if not isinstance(groups, list) or not all(isinstance(g, dict) for g in groups):
            raise Vazgec(f"{path}: hooks.{event} bir blok listesi değil; hiçbir şey yazılmadı")
    return data


def merge_hooks(settings: dict, wanted: dict[str, list[dict]]) -> list[str]:
    """Eksik hook'ları ekler, var olana dokunmaz. Dönüş: eklenen hook adları."""
    added = []
    hooks = settings.setdefault("hooks", {})
    for event, groups in wanted.items():
        current = hooks.setdefault(event, [])
        for g in groups:
            for h in g["hooks"]:
                name = hook_name(h["command"])
                mark = HOOKS[name][0]
                wired = any(mark in str(eh.get("command", ""))
                            for eg in current for eh in eg.get("hooks", []) if isinstance(eh, dict))
                if wired:
                    continue
                target = next((eg for eg in current if eg.get("matcher") == g.get("matcher")
                               and isinstance(eg.get("hooks"), list)), None)
                if target is None:
                    target = {"matcher": g["matcher"]} if g.get("matcher") else {}
                    target["hooks"] = []
                    current.append(target)
                target["hooks"].append(dict(h))
                added.append(name)
    if not hooks:
        settings.pop("hooks")
    return added


def write_atomic(path: Path, text: str) -> None:
    # settings.json bir dotfiles deposuna bağ olabilir: bağın yerine düz dosya koymak
    # kullanıcının düzenini bozar; asıl dosya yazılır, bağ yerinde kalır.
    if path.is_symlink():
        path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".yaziliyor-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        if path.exists():
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


# --- gece işi --------------------------------------------------------------------

def job_path(home: Path) -> str:
    """Gece işinin PATH'i: claude ve python3 kurulum anında nerede duruyorsa orası."""
    dirs = []
    for tool in ("claude", "python3"):
        found = shutil.which(tool)
        if found:
            dirs.append(str(Path(found).parent))
    dirs += [str(home / ".local" / "bin"), "/usr/local/bin", "/usr/bin", "/bin"]
    seen, out = set(), []
    for d in dirs:
        if d not in seen:
            seen.add(d)
            out.append(d)
    return ":".join(out)


def cron_line(home: Path, hour: int, minute: int, path: str) -> str:
    return (f"{minute} {hour} * * * PATH={path} {home}/.claude/skills/hafiza/hafiza.sh all "
            f">> {home}/.claude/hafiza/log/cron.log 2>&1")


def crontab_with(existing: str, line: str, overwrite: bool = False) -> tuple[str, str]:
    """Gece işi satırını crontab metnine yerleştirir. Dönüş: (yeni metin, durum).

    Durum: eklendi | ayni | farkli (sendeki satır başka, dokunulmadı) | degisti (--overwrite).
    Yorum satırındaki eski kayıt sayılmaz.
    """
    lines = existing.splitlines()
    for i, ln in enumerate(lines):
        if JOB_MARK in ln and " all" in ln and not ln.lstrip().startswith("#"):
            if ln.strip() == line:
                return existing, "ayni"
            if not overwrite:
                return existing, "farkli"
            lines[i] = line
            return "\n".join(lines) + "\n", "degisti"
    body = existing if existing.endswith("\n") or not existing else existing + "\n"
    return body + "# ajan-duzeni hafiza: günlük + vadesi gelen haftalık ve aylık özet\n" + line + "\n", "eklendi"


def plist_bytes(home: Path, hour: int, minute: int, path: str) -> bytes:
    cmd = (f'exec "{home}/.claude/skills/hafiza/hafiza.sh" all '
           f'>> "{home}/.claude/hafiza/log/cron.log" 2>&1')
    return plistlib.dumps({
        "Label": LAUNCHD_LABEL,
        "ProgramArguments": ["/bin/bash", "-c", cmd],
        "EnvironmentVariables": {"PATH": path},
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
    })


def other_launchd_job(agents: Path) -> Path | None:
    """Aynı işi başka adla koşan bir launchd kaydı var mı?"""
    if not agents.is_dir():
        return None
    for p in sorted(agents.glob("*.plist")):
        if p.name == LAUNCHD_LABEL + ".plist":
            continue
        try:
            if JOB_MARK.encode() in p.read_bytes():
                return p
        except OSError:
            continue
    return None


DIFFERS = ("gece işi kurulu ama sendeki kayıt kur.sh'ın yazacağından farklı ({where}): saat, PATH ya da ortam "
           "değişkenleri elle değiştirilmiş olabilir; dokunulmadı. --overwrite yeniden yazar, eskisi saklanır")


def schedule_launchd(home: Path, hour: int, minute: int, dry: bool, overwrite: bool, stamp: str) -> str:
    agents = home / "Library" / "LaunchAgents"
    other = other_launchd_job(agents)
    if other:
        return f"gece işi zaten kurulu ({other}); dokunulmadı"
    plist = agents / (LAUNCHD_LABEL + ".plist")
    want = plist_bytes(home, hour, minute, job_path(home))
    domain = f"gui/{os.getuid()}"
    loaded = subprocess.run(["launchctl", "print", f"{domain}/{LAUNCHD_LABEL}"],
                            capture_output=True).returncode == 0
    when = f"her gün {hour:02d}:{minute:02d}"
    if plist.exists():
        same = plist.read_bytes() == want
        if same and loaded:
            return f"gece işi zaten kurulu ({plist}); dokunulmadı"
        if not same and not overwrite:
            # HAFIZA_* ayarları macOS'ta yalnız bu dosyada yaşar; sormadan yeniden yazmak onları siler.
            return DIFFERS.format(where=plist)
        if dry:
            return f"gece işi {'yeniden yazılacak' if not same else 'yüklenecek'}: {plist} ({when})"
        if not same:
            keep = plist.with_name(plist.name + f".onceki-{stamp}")
            shutil.copy2(plist, keep)
            os.chmod(keep, 0o600)  # elle eklenmiş ortam değişkenleri taşıyabilir
    elif dry:
        return f"gece işi kurulacak: {plist} ({when})"
    agents.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(want)
    if loaded:
        subprocess.run(["launchctl", "bootout", f"{domain}/{LAUNCHD_LABEL}"], capture_output=True)
    res = subprocess.run(["launchctl", "bootstrap", domain, str(plist)], capture_output=True, text=True)
    if res.returncode != 0:
        raise Vazgec(f"launchctl bootstrap başarısız: {res.stderr.strip()[:300]}")
    return f"gece işi kuruldu: {plist} ({when}; uykuda kaçan koşu uyanınca yapılır)"


def schedule_cron(home: Path, hour: int, minute: int, dry: bool, overwrite: bool, stamp: str) -> str:
    line = cron_line(home, hour, minute, job_path(home))
    if not shutil.which("crontab"):
        return "crontab yok; gece işi kurulmadı. Satır: " + line
    res = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    existing = res.stdout if res.returncode == 0 else ""
    new, state = crontab_with(existing, line, overwrite)
    when = f"her gün {hour:02d}:{minute:02d}"
    if state == "ayni":
        return "gece işi zaten kurulu (crontab); dokunulmadı"
    if state == "farkli":
        return DIFFERS.format(where="crontab")
    if dry:
        return f"gece işi {'kurulacak' if state == 'eklendi' else 'yeniden yazılacak'}: crontab satırı ({when})"
    if state == "degisti":
        # crontab başka işlerin satırlarını da taşır (ortam değişkeninde jeton olabilir);
        # yedeği yalnız sahibi okuyabilmeli, crontab'ın kendisi gibi.
        keep = home / ".claude" / "hafiza" / f"crontab.onceki-{stamp}"
        keep.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(keep, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(existing)
    put = subprocess.run(["crontab", "-"], input=new, text=True, capture_output=True)
    if put.returncode != 0:
        raise Vazgec(f"crontab yazılamadı: {put.stderr.strip()[:300]}")
    return f"gece işi kuruldu: crontab satırı ({when})"


def schedule(home: Path, hour: int, minute: int, dry: bool, overwrite: bool, stamp: str) -> str:
    if sys.platform == "darwin":
        return schedule_launchd(home, hour, minute, dry, overwrite, stamp)
    if sys.platform.startswith("linux"):
        return schedule_cron(home, hour, minute, dry, overwrite, stamp)
    return "bu işletim sisteminde gece işi elle kurulur: " + cron_line(home, hour, minute, job_path(home))


# --- ana akış --------------------------------------------------------------------

def pick(value: str, known: list[str], default: list[str], what: str) -> list[str]:
    if value == "all":
        return list(known)
    if value == "none":
        return []
    if value == "default":
        return list(default)
    names = [x.strip() for x in value.split(",") if x.strip()]
    bad = [x for x in names if x not in known]
    if bad:
        raise Vazgec(f"bilinmeyen {what}: {', '.join(bad)} (bilinenler: {', '.join(known)})")
    return names


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="kur.sh", description=__doc__.split("\n")[0])
    ap.add_argument("--skills", default="default", help="all | none | virgüllü liste")
    ap.add_argument("--hooks", default="default", help="all | none | virgüllü liste")
    ap.add_argument("--no-schedule", action="store_true", help="gece işini kurma")
    ap.add_argument("--time", default="03:00", help="gece işinin saati (SS:DD, varsayılan 03:00)")
    ap.add_argument("--overwrite", action="store_true", help="farklı duran dosyanın üzerine yaz (eskisi saklanır)")
    ap.add_argument("--dry-run", action="store_true", help="hiçbir şey yazma")
    a = ap.parse_args(argv)

    home = Path.home()
    claude = home / ".claude"
    dry = a.dry_run
    stamp = dt.datetime.now().strftime("%Y%m%d%H%M%S")
    try:
        all_skills = sorted(p.name for p in (REPO / "skills").iterdir() if p.is_dir())
        skills = pick(a.skills, all_skills, DEFAULT_SKILLS, "skill")
        hooks = pick(a.hooks, list(HOOKS), list(HOOKS), "hook")
        named = a.hooks not in ("default", "all")
        try:
            hour, minute = (int(x) for x in a.time.split(":"))
            if not (0 <= hour < 24 and 0 <= minute < 60):
                raise ValueError
        except ValueError:
            raise Vazgec(f"--time SS:DD biçiminde olmalı: {a.time!r}")
        # Skill'i kurulmayan (ve kurulu da olmayan) bir hook bağlanmaz: olmayan betiği çağırırdı.
        for h in list(hooks):
            need = HOOKS[h][2]
            if need and need not in skills and not (claude / "skills" / need).is_dir():
                if named:
                    print(f"  atlandı  hook {h}: {need} skill'i kurulu değil (--skills ile ekle)")
                hooks.remove(h)

        settings_path = claude / "settings.json"
        settings = load_settings(settings_path)  # bozuksa burada, hiçbir şey yazılmadan durur

        print(f"ajan-duzeni kurulumu -> {claude}" + (" (kuru koşu)" if dry else ""))
        differing: list[str] = []
        foreign: set[str] = set()
        for s in skills:
            r = install_tree(REPO / "skills" / s, claude / "skills" / s, a.overwrite, dry, stamp)
            differing += r["farkli"]
            if r["farkli"]:
                foreign.add(s)
                print(f"  skill {s}: sende farklı bir sürümü var ({len(r['farkli'])} dosya farklı, "
                      f"{len(r['bekleyen'])} dosya eksik); hiçbir dosyasına dokunulmadı")
            else:
                print(f"  skill {s}: {len(r['kuruldu'])} yeni, {len(r['ayni'])} aynı, "
                      f"{len(r['yazildi'])} üzerine yazıldı")
        # Sende farklı sürümü duran bir skill'in hook'u bağlanmaz: o sürüm bu komutu tanımayabilir.
        for h in [h for h in hooks if HOOKS[h][2] in foreign]:
            print(f"  atlandı  hook {h}: {HOOKS[h][2]} skill'inin sende farklı bir sürümü var")
            hooks.remove(h)
        for h in hooks:
            fname = HOOKS[h][1]
            if not fname:
                continue
            r = install_tree(REPO / "hooks" / fname, claude / "hooks" / fname, a.overwrite, dry, stamp)
            differing += r["farkli"]
            state = next(k for k in ("kuruldu", "ayni", "yazildi", "farkli") if r[k])
            print(f"  hook dosyası {fname}: " + {"kuruldu": "yeni", "ayni": "aynı", "yazildi": "üzerine yazıldı",
                                               "farkli": "farklı (dokunulmadı)"}[state])
        for f in differing:
            print(f"  FARKLI   {f}: sendeki sürüm depodakinden farklı; --overwrite ile yazılır (eskisi saklanır)")

        added = merge_hooks(settings, wanted_hooks(set(hooks)))
        if added:
            if not dry:
                if settings_path.exists():
                    shutil.copy2(settings_path, settings_path.with_name(f"settings.json.bak-ajan-duzeni-{stamp}"))
                write_atomic(settings_path, json.dumps(settings, ensure_ascii=False, indent=2) + "\n")
            print(f"  settings.json: eklendi: {', '.join(added)}"
                  + ("" if dry or not settings_path.exists() else f" (yedek: settings.json.bak-ajan-duzeni-{stamp})"))
        else:
            print("  settings.json: eklenecek hook yok; dokunulmadı")

        hafiza_ready = "hafiza" in skills or (claude / "skills" / "hafiza").is_dir()
        if a.no_schedule or not hafiza_ready:
            print("  gece işi: kurulmadı" + ("" if a.no_schedule else " (hafiza skill'i yok)"))
        else:
            if not dry:
                (claude / "hafiza" / "log").mkdir(parents=True, exist_ok=True)
            print("  " + schedule(home, hour, minute, dry, a.overwrite, stamp))

        if hafiza_ready and not shutil.which("claude"):
            print("  UYARI    claude PATH'te yok: hafıza özetleri yazılamaz, gece işi her koşuda hata kaydeder.")
        if "memory-index-guard" in hooks and not shutil.which("jq"):
            print("  UYARI    jq PATH'te yok: memory-index-guard uyarı vermeden susar.")
        if "heavy-job-warn" in hooks:
            print("  not      heavy-job-warn, HEAVY_WARN_HOSTS verilene kadar susar "
                  "(ortam değişkenleri: hooks/settings.example.json içindeki env bloğu).")
        if hafiza_ready and not dry:
            print("  sonraki  ~/.claude/skills/hafiza/hafiza.sh status")
        return 0
    except Vazgec as e:
        print(f"kur: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
