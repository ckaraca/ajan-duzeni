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
Bağlar da etmez (sembolik ya da sabit), hangi makinede olursa olsun: bağ izlenirse
gösterdiği dosya (bir anahtar, bir ayar dosyası) not diye öteki makineye gider ya da
gelen notla ezilir. Bağ olan bir ad silinmiş de sayılmaz; olduğu gibi kalır ve bildirilir.
Betik yalnız bir makinede koşar: ötekine SSH ile ulaşabilen makinede.

  sync.py init --name AD --local DİZİN --remote MAKİNE --remote-dir DİZİN
  sync.py [--name AD] [--dry-run]     eşitle (ad verilmezse bütün eşleşmeler)
  sync.py status [--name AD]          son koşu ve karar bekleyenler
  sync.py hook                        SessionStart hook çıktısı

Yalnız Python standart kütüphanesi (3.9+); rsync, ssh ve git ister. Öteki makinede
POSIX sh, find ve sha256sum (ya da shasum) yeter.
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
import secrets
import shlex
import shutil
import signal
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
HEX_RE = re.compile(r"^[0-9a-f]{64}$")
KEEP_BACKUPS = 30
# Takılan bir aktarım kilidi sonsuza kadar tutmasın: ssh ölü bağlantıyı bir dakikada
# bırakır, rsync bir dakika veri gelmezse durur, her çağrının da toplam bir üst sınırı var.
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
       "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]
RSYNC_SSH = " ".join(SSH)
RSYNC_IO_TIMEOUT = 60
LIST_TIMEOUT = 180
TRANSFER_TIMEOUT = 900
# Öteki tarafa giden not önce bu önekli gizli adla yazılır, sonra denetimle adın üzerine taşınır.
STAGE = ".memory-sync-gelen-"
# init yarıda kalırsa bu dosya kalır; eşitleme ortak sürüme güvenmez.
INIT_MARK = ".kuruluyor"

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


class ZamanAsimi(Ulasilamadi):
    """Bir ssh ya da rsync çağrısı süresinde bitmedi ve durduruldu."""


def root() -> Path:
    return Path(os.environ.get("MEMORY_SYNC_HOME") or Path.home() / ".claude" / "memory-sync").expanduser()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run_bounded(cmd: list[str], timeout: float, data: bytes | None = None) -> subprocess.CompletedProcess:
    """Komutu süre sınırıyla koşar; süre dolarsa komutu ve açtığı her alt süreci öldürür.

    Yalnız doğrudan çocuğu öldürmek yetmez: rsync'in açtığı ssh çıktı borusunu tutar ve
    bekleme hiç bitmez. Komut kendi süreç grubunda başlar, grup bütünüyle durdurulur.
    """
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:
        out, err = p.communicate(data, timeout=timeout)
    except BaseException as exc:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.communicate()
        if isinstance(exc, subprocess.TimeoutExpired):
            raise ZamanAsimi(f"{cmd[0]} {int(timeout)} saniyede bitmedi, durduruldu") from None
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def _errtext(res: subprocess.CompletedProcess) -> str:
    return res.stderr.decode(errors="replace").strip()[:300]


# Öteki makinede koşan betiklerin ortak başı. POSIX sh; GNU ve BSD araçlarıyla çalışır.
# Çıkış 4: dizin yok, 5: özet aracı yok.
REMOTE_HEAD = """LC_ALL=C; export LC_ALL
cd -- {dir} 2>/dev/null || exit 4
if command -v sha256sum >/dev/null 2>&1; then ozet() {{ sha256sum "$@"; }}
elif command -v shasum >/dev/null 2>&1; then ozet() {{ shasum -a 256 "$@"; }}
else echo "sha256sum ya da shasum yok" >&2; exit 5; fi
nl='
'
"""

