#!/usr/bin/env python3
"""memory-sync: bir hafıza dizinini iki makine arasında iki yönlü eşitler.

Claude Code'un otomatik hafızası (~/.claude/projects/<proje>/memory) makineye
bağlıdır; iki makinede iki ayrı hesapla çalışıyorsan notları senin yerine kimse
eşitlemez. Bu betik dosya başına üç yollu karar verir; "ortak sürüm" son başarılı
eşitlemedeki hâldir:

  yalnız bir tarafta değişti ya da yeni   öteki tarafa kopyalanır
  bir tarafta silindi                     öteki tarafta da silinir, orada değişmediyse
  iki tarafta da değişti                  `git merge-file` ile birleştirilir; indeks
                                          dosyalarında çakışan satırların ikisi de kalır,
                                          konu notunda gerçek çakışma varsa iki taraf da
                                          olduğu gibi bırakılır ve bildirilir

İki tarafın da yedeği alınmadan hiçbir şey yazılmaz. Tek bir makineyi anlatan
dosyalar (nokta ile başlayanlar ve ayardaki `makineye_ozel` listesi) yolculuk etmez.
Bağlar da etmez (sembolik ya da sabit): bağ izlenirse gösterdiği dosya (bir anahtar,
bir ayar dosyası) not diye öteki makineye gider ya da gelen notla ezilir.
Betik yalnız bir makinede koşar: ötekine SSH ile ulaşabilen makinede.

  sync.py init --name AD --local DİZİN --remote MAKİNE --remote-dir DİZİN
  sync.py [--name AD] [--dry-run]     eşitle (ad verilmezse bütün eşleşmeler)
  sync.py status [--name AD]          son koşu ve karar bekleyenler
  sync.py hook                        SessionStart hook çıktısı

Yalnız Python standart kütüphanesi (3.9+); rsync, ssh ve git ister.
"""
from __future__ import annotations

import argparse
import datetime
import fcntl
import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.+-]*\.md$")
PAIR_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
HOST_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@:-]*$")
DIR_RE = re.compile(r"^[A-Za-z0-9_./~+-]+$")
LABEL_RE = re.compile(r"^[^\s/]{1,30}$")
KEEP_BACKUPS = 30
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15"]
RSYNC_SSH = " ".join(SSH)

DEFAULTS = {
    "yerel_ad": "yerel",
    "uzak_ad": "uzak",
    "makineye_ozel": ["machine-context.md"],
    "indeksler": ["MEMORY.md", "LEGEND.md", "index-*.md"],
    "uyari_gun": 3,
}


class Hata(Exception):
    pass


class Ulasilamadi(Hata):
    """Öteki makineye ulaşılamadı; günlerce sürmedikçe haber vermeye değmez."""


def root() -> Path:
    return Path(os.environ.get("MEMORY_SYNC_HOME") or Path.home() / ".claude" / "memory-sync").expanduser()


class Cift:
    """Bir eşleşme: bir yerel dizin, bir uzak dizin ve aralarındaki eşitleme durumu."""

    def __init__(self, name: str, cfg: dict | None = None):
        if not PAIR_RE.match(name):
            raise Hata(f"eşleşme adı harf, rakam, nokta, tire ve alt çizgiden oluşmalı: {name!r}")
        self.name = name
        self.dir = root() / name
        if cfg is None:
            try:
                cfg = json.loads((self.dir / "ayar.json").read_text(encoding="utf-8"))
            except FileNotFoundError:
                raise Hata(f"'{name}' eşleşmesi kurulmamış; önce: sync.py init --name {name} ...")
            except ValueError as e:
                raise Hata(f"{self.dir / 'ayar.json'} okunamadı: {e}")
        self.cfg = {**DEFAULTS, **cfg}
        self.local = Path(self.cfg["yerel_dizin"]).expanduser()
        self.remote = self.cfg.get("uzak") or ""
        self.remote_dir = self.cfg["uzak_dizin"]
        if self.remote:
            if not HOST_RE.match(self.remote):
                raise Hata(f"uzak makine adı beklenen biçimde değil: {self.remote!r}")
            if not DIR_RE.match(self.remote_dir):
                raise Hata(f"uzak dizin yalnız harf, rakam ve . _ / ~ + - taşıyabilir: {self.remote_dir!r}")
            # Uzak dizin öteki makinenin ev dizinine göredir; ~/ öneki tırnaklanınca açılmaz.
            self.remote_dir = re.sub(r"^~/", "", self.remote_dir)
        self.l_label = self.cfg["yerel_ad"]
        self.r_label = self.cfg["uzak_ad"]
        for label in (self.l_label, self.r_label):
            if not LABEL_RE.match(str(label)):
                raise Hata(f"taraf adı 1-30 karakter olmalı, boşluk ve / taşıyamaz: {label!r}")
        self.base = self.dir / "ortak"
        self.mirror = self.dir / "uzak"
        self.backups = self.dir / "yedekler"
        self.attention = self.dir / "DIKKAT.md"
        self.last_ok = self.dir / "son-basari"
        self.logfile = self.dir / "esitleme.log"

    # --- hangi dosya yolculuk eder --------------------------------------------

    def travels(self, name: str) -> bool:
        return bool(NAME_RE.match(name)) and name not in self.cfg["makineye_ozel"]

    def is_index(self, name: str) -> bool:
        return any(fnmatch.fnmatchcase(name, pat) for pat in self.cfg["indeksler"])

    def listing(self, d: Path) -> set[str]:
        if not d.is_dir():
            return set()
        return {f.name for f in d.iterdir() if regular(f) and self.travels(f.name)}

    def links(self, d: Path) -> set[str]:
        """Yolculuk edecek bir ad taşıyan ama bağ olan girdiler (sembolik ya da sabit)."""
        if not d.is_dir():
            return set()
        out = set()
        for f in d.iterdir():
            if not self.travels(f.name):
                continue
            try:
                st = os.lstat(f)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode) or (stat.S_ISREG(st.st_mode) and st.st_nlink > 1):
                out.add(f.name)
        return out

    def digests(self, d: Path) -> dict[str, str]:
        return {n: hashlib.sha256(read_regular(d / n)[0]).hexdigest() for n in self.listing(d)}

    # --- öteki makine ---------------------------------------------------------

    def remote_path(self) -> str:
        # Boş `uzak`, "bu makinede bir dizin" demektir; testler bunu kullanır.
        return f"{self.remote}:{self.remote_dir}/" if self.remote else self.remote_dir.rstrip("/") + "/"

    def pull(self, dest: Path) -> None:
        dest.mkdir(parents=True, exist_ok=True)
        # -a değil -rpt: sembolik bağ, aygıt ve özel dosya gelmez. Öteki makinedeki bir bağ bu makinede
        # bambaşka bir dosyayı gösterir; içeriği okunursa o dosya nota dönüşür.
        res = subprocess.run(["rsync", "-rpt", "--delete", "-e", RSYNC_SSH, self.remote_path(), str(dest) + "/"],
                             capture_output=True)
        if res.returncode != 0:
            raise Ulasilamadi(f"{self.r_label} okunamadı: {res.stderr.decode(errors='replace').strip()[:300]}")
        for f in dest.iterdir():
            if f.is_symlink():
                f.unlink()

    def delete_command(self, names: list[str]) -> list[str]:
        for n in names:
            if not NAME_RE.match(n):
                raise Hata(f"uzakta silinmesi istenen ad beklenen biçimde değil: {n!r}")
        script = "cd -- " + shlex.quote(self.remote_dir) + " && rm -f -- " + " ".join(shlex.quote(n) for n in names)
        return SSH + [self.remote, script]

    def push(self, outbox: Path, names: list[str], deletions: list[str]) -> None:
        if names:
            listfile = outbox / ".dosyalar"
            listfile.write_text("\n".join(names) + "\n")
            subprocess.run(["rsync", "-pt", "--files-from", str(listfile), "-e", RSYNC_SSH,
                            str(outbox) + "/", self.remote_path()], check=True, capture_output=True)
        if deletions:
            if self.remote:
                subprocess.run(self.delete_command(deletions), check=True, capture_output=True)
            else:
                for n in deletions:
                    if not NAME_RE.match(n):
                        raise Hata(f"silinmesi istenen ad beklenen biçimde değil: {n!r}")
                    (Path(self.remote_dir) / n).unlink()

    # --- yedek, günlük, uyarı -------------------------------------------------

    def backup(self, src: Path, label: str) -> None:
        self.backups.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        with tarfile.open(self.backups / f"{stamp}-{label}.tgz", "w:gz") as tar:
            tar.add(src, arcname=".")
        kept = sorted(f for f in self.backups.iterdir() if f.name.endswith(".tgz") and not f.name.startswith("elle-"))
        for f in kept[: max(0, len(kept) - KEEP_BACKUPS * 2)]:
            f.unlink()

    def log(self, msg: str) -> None:
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(self.logfile, "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {msg}\n")
        print(f"[{self.name}] {msg}")

    def write_attention(self, lines: list[str]) -> None:
        if lines:
            self.attention.write_text("\n".join(lines) + "\n", encoding="utf-8")
        elif self.attention.exists():
            self.attention.unlink()