# Yolculuk edebilecek adları listeler: F <özet> <ad> sıradan tek adlı dosya, L <ad> sembolik
# bağ, H <ad> sabit bağ (birden çok adı olan dosya). Ad süzgeci NAME_RE ile aynıdır, böylece
# satıra tuhaf bir ad (satır sonu taşıyan) hiç giremez. Bağ denetimi özetten önce ve sonra
# yapılır; arada bağa çevrilen dosya da bağ sayılır. Son satır SON: yarım liste kabul edilmez.
LIST_BODY = """cok() { find . ! -name . -prune -type f -links +1 -print; }
c1=$(cok) || exit 6
set --
for f in *; do
  case $f in [A-Za-z0-9_]*.md) ;; *) continue ;; esac
  case $f in *[!A-Za-z0-9_.+-]*) continue ;; esac
  if [ -L "$f" ]; then echo "L $f"; continue; fi
  [ -f "$f" ] || continue
  case "$nl$c1$nl" in *"$nl./$f$nl"*) echo "H $f"; continue ;; esac
  set -- "$@" "$f"
done
if [ $# -gt 0 ]; then
  sums=$(ozet "$@") || exit 6
  c2=$(cok) || exit 6
  printf '%s\\n' "$sums" | while read -r d f; do
    f=${f#\\*}
    if [ -L "$f" ]; then echo "L $f"; continue; fi
    case "$nl$c1$nl$c2$nl" in *"$nl./$f$nl"*) echo "H $f"; continue ;; esac
    echo "F $d $f"
  done
fi
echo SON
"""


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
            parts = self.remote_dir.split("/")
            if not self.remote_dir.strip("/") or self.remote_dir.startswith(("/", "~")) or ".." in parts:
                raise Hata("uzak dizin öteki makinenin ev dizinine göre yazılır; mutlak yol, ~kullanıcı ve .. "
                           f"kabul edilmez: {self.cfg['uzak_dizin']!r}")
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
        self.lockfile = self.dir / ".kilit"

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
        return {n: sha(read_regular(d / n)[0]) for n in self.listing(d)}

    # --- öteki makine ---------------------------------------------------------

    def remote_path(self) -> str:
        # Boş `uzak`, "bu makinede bir dizin" demektir; testler bunu kullanır.
        return f"{self.remote}:{self.remote_dir}/" if self.remote else self.remote_dir.rstrip("/") + "/"

    def remote_sh(self, body: str, timeout: float) -> subprocess.CompletedProcess:
        """Öteki makinede POSIX sh ile bir betik koşar. Betik ssh'a değil sh'ın girdisine gider:
        öteki makinedeki giriş kabuğu (zsh, fish) betiği hiç yorumlamaz."""
        script = REMOTE_HEAD.format(dir=shlex.quote(self.remote_dir)) + body
        cmd = SSH + [self.remote, "sh"] if self.remote else ["sh"]
        res = run_bounded(cmd, timeout, script.encode())
        if res.returncode == 4 or (self.remote and res.returncode == 255):
            raise Ulasilamadi(f"{self.r_label} okunamadı: {_errtext(res) or 'uzak dizine girilemedi'}")
        if res.returncode != 0:
            raise Hata(f"{self.r_label} tarafında betik başarısız (kod {res.returncode}): {_errtext(res)}")
        return res

    def remote_state(self) -> tuple[dict[str, str], set[str]]:
        """Öteki taraftaki notlar (ad -> özet) ve bağ olan adlar. Hiçbir içerik aktarılmaz."""
        res = self.remote_sh(LIST_BODY, LIST_TIMEOUT)
        lines = res.stdout.decode(errors="replace").splitlines()
        if not lines or lines[-1] != "SON":
            raise Hata(f"{self.r_label} not listesi yarım geldi; hiçbir şey yazılmadı")
        files: dict[str, str] = {}
        links: set[str] = set()
        for ln in lines[:-1]:
            parts = ln.split(" ")
            if len(parts) == 2 and parts[0] in ("L", "H") and NAME_RE.match(parts[1]):
                if self.travels(parts[1]):
                    links.add(parts[1])
            elif len(parts) == 3 and parts[0] == "F" and HEX_RE.match(parts[1]) and NAME_RE.match(parts[2]):
                if self.travels(parts[2]):
                    files[parts[2]] = parts[1]
            else:
                raise Hata(f"{self.r_label} not listesinde beklenmeyen satır: {ln[:80]!r}")
        for n in links:
            files.pop(n, None)
        return files, links

    def fetch(self, files: dict[str, str], parent: Path) -> Path:
        """Yalnız listedeki sıradan notları yeni bir dizine indirir ve içeriği listeyle doğrular."""
        tmp = Path(tempfile.mkdtemp(prefix=".cekiliyor-", dir=parent))
        try:
            if files:
                fd, listfile = tempfile.mkstemp(prefix=".dosyalar-", dir=parent)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write("\n".join(sorted(files)) + "\n")
                    # -a değil -pt: sembolik bağ, aygıt ve özel dosya gelmez; liste dışında hiçbir şey gelmez.
                    res = run_bounded(["rsync", "-pt", f"--timeout={RSYNC_IO_TIMEOUT}", f"--files-from={listfile}",
                                       "-e", RSYNC_SSH, self.remote_path(), str(tmp) + "/"], TRANSFER_TIMEOUT)
                finally:
                    os.unlink(listfile)
                if res.returncode != 0:
                    raise Ulasilamadi(f"{self.r_label} okunamadı: {_errtext(res)}")
            got = {p.name for p in tmp.iterdir()}
            if got != set(files):
                raise Hata(f"{self.r_label} tarafı eşitleme sırasında değişti; hiçbir şey yazılmadı, yeniden koş")
            for n, digest in files.items():
                if sha(read_regular(tmp / n)[0]) != digest:
                    raise Hata(f"{self.r_label} tarafı eşitleme sırasında değişti; hiçbir şey yazılmadı, yeniden koş")
            return tmp
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise

    def pull(self, dest: Path | None = None) -> tuple[dict[str, str], set[str]]:
        """Öteki tarafı okur. `dest` verilmezse kalıcı kopya (`uzak/`) yalnız notlarla yenilenir.

        Dönüş: (ad -> özet, bağ olan adlar). Bağ olan bir ad hiç aktarılmaz.
        """
        files, links = self.remote_state()
        if dest is not None:
            got = self.fetch(files, dest.parent)
            os.rename(got, dest)
            return files, links
        for p in list(self.dir.glob(".cekiliyor-*")) + list(self.dir.glob(".uzak-eski-*")):
            shutil.rmtree(p, ignore_errors=True)
        got = self.fetch(files, self.dir)
        old = None
        if os.path.lexists(self.mirror):
            old = self.dir / f".uzak-eski-{os.getpid()}"
            os.rename(self.mirror, old)
        os.rename(got, self.mirror)
        if old is not None:
            if old.is_symlink() or not old.is_dir():
                old.unlink()
            else:
                shutil.rmtree(old, ignore_errors=True)
        return files, links

    def commit_script(self, writes: dict[str, tuple[str | None, str]], deletions: dict[str, str]) -> str:
        """Öteki tarafta yazma ve silme betiği.

        writes: ad -> (beklenen eski özet ya da None, gönderilen yeni özet); deletions: ad -> beklenen özet.
        Önce hepsini denetler (hedef hâlâ planlanan hâlde mi, gönderilen dosya eksiksiz mi), sonra
        hepsini uygular; biri tutmazsa hiçbirini uygulamaz ve DEGISTI der. Denetimle uygulama tek
        bir sh içinde, arka arkayadır.
        """
        for n in list(writes) + list(deletions):
            if not NAME_RE.match(n):
                raise Hata(f"öteki tarafta yazılması ya da silinmesi istenen ad beklenen biçimde değil: {n!r}")
        q = shlex.quote
        out = ['h() { ozet "$1" 2>/dev/null | { read -r d _; printf "%s" "$d"; }; }',
               'ok=1',
               'ayni() { if [ "$2" = - ]; then if [ -e "$1" ] || [ -L "$1" ]; then ok=0; fi; '
               'elif [ -L "$1" ] || [ ! -f "$1" ]; then ok=0; elif [ "$(h "$1")" != "$2" ]; then ok=0; fi; }']
        for n, (old, new) in sorted(writes.items()):
            out.append(f"ayni {q(n)} {old or '-'}")
            out.append(f"ayni {q(STAGE + n)} {new}")
        for n, old in sorted(deletions.items()):
            out.append(f"ayni {q(n)} {old}")
        staged = " ".join(q(STAGE + n) for n in sorted(writes))
        out.append('if [ "$ok" = 0 ]; then ' + (f"rm -f -- {staged}; " if staged else "") + "echo DEGISTI; exit 0; fi")
        for n in sorted(writes):
            out.append(f"mv -f -- {q(STAGE + n)} {q(n)} || exit 6")
        if deletions:
            out.append("rm -f -- " + " ".join(q(n) for n in sorted(deletions)) + " || exit 6")
        out.append("echo TAMAM")
        return "\n".join(out) + "\n"

    def push(self, outbox: Path, writes: dict[str, tuple[str | None, str]], deletions: dict[str, str]) -> None:
        """outbox'taki `STAGE+ad` dosyalarını gönderir, sonra denetimli olarak adların üzerine taşır."""
        try:
            if writes:
                listfile = outbox.parent / ".dosyalar"
                listfile.write_text("\n".join(STAGE + n for n in sorted(writes)) + "\n", encoding="utf-8")
                res = run_bounded(["rsync", "-pt", f"--timeout={RSYNC_IO_TIMEOUT}", f"--files-from={listfile}",
                                   "-e", RSYNC_SSH, str(outbox) + "/", self.remote_path()], TRANSFER_TIMEOUT)
                if res.returncode != 0:
                    raise Hata(f"{self.r_label} tarafına gönderilemedi: {_errtext(res)}")
            res = self.remote_sh(self.commit_script(writes, deletions), LIST_TIMEOUT)
        except Ulasilamadi as exc:
            raise Hata(f"{self.r_label} tarafına yazarken kesildi ({exc}); yazma yarıda kalmış olabilir, "
                       "yeniden koş") from None
        last = (res.stdout.decode(errors="replace").splitlines() or [""])[-1]
        if last == "DEGISTI":
            raise Hata(f"{self.r_label} eşitleme sırasında değişti; hiçbir şey yazılmadı, yeniden koş")
        if last != "TAMAM":
            raise Hata(f"{self.r_label} tarafında yazma sonucu okunamadı: {last[:80]!r}")

    # --- yedek, günlük, uyarı -------------------------------------------------

    def backup(self, src: Path, label: str) -> None:
        """Dizinin tam yedeği; yalnız sahibi okuyabilir, önceki bir yedeğin üzerine asla yazılmaz."""
        if self.backups.is_symlink():
            raise Hata(f"yedek dizini bir sembolik bağ, yedek alınmadı: {self.backups}")
        self.backups.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.backups, 0o700)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        for i in range(1, 100):
            path = self.backups / (f"{stamp}-{label}.tgz" if i == 1 else f"{stamp}_{i}-{label}.tgz")
            try:
                fd = os.open(path, flags, 0o600)
                break
            except FileExistsError:
                continue
        else:
            raise Hata(f"yedek için boş bir ad bulunamadı: {self.backups}")
        try:
            # Bağ olan bir kök dizin de içeriğiyle yedeklenir: eşitleme o dizini bağın içinden okur ve yazar.
            with os.fdopen(fd, "wb") as fh, tarfile.open(fileobj=fh, mode="w:gz") as tar:
                tar.add(str(src.resolve()), arcname=".")
        except BaseException:
            path.unlink()
            raise
        kept = sorted(f for f in self.backups.iterdir() if f.name.endswith(".tgz") and not f.name.startswith("elle-"))
        for f in kept[: max(0, len(kept) - KEEP_BACKUPS * 2)]:
            f.unlink()
        for f in self.backups.iterdir():
            if f.name.endswith(".tgz") and not f.is_symlink():
                os.chmod(f, 0o600)

    def log(self, msg: str) -> None:
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        fd = os.open(self.logfile, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {msg}\n")
        print(f"[{self.name}] {msg}")

    def write_attention(self, lines: list[str]) -> None:
        if lines:
            write_file(self.attention, ("\n".join(lines) + "\n").encode("utf-8"))
        elif os.path.lexists(self.attention):
            self.attention.unlink()

    def read_attention(self) -> str:
        try:
            return read_regular(self.attention)[0].decode("utf-8", errors="replace")
        except Hata:
            return ""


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


def write_file(dst: Path, data: bytes, mode: int = 0o600, times: tuple[int, int] | None = None) -> None:
    """İçeriği aynı dizinde geçici bir dosyaya yazar ve adın üzerine taşır.

    Hedef bir bağ olsa bile taşıma bağın kendisini değiştirir, gösterdiği dosyaya dokunmaz;
    yarıda kesilen bir koşu da yarım dosya bırakmaz.
    """
    fd, tmp = tempfile.mkstemp(prefix=".yaziliyor-", dir=dst.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        if times is not None:
            os.utime(tmp, ns=times)
        os.replace(tmp, dst)
        tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def copy_regular(src: Path, dst: Path, expect: str | None = None) -> None:
    """Kopyalar; bağın içinden ne okur ne yazar.

    Kaynak bağsa içeriği başka bir dosyanındır; okunmaz. Hedefe yerinde yazılmaz (bkz. write_file).
    `expect` verilirse kaynağın içeriği o özetle aynı olmalıdır; değilse hiçbir şey yazılmaz.
    """
    data, st = read_regular(src)
    if expect is not None and sha(data) != expect:
        raise Hata(f"{src} eşitleme sırasında değişti; yazılmadı, yeniden koş")
    if dst.is_symlink():
        raise Hata(f"hedef bir sembolik bağ, üzerine yazılmadı: {dst}")
    write_file(dst, data, stat.S_IMODE(st.st_mode), (st.st_atime_ns, st.st_mtime_ns))


def pairs() -> list[str]:
    r = root()
    return sorted(p.name for p in r.iterdir() if (p / "ayar.json").is_file()) if r.is_dir() else []


def open_lock(c: Cift, shared: bool = False):
    """Eşleşmenin kilidi. Alınamazsa None. Kilit dosyası bağ olamaz ve hiç kırpılmaz.

    Paylaşımlı kilit (kuru koşu) dosyayı yaratmaz: yoksa kilitsiz okur.
    """
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    try:
        if shared:
            fd = os.open(c.lockfile, os.O_RDONLY | nofollow)
        else:
            fd = os.open(c.lockfile, os.O_RDWR | os.O_CREAT | nofollow, 0o600)
    except FileNotFoundError:
        return False
    except OSError as e:
        raise Hata(f"kilit dosyası açılamadı (bağ olabilir): {c.lockfile}: {e}") from e
    fh = os.fdopen(fd, "rb" if shared else "r+b")
    try:
        fcntl.flock(fh, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


# --- birleştirme -------------------------------------------------------------------

MODIFIED_RE = re.compile(r"^(\s*modified:[ \t]*)(\S.*)$", re.M)


def without_stamp(path: Path | None, work: Path, tag: str, token: str) -> tuple[Path, str | None]:
    """Dosyanın, baştaki `modified:` değeri `token` ile değiştirilmiş kopyası. Dönüş: (kopya, değer).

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
        text = text[: m.start(2)] + token + text[m.end(2):]
    copy = work / f".{tag}"
    copy.write_text(text, encoding="utf-8", errors="surrogateescape")
    return copy, value


def merge(c: Cift, name: str, local: Path, base: Path | None, remote: Path, out: Path) -> bool:
    """`out`a üç yollu birleştirme. Sonuç kullanılabilirse True döner."""
    # Yer tutucu her birleştirmede yeniden üretilir ve üç girdinin hiçbirinde geçmez: çıktıda
    # gördüğümüz her yer tutucu bizim koyduğumuzdur, notun kendi metni asla değişmez.
    raw = b"".join(read_regular(p)[0] for p in (local, base, remote) if p is not None)
    while True:
        token = f"__memory_sync_{secrets.token_hex(12)}__"
        if token.encode() not in raw:
            break
    l, lv = without_stamp(local, out.parent, "y", token)
    b, _ = without_stamp(base, out.parent, "o", token)
    r, rv = without_stamp(remote, out.parent, "u", token)
    cmd = ["git", "merge-file", "-p", "-L", c.l_label, "-L", "ortak", "-L", c.r_label]
    if c.is_index(name):
        cmd.append("--union")
    # git merge-file: hata negatif (255), aksi hâlde çakışma sayısı (en çok 127).
    res = subprocess.run(cmd + [str(l), str(b), str(r)], capture_output=True)
    if res.returncode < 0 or res.returncode > 127:
        raise Hata(f"git merge-file {name} üzerinde başarısız: {res.stderr.decode(errors='replace')}")
    stamp = max(v for v in (lv, rv, "") if v is not None)
    out.write_bytes(res.stdout.replace(token.encode(), stamp.encode()))
    return res.returncode == 0 or c.is_index(name)


def plan(c: Cift, local: dict, base: dict, remote: dict, work: Path, mirror: Path) -> dict[str, list[str]]:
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
                ok = merge(c, name, c.local / name, None, mirror / name, work / name)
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
            ok = merge(c, name, c.local / name, c.base / name, mirror / name, work / name)
            p["merged" if ok else "conflicts"].append(name)
    return p


def lost(side: int, base: int) -> bool:
    """Notlarının çoğunu yitirmiş bir taraf, silme isteği değil bozuk bir taraftır."""
    return (base > 0 and side == 0) or (base >= 4 and side * 2 < base)


def local_unchanged(c: Cift, name: str, expected: str | None) -> None:
    """Yerel not hâlâ plan yapılan hâlinde mi? Değilse yazmadan durur."""
    p = c.local / name
    if expected is None:
        ok = not os.path.lexists(p)
    else:
        try:
            ok = sha(read_regular(p)[0]) == expected
        except Hata:
            ok = False
    if not ok:
        raise Hata(f"{c.l_label} tarafında {name} eşitleme sırasında değişti; ona dokunulmadı, yeniden koş")


# --- komutlar ----------------------------------------------------------------------

def summary_line(c: Cift, p: dict[str, list[str]]) -> str:
    return (f"{c.r_label}->{c.l_label} {len(p['to_local'])}, {c.l_label}->{c.r_label} {len(p['to_remote'])}, "
            f"birleşen {len(p['merged'])}, {c.l_label} tarafında silinen {len(p['del_local'])}, "
            f"{c.r_label} tarafında silinen {len(p['del_remote'])}, çakışma {len(p['conflicts'])}")


def sync(c: Cift, dry: bool) -> int:
    if os.path.lexists(c.dir / INIT_MARK):
        raise Hata(f"'{c.name}' için init yarıda kalmış; ortak sürüme güvenilmez. Yeniden: sync.py init --force ...")
    if not c.base.is_dir():
        raise Hata(f"ortak sürüm yok ({c.base}); önce: sync.py init --name {c.name} ...")
    if not c.local.is_dir():
        raise Hata(f"yerel hafıza dizini yok: {c.local}")

    work = Path(tempfile.mkdtemp(prefix="memory-sync-"))
    try:
        # Kuru koşu kalıcı kopyaya dokunmaz: öteki tarafı geçici bir dizine okur.
        mirror = work / ".uzak" if dry else c.mirror
        remote, r_links = c.pull(mirror if dry else None)
        seen_remote = (dict(remote), set(r_links))
        local, base = c.digests(c.local), c.digests(c.base)
        # Bağ olan bir ad (sembolik ya da sabit, hangi tarafta olursa olsun) hiçbir yönde işlenmez:
        # okumak başka bir dosyayı öteki makineye taşır, yazmak bağın gösterdiği dosyayı ezer. Silinmiş
        # de sayılmaz: öteki taraftaki değişmemiş notu silmek bağın yarattığı bir kayıp olurdu.
        l_links = sorted(c.links(c.local))
        r_links = sorted(r_links)
        for n in set(l_links) | set(r_links):
            for side in (local, base, remote):
                side.pop(n, None)
        for label, side in ((c.l_label, local), (c.r_label, remote)):
            if lost(len(side), len(base)):
                raise Hata(f"{label} tarafında {len(side)} not var, son eşitlemede {len(base)} vardı; "
                           "eşitlenmedi (silmek istediysen önce öteki tarafta da sil ya da yeniden `init` et)")

        p = plan(c, local, base, remote, work, mirror)
        summary = summary_line(c, p)
        problems = bool(p["conflicts"] or l_links or r_links)
        if dry:
            print(f"[{c.name}] [kuru koşu] {summary}")
            for label, key in ((f"{c.r_label}->{c.l_label}", "to_local"), (f"{c.l_label}->{c.r_label}", "to_remote"),
                               ("birleşen", "merged"), (f"{c.l_label} tarafında silinecek", "del_local"),
                               (f"{c.r_label} tarafında silinecek", "del_remote"), ("ÇAKIŞMA", "conflicts")):
                for n in p[key]:
                    print(f"  {label}: {n}")
            for n in l_links:
                print(f"  BAĞ (eşitlenmez): {n}")
            for n in r_links:
                print(f"  BAĞ {c.r_label} tarafında (eşitlenmez): {n}")
            return 1 if problems else 0

        outbox = work / ".giden"
        if any(p[k] for k in ("to_local", "to_remote", "del_local", "del_remote", "merged")):
            c.backup(c.local, c.l_label)
            c.backup(c.mirror, c.r_label)

            # Bu taraf hâlâ plan yapılan hâlinde olmalı; gidecek içerik plandaki içeriktir.
            outbox.mkdir()
            for n in p["to_remote"]:
                copy_regular(c.local / n, outbox / (STAGE + n), expect=local[n])
            for n in p["merged"]:
                local_unchanged(c, n, local[n])
                copy_regular(work / n, outbox / (STAGE + n))
            for n in p["to_local"]:
                local_unchanged(c, n, local.get(n))
            for n in p["del_local"]:
                local_unchanged(c, n, local[n])

            # Öteki taraf hâlâ plan yaptığımız hâlinde olmalı. Yazma betiği bunu her ad için bir kez
            # daha, yazmadan hemen önce denetler.
            if c.remote_state() != seen_remote:
                raise Hata(f"{c.r_label} eşitleme sırasında değişti; hiçbir şey yazılmadı, yeniden koş")
            writes = {n: (remote.get(n), sha(read_regular(outbox / (STAGE + n))[0]))
                      for n in p["to_remote"] + p["merged"]}
            c.push(outbox, writes, {n: remote[n] for n in p["del_remote"]})

            # Her yerel yazma ve silme, hemen önce dosyanın plandaki hâlde olduğunu denetler.
            for n in p["to_local"]:
                local_unchanged(c, n, local.get(n))
                copy_regular(mirror / n, c.local / n, expect=remote[n])
            for n in p["merged"]:
                local_unchanged(c, n, local[n])
                copy_regular(work / n, c.local / n)
            for n in p["del_local"]:
                local_unchanged(c, n, local[n])
                (c.local / n).unlink()

        # Yeni ortak sürüm: iki tarafın artık üzerinde anlaştığı hâl. Yerel dosya yeniden okunmaz;
        # iki tarafa da yazılan içerik kullanılır (yerelde o arada yapılan bir düzenleme ortak sürüm
        # sayılırsa sonraki koşu onu eski içerikle ezerdi). Çakışan dosyanın ortak sürümü eskisi kalır.
        known = {}
        for n in p["to_local"]:
            known[n] = mirror / n
        for n in p["to_remote"]:
            known[n] = outbox / (STAGE + n)
        for n in p["merged"]:
            known[n] = work / n
        for n in p["settled"]:
            known[n] = mirror / n if n in remote else None
        for n in p["del_local"] + p["del_remote"]:
            known[n] = None
        for n, src in known.items():
            dst = c.base / n
            if src is not None:
                copy_regular(src, dst)
            elif os.path.lexists(dst):
                dst.unlink()

        attention = []
        if p["conflicts"]:
            attention.append(f"Hafıza eşitlemesi ({c.l_label} <-> {c.r_label}): iki tarafta da değişen ve "
                             "birleştirilemeyen notlar var, iki taraf da olduğu gibi bırakıldı:")
            attention += [f"- {n}" for n in p["conflicts"]]
            attention.append(f"{c.r_label} kopyası: {c.mirror}/<dosya>, son ortak sürüm: {c.base}/<dosya>. "
                             "Düzeltince `sync.py` yeniden koş.")
        if l_links:
            attention.append(f"Hafıza eşitlemesi ({c.l_label} <-> {c.r_label}): {c.local} içinde bağ olan notlar "
                             "(sembolik ya da sabit) eşitlenmedi; bağın gösterdiği dosya okunmaz, üzerine yazılmaz:")
            attention += [f"- {n}" for n in l_links]
        if r_links:
            attention.append(f"Hafıza eşitlemesi ({c.l_label} <-> {c.r_label}): {c.r_label} tarafında bağ olan notlar "
                             "(sembolik ya da sabit) eşitlenmedi ve silinmiş sayılmadı; iki taraf da olduğu gibi kaldı:")
            attention += [f"- {n}" for n in r_links]
        c.write_attention(attention)
        write_file(c.last_ok, b"")
        links_note = len(l_links) + len(r_links)
        c.log(summary + (f", bağ {links_note}" if links_note else ""))
        return 1 if problems else 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_pair(name: str, dry: bool) -> int:
    try:
        c = Cift(name)
    except Hata as exc:
        print(f"[{name}] {exc}", file=sys.stderr)
        return 3
    try:
        lock = open_lock(c, shared=dry)
    except Hata as exc:
        print(f"[{name}] {exc}", file=sys.stderr)
        return 3
    if lock is None:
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
    finally:
        if lock:
            lock.close()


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
    lock = None
    try:
        c = Cift(a.name, cfg)
        if c.l_label == c.r_label:
            raise Hata("iki tarafın adı aynı olamaz (--local-label, --remote-label)")
        if (c.dir / "ayar.json").exists() and not a.force:
            raise Hata(f"'{a.name}' zaten kurulu ({c.dir}); yeniden kurmak için --force (ortak sürüm baştan hesaplanır)")
        if not c.local.is_dir():
            raise Hata(f"yerel hafıza dizini yok: {c.local}")
        c.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Aynı eşleşmenin eşitlemesiyle aynı anda koşmaz: eşitleme ortak sürümü okurken silinmemeli.
        lock = open_lock(c)
        if lock is None:
            raise Hata(f"'{a.name}' için bir eşitleme koşuyor; bitince yeniden dene")
        for p in list(c.dir.glob(".ortak-yeni-*")) + list(c.dir.glob(".ortak-eski-*")):
            shutil.rmtree(p, ignore_errors=True)
        remote, _ = c.pull()
        local = c.digests(c.local)
        same = sorted(n for n in local if remote.get(n) == local[n])
        only_l = sorted(set(local) - set(remote))
        only_r = sorted(set(remote) - set(local))
        differ = sorted(n for n in local if n in remote and remote[n] != local[n])
        # Ortak sürüm yalnız iki tarafta bayt bayt aynı olan dosyalardır: geri kalanı ilk eşitleme
        # "yeni" ya da "iki tarafta bağımsız doğmuş" diye görür ve hiçbir tarafı ezmez.
        # Yeni ortak sürüm ve ayar yan tarafta hazırlanır. İşaret dosyası iş bitene kadar durur:
        # yarıda kesilen bir init'ten sonra eşitleme eski ortak sürümle yeni ayarı karıştırmaz, durur.
        write_file(c.dir / INIT_MARK, b"")
        new = Path(tempfile.mkdtemp(prefix=".ortak-yeni-", dir=c.dir))
        for n in same:
            copy_regular(c.local / n, new / n, expect=local[n])
        write_file(c.dir / "ayar.json", (json.dumps(c.cfg, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
                   mode=0o644)
        old = None
        if os.path.lexists(c.base):
            old = c.dir / f".ortak-eski-{os.getpid()}"
            os.rename(c.base, old)
        os.rename(new, c.base)
        if old is not None:
            if old.is_symlink() or not old.is_dir():
                old.unlink()
            else:
                shutil.rmtree(old, ignore_errors=True)
        os.unlink(c.dir / INIT_MARK)
    except Hata as exc:
        print(f"init: {exc}", file=sys.stderr)
        return 3
    finally:
        if lock:
            lock.close()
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
        text = c.read_attention().rstrip()
        if text:
            print(text)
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
            text = " ".join(c.read_attention().split())[:600]
            if text:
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