def _plain(st: os.stat_result) -> bool:
    # Tek adı olan sıradan dosya. Sabit bağ da sayılmaz: başka bir dosyanın ikinci adıdır,
    # içeriği o dosyayla birlikte değişir ve her eşitlemede yeniden karşıya gider.
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1


def regular(p: Path) -> bool:
    """Gerçek, tek adlı bir dosya mı? Sembolik ve sabit bağ sayılmaz."""
    try:
        return _plain(os.lstat(p))
    except OSError:
        return False


def read_regular(p: Path) -> tuple[bytes, os.stat_result]:
    """Bağ izlemeden açar ve AÇILAN dosyayı denetler; denetimle okuma arasında araya girilemez."""
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as e:
        raise Hata(f"sıradan bir dosya değil (bağ olabilir), okunmadı: {p}") from e
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not _plain(st):
            raise Hata(f"sıradan bir dosya değil (bağ olabilir), okunmadı: {p}")
        return fh.read(), st


def copy_regular(src: Path, dst: Path) -> None:
    """Kopyalar; bağın içinden ne okur ne yazar.

    Kaynak bağsa içeriği başka bir dosyanındır; okunmaz. Hedefe yerinde yazılmaz:
    içerik aynı dizinde geçici bir dosyaya yazılır ve adın üzerine taşınır. Hedef o
    arada bir bağa çevrilmiş olsa bile taşıma bağı değiştirir, gösterdiği dosyaya
    dokunmaz; yarıda kesilen bir koşu da yarım not bırakmaz.
    """
    data, st = read_regular(src)
    if dst.is_symlink():
        raise Hata(f"hedef bir sembolik bağ, üzerine yazılmadı: {dst}")
    fd, tmp = tempfile.mkstemp(prefix=".yaziliyor-", dir=dst.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, stat.S_IMODE(st.st_mode))
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.replace(tmp, dst)
        tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def pairs() -> list[str]:
    r = root()
    return sorted(p.name for p in r.iterdir() if (p / "ayar.json").is_file()) if r.is_dir() else []


# --- birleştirme -------------------------------------------------------------------

MODIFIED_RE = re.compile(r"^(\s*modified:[ \t]*)(\S.*)$", re.M)
PLACEHOLDER = "__memory_sync_modified__"


def without_stamp(path: Path | None, work: Path, tag: str) -> tuple[Path, str | None]:
    """Dosyanın, baştaki `modified:` değeri boşaltılmış kopyası. Dönüş: (kopya, değer).

    O satır her düzenlemede kendi tarafında değişir; yerinde bırakılırsa ilgisiz iki
    düzenlemeyi çakışmaya çevirir (indeks dosyasında da iki satır birden kalır).
    `path` None ise boş bir ortak sürüm üretir.
    """
    text = read_regular(path)[0].decode("utf-8", errors="surrogateescape") if path else ""
    value = None
    head = text[:2000]
    m = MODIFIED_RE.search(head) if head.startswith("---") else None
    if m:
        value = m.group(2)
        text = text[: m.start(2)] + PLACEHOLDER + text[m.end(2):]
    copy = work / f".{tag}"
    copy.write_text(text, encoding="utf-8", errors="surrogateescape")
    return copy, value


def merge(c: Cift, name: str, local: Path, base: Path | None, remote: Path, out: Path) -> bool:
    """`out`a üç yollu birleştirme. Sonuç kullanılabilirse True döner."""
    l, lv = without_stamp(local, out.parent, "y")
    b, _ = without_stamp(base, out.parent, "o")
    r, rv = without_stamp(remote, out.parent, "u")
    cmd = ["git", "merge-file", "-p", "-L", c.l_label, "-L", "ortak", "-L", c.r_label]
    if c.is_index(name):
        cmd.append("--union")
    res = subprocess.run(cmd + [str(l), str(b), str(r)], capture_output=True)
    if res.returncode < 0 or res.returncode > 127:
        raise Hata(f"git merge-file {name} üzerinde başarısız: {res.stderr.decode(errors='replace')}")
    stamp = max(v for v in (lv, rv, "") if v is not None)
    out.write_bytes(res.stdout.replace(PLACEHOLDER.encode(), stamp.encode()))
    return res.returncode == 0 or c.is_index(name)


def plan(c: Cift, local: dict, base: dict, remote: dict, work: Path) -> dict[str, list[str]]:
    """Dosya başına karar."""
    p: dict[str, list[str]] = {k: [] for k in
                               ("to_local", "to_remote", "del_local", "del_remote", "merged", "conflicts", "settled")}
    for name in sorted(set(local) | set(base) | set(remote)):
        l, b, r = local.get(name), base.get(name), remote.get(name)
        if l == r:
            # İki taraf zaten aynı (aynı düzenleme iki kez, ya da yarıda kalmış bir koşu): yalnız ortak sürüm bayat.
            if b != l:
                p["settled"].append(name)
        elif b is None:
            if l is None:
                p["to_local"].append(name)
            elif r is None:
                p["to_remote"].append(name)
            else:
                # İki tarafta bağımsız doğmuş: boş bir ortak sürüme karşı birleştir.
                ok = merge(c, name, c.local / name, None, c.mirror / name, work / name)
                p["merged" if ok else "conflicts"].append(name)
        elif l is None:
            p["del_remote" if r == b else "conflicts"].append(name)
        elif r is None:
            p["del_local" if l == b else "conflicts"].append(name)
        elif l == b:
            p["to_local"].append(name)
        elif r == b:
            p["to_remote"].append(name)
        else:
            ok = merge(c, name, c.local / name, c.base / name, c.mirror / name, work / name)
            p["merged" if ok else "conflicts"].append(name)
    return p


def lost(side: int, base: int) -> bool:
    """Notlarının çoğunu yitirmiş bir taraf, silme isteği değil bozuk bir taraftır."""
    return (base > 0 and side == 0) or (base >= 4 and side * 2 < base)


# --- komutlar ----------------------------------------------------------------------

def summary_line(c: Cift, p: dict[str, list[str]]) -> str:
    return (f"{c.r_label}->{c.l_label} {len(p['to_local'])}, {c.l_label}->{c.r_label} {len(p['to_remote'])}, "
            f"birleşen {len(p['merged'])}, {c.l_label} tarafında silinen {len(p['del_local'])}, "
            f"{c.r_label} tarafında silinen {len(p['del_remote'])}, çakışma {len(p['conflicts'])}")


def sync(c: Cift, dry: bool) -> int:
    if not c.base.is_dir():
        raise Hata(f"ortak sürüm yok ({c.base}); önce: sync.py init --name {c.name} ...")
    if not c.local.is_dir():
        raise Hata(f"yerel hafıza dizini yok: {c.local}")

    c.pull(c.mirror)
    local, base, remote = c.digests(c.local), c.digests(c.base), c.digests(c.mirror)
    # Bu makinede bağ olan bir ad (sembolik ya da sabit) hiçbir yönde işlenmez: okumak başka
    # bir dosyayı öteki makineye taşır, yazmak bağın gösterdiği dosyayı ezer.
    linked = sorted(c.links(c.local))
    for n in linked:
        for side in (local, base, remote):
            side.pop(n, None)
    for label, side in ((c.l_label, local), (c.r_label, remote)):
        if lost(len(side), len(base)):
            raise Hata(f"{label} tarafında {len(side)} not var, son eşitlemede {len(base)} vardı; "
                       "eşitlenmedi (silmek istediysen önce öteki tarafta da sil ya da yeniden `init` et)")

    work = Path(tempfile.mkdtemp(prefix="memory-sync-"))
    try:
        p = plan(c, local, base, remote, work)
        summary = summary_line(c, p)
        if dry:
            print(f"[{c.name}] [kuru koşu] {summary}")
            for label, key in ((f"{c.r_label}->{c.l_label}", "to_local"), (f"{c.l_label}->{c.r_label}", "to_remote"),
                               ("birleşen", "merged"), (f"{c.l_label} tarafında silinecek", "del_local"),
                               (f"{c.r_label} tarafında silinecek", "del_remote"), ("ÇAKIŞMA", "conflicts")):
                for n in p[key]:
                    print(f"  {label}: {n}")
            for n in linked:
                print(f"  BAĞ (eşitlenmez): {n}")
            return 0

        if any(p[k] for k in ("to_local", "to_remote", "del_local", "del_remote", "merged")):
            c.backup(c.local, c.l_label)
            c.backup(c.mirror, c.r_label)

            # Öteki taraf hâlâ plan yaptığımız hâlinde olmalı.
            check = work / ".yeniden"
            c.pull(check)
            if c.digests(check) != remote:
                raise Hata(f"{c.r_label} eşitleme sırasında değişti; hiçbir şey yazılmadı, yeniden koş")

            outbox = work / ".giden"
            outbox.mkdir()
            for n in p["to_remote"]:
                copy_regular(c.local / n, outbox / n)
            for n in p["merged"]:
                copy_regular(work / n, outbox / n)
            c.push(outbox, p["to_remote"] + p["merged"], p["del_remote"])

            for n in p["to_local"]:
                copy_regular(c.mirror / n, c.local / n)
            for n in p["merged"]:
                copy_regular(work / n, c.local / n)
            for n in p["del_local"]:
                (c.local / n).unlink()

        # Yeni ortak sürüm: iki tarafın artık üzerinde anlaştığı hâl. Çakışan dosyanın ortak sürümü eskisi kalır.
        for key in ("to_local", "to_remote", "merged", "settled", "del_local", "del_remote"):
            for n in p[key]:
                src, dst = c.local / n, c.base / n
                if regular(src):
                    copy_regular(src, dst)
                elif dst.exists():
                    dst.unlink()

        attention = []
        if p["conflicts"]:
            attention.append(f"Hafıza eşitlemesi ({c.l_label} <-> {c.r_label}): iki tarafta da değişen ve "
                             "birleştirilemeyen notlar var, iki taraf da olduğu gibi bırakıldı:")
            attention += [f"- {n}" for n in p["conflicts"]]
            attention.append(f"{c.r_label} kopyası: {c.mirror}/<dosya>, son ortak sürüm: {c.base}/<dosya>. "
                             "Düzeltince `sync.py` yeniden koş.")
        if linked:
            attention.append(f"Hafıza eşitlemesi ({c.l_label} <-> {c.r_label}): {c.local} içinde bağ olan notlar "
                             "(sembolik ya da sabit) eşitlenmedi; bağın gösterdiği dosya okunmaz, üzerine yazılmaz:")
            attention += [f"- {n}" for n in linked]
        c.write_attention(attention)
        c.last_ok.touch()
        c.log(summary + (f", bağ {len(linked)}" if linked else ""))
        return 1 if p["conflicts"] or linked else 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_pair(name: str, dry: bool) -> int:
    try:
        c = Cift(name)
    except Hata as exc:
        print(f"[{name}] {exc}", file=sys.stderr)
        return 3
    c.dir.mkdir(parents=True, exist_ok=True)
    lock = open(c.dir / ".kilit", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print(f"[{name}] başka bir eşitleme koşuyor")
        return 0
    try:
        return sync(c, dry)
    except Ulasilamadi as exc:
        # Dizüstü çoğu zaman çevrimdışıdır. Oturum uyarısı ancak bu günlerce sürerse konuşur.
        print(f"[{name}] {exc}") if dry else c.log(str(exc))
        return 4
    except (Hata, subprocess.CalledProcessError, OSError) as exc:
        msg = f"Hafıza eşitlemesi ({c.l_label} <-> {c.r_label}) başarısız: {exc}"
        if dry:
            print(f"[{name}] {msg}")
        else:
            c.write_attention([msg])
            c.log(msg)
        return 3


def cmd_sync(a) -> int:
    names = [a.name] if a.name else pairs()
    if not names:
        print("kurulmuş eşleşme yok; önce: sync.py init --name AD --local DİZİN --remote MAKİNE --remote-dir DİZİN",
              file=sys.stderr)
        return 2
    return max(run_pair(n, a.dry_run) for n in names)


def cmd_init(a) -> int:
    cfg = {"yerel_dizin": a.local, "uzak": a.remote or "", "uzak_dizin": a.remote_dir,
           "yerel_ad": a.local_label, "uzak_ad": a.remote_label}
    if a.machine_local is not None:
        cfg["makineye_ozel"] = [x.strip() for x in a.machine_local.split(",") if x.strip()]
    try:
        c = Cift(a.name, cfg)
        if c.l_label == c.r_label:
            raise Hata("iki tarafın adı aynı olamaz (--local-label, --remote-label)")
        if (c.dir / "ayar.json").exists() and not a.force:
            raise Hata(f"'{a.name}' zaten kurulu ({c.dir}); yeniden kurmak için --force (ortak sürüm baştan hesaplanır)")
        if not c.local.is_dir():
            raise Hata(f"yerel hafıza dizini yok: {c.local}")
        c.dir.mkdir(parents=True, exist_ok=True)
        c.pull(c.mirror)
    except Hata as exc:
        print(f"init: {exc}", file=sys.stderr)
        return 3
    local, remote = c.digests(c.local), c.digests(c.mirror)
    same = sorted(n for n in local if remote.get(n) == local[n])
    only_l = sorted(set(local) - set(remote))
    only_r = sorted(set(remote) - set(local))
    differ = sorted(n for n in local if n in remote and remote[n] != local[n])
    # Ortak sürüm yalnız iki tarafta bayt bayt aynı olan dosyalardır: geri kalanı ilk eşitleme
    # "yeni" ya da "iki tarafta bağımsız doğmuş" diye görür ve hiçbir tarafı ezmez.
    if c.base.exists():
        shutil.rmtree(c.base)
    c.base.mkdir(parents=True)
    for n in same:
        copy_regular(c.local / n, c.base / n)
    (c.dir / "ayar.json").write_text(json.dumps(c.cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"'{a.name}' kuruldu: {c.dir}")
    print(f"  iki tarafta aynı: {len(same)} · yalnız {c.l_label}: {len(only_l)} · yalnız {c.r_label}: {len(only_r)} · "
          f"iki tarafta farklı: {len(differ)}")
    print("  Henüz hiçbir not kopyalanmadı ya da değiştirilmedi. İlk eşitleme tek taraftaki notları öteki tarafa")
    print("  kopyalar; iki tarafta farklı olanları birleştirmeyi dener, birleşmeyeni olduğu gibi bırakıp bildirir.")
    print(f"  Önce bak:  sync.py --name {a.name} --dry-run")
    return 0


def cmd_status(a) -> int:
    names = [a.name] if a.name else pairs()
    if not names:
        print("kurulmuş eşleşme yok")
        return 0
    for n in names:
        try:
            c = Cift(n)
        except Hata as exc:
            print(f"[{n}] {exc}")
            continue
        if c.last_ok.exists():
            ts = datetime.datetime.fromtimestamp(c.last_ok.stat().st_mtime)
            print(f"[{n}] {c.l_label} <-> {c.r_label} · son başarılı eşitleme: {ts:%Y-%m-%d %H:%M}")
        else:
            print(f"[{n}] {c.l_label} <-> {c.r_label} · henüz başarılı eşitleme yok")
        if c.attention.exists():
            print(c.attention.read_text(encoding="utf-8").rstrip())
    return 0


def cmd_hook(a) -> int:
    """SessionStart: bir eşleşme dikkat istiyorsa tek paragraf haber verir. Asla bloklamaz."""
    try:
        try:
            sys.stdin.read()
        except Exception:
            pass
        msgs = []
        now = datetime.datetime.now().timestamp()
        for n in pairs():
            try:
                c = Cift(n)
            except Hata:
                continue
            if not c.base.is_dir():
                continue
            if c.attention.exists() and c.attention.stat().st_size:
                text = " ".join(c.attention.read_text(encoding="utf-8").split())[:600]
                msgs.append(f"{text} Ayrıntı: sync.py status --name {n}.")
            else:
                days = int(c.cfg["uyari_gun"])
                age = now - c.last_ok.stat().st_mtime if c.last_ok.exists() else None
                if age is None or age > days * 86400:
                    msgs.append(f"Hafıza eşitlemesi ({c.l_label} <-> {c.r_label}) {days} günden uzun süredir başarıyla "
                                f"koşmadı; {c.r_label} tarafında yazılan notlar burada eksik olabilir. "
                                f"Elle: sync.py --name {n} (günlük: {c.logfile}).")
        if msgs:
            msgs.append("Kullanıcı ilgilenmiyorsa gündemi değiştirme.")
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                     "additionalContext": " ".join(msgs)}}, ensure_ascii=False))
    except Exception:
        return 0
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--status" in argv:  # eski yazım
        argv = ["status"] + [x for x in argv if x != "--status"]
    if not argv or argv[0] not in ("init", "status", "hook", "sync", "-h", "--help"):
        argv = ["sync"] + argv
    ap = argparse.ArgumentParser(prog="sync.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("sync", help="eşitle (varsayılan komut)")
    p.add_argument("--name")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_sync)
    p = sub.add_parser("init", help="bir eşleşme kur; hiçbir notu değiştirmez")
    p.add_argument("--name", required=True)
    p.add_argument("--local", required=True, help="bu makinedeki hafıza dizini")
    p.add_argument("--remote", default="", help="öteki makine (ssh adı); boşsa --remote-dir bu makinededir")
    p.add_argument("--remote-dir", required=True, help="öteki makinedeki hafıza dizini (ev dizinine göre)")
    p.add_argument("--local-label", default=DEFAULTS["yerel_ad"])
    p.add_argument("--remote-label", default=DEFAULTS["uzak_ad"])
    p.add_argument("--machine-local", help="yolculuk etmeyen dosyalar, virgülle (varsayılan: machine-context.md)")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_init)
    p = sub.add_parser("status", help="son koşu ve karar bekleyenler")
    p.add_argument("--name")
    p.set_defaults(fn=cmd_status)
    sub.add_parser("hook", help="SessionStart hook çıktısı").set_defaults(fn=cmd_hook)
    a = ap.parse_args(argv)
    missing = [t for t in ("rsync", "git", "ssh") if a.cmd in ("sync", "init") and not shutil.which(t)]
    if missing:
        print(f"sync.py: PATH'te yok: {', '.join(missing)}", file=sys.stderr)
        return 3
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
