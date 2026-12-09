#!/usr/bin/env python3
"""hafiza: ajan için günlük, haftalık ve aylık hafıza kayıtları.

Üç katman:
  gunluk/YYYY-MM-DD.md   kayıpsız; bir kez yazılır, değiştirilmez.
  haftalik/YYYY-Www.md   günlüklerden türetilir; gün gün özet + konu konu birleştirme.
  aylik/YYYY-MM.md       haftalıklardan türetilir; hafta hafta özet + konu konu birleştirme.

Kayıpsızlığı model değil bu betik sağlar: oturum listesi, saatler, transkript
yolu ve kullanıcının sözleri deterministik olarak yazılır; model yalnız özet
alanlarını doldurur. Türetilmiş katmanlar elle düzenlenmez, --force ile yeniden
üretilir.

Birden çok iş ve birden çok makine `ayar.json` ile tanımlanır (yoksa hiçbir şey
değişmez): defter kayıtları dizin öneklerine göre ayırır; "ana" makine uyduların
günlüklerini çeker, haftalık ve aylığı tek başına üretir ve uydulara gönderir.

Komutlar: harvest, daily, weekly, monthly, all, pull, push, status, verify, hook.
Yalnız Python standart kütüphanesi kullanır (3.9+).
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import traceback
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

HOME = Path.home()
SKILL_DIR = Path(__file__).resolve().parent.parent
PROMPTS = SKILL_DIR / "prompts"


def _env_path(name: str, default: Path) -> Path:
    v = os.environ.get(name)
    return Path(v).expanduser() if v else default


HAFIZA_HOME = _env_path("HAFIZA_HOME", HOME / ".claude" / "hafiza")
RECORDS = HAFIZA_HOME / "kayitlar"
DAILY_DIR = RECORDS / "gunluk"
WEEKLY_DIR = RECORDS / "haftalik"
MONTHLY_DIR = RECORDS / "aylik"
WORK_DIR = HAFIZA_HOME / "calisma"
LOG_DIR = HAFIZA_HOME / "log"
STATUS_FILE = HAFIZA_HOME / "durum.json"
START_FILE = HAFIZA_HOME / "baslangic"
REMOTE_DIR = RECORDS / "uzak"
CONFIG_FILE = HAFIZA_HOME / "ayar.json"
LOCK_FILE = HAFIZA_HOME / ".kilit"
PROJECTS_DIR = _env_path("CLAUDE_PROJECTS_DIR", HOME / ".claude" / "projects")


def encode_dir(p: Path) -> str:
    """Claude Code'un proje dizini adlandırması: / ve . karakterleri - olur."""
    return str(p).replace("/", "-").replace(".", "-")


PREFIX = os.environ.get("HAFIZA_TRANSCRIPT_PREFIX", encode_dir(HOME))
WORK_ENC = encode_dir(WORK_DIR)
TZ = ZoneInfo(os.environ.get("HAFIZA_TZ", "Europe/Istanbul"))
MODEL_DAILY = os.environ.get("HAFIZA_MODEL_DAILY", "sonnet")
MODEL_ROLLUP = os.environ.get("HAFIZA_MODEL_ROLLUP", "opus")
CLAUDE_BIN = os.environ.get("HAFIZA_CLAUDE", "claude")
TIMEOUT = int(os.environ.get("HAFIZA_TIMEOUT", "900"))
FAKE_MODEL = os.environ.get("HAFIZA_FAKE_MODEL") == "1"
SSH = shlex.split(os.environ.get("HAFIZA_SSH", "ssh"))
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]
REMOTE_TIMEOUT = int(os.environ.get("HAFIZA_REMOTE_TIMEOUT", "300"))
REMOTE_FILE_MAX = int(os.environ.get("HAFIZA_REMOTE_FILE_MAX", "5000000"))  # bundan büyük dosya günlük değildir, alınmaz
REGEN_WEEKS = 5              # geç gelen günlük için kendiliğinden yeniden üretilen hafta sayısı
SATELLITE_SILENT_DAYS = 3    # uydudan bu kadar gün günlük gelmezse oturum başında söylenir
SUMMARY_LATE_DAYS = 2        # uyduda vadesi gelen özet bu kadar gün gelmezse söylenir

BATCH_CHARS = 150_000        # tek model çağrısına giden hasat metni
PROMPT_VERBATIM_MAX = 6_000  # kullanıcı sözü bundan uzunsa kısaltılır, tam metne işaretçi kalır
PROMPT_MODEL_MAX = 1_500     # modele giden kullanıcı sözü
NOTE_MAX = 500               # ajan metni, modele
LAST_NOTE_MAX = 3_000        # oturumun son iki ajan metni (sonuç çoğu zaman oradadır)
NOTE_KEEP = 4_000            # hasatta saklanan en uzun ajan metni
NOTES_PER_SESSION = 24
TOOL_DETAILS_PER_SESSION = 60
RESULT_SCAN_MAX = 20_000

DAY_TR = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
DAY_TR_SHORT = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]
MONTH_TR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
            "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]

# --- gizli bilgi süzgeci -----------------------------------------------------
# Hasat araç SONUÇLARINI okumaz (yalnız PR adresi ve commit kimliği arar);
# kullanıcı sözü ve ajan metni yine de bilinen sır biçimlerinden geçirilir.
SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://[^\s'\"`]+"),
    re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|secret|password|passwd|parola)\b(\s*[:=]\s*)[^\s'\"`]{6,}"),
]


def redact(s: str) -> str:
    for p in SECRET_PATTERNS:
        if p.groups >= 2:
            s = p.sub(lambda m: m.group(1) + m.group(2) + "[gizlendi]", s)
        else:
            s = p.sub("[gizlendi]", s)
    return s


# --- küçük yardımcılar ---------------------------------------------------------

def now_local() -> dt.datetime:
    fixed = os.environ.get("HAFIZA_NOW")  # test: saat sabitlenir
    if fixed:
        return dt.datetime.fromisoformat(fixed).replace(tzinfo=TZ)
    return dt.datetime.now(TZ)


def tilde(p: str | Path) -> str:
    s = str(p)
    h = str(HOME)
    return "~" + s[len(h):] if s == h or s.startswith(h + "/") else s


def log(msg: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    line = f"[{now_local():%Y-%m-%d %H:%M:%S}] {msg}"
    with open(LOG_DIR / "hafiza.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line, file=sys.stderr)


def write_atomic(path: Path, text: str, once: bool) -> None:
    """once=True: dosya varsa yazmaz (FileExistsError). Yarışta da tek yazar kazanır."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".yaziliyor-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        if once:
            os.link(tmp, path)  # hedef varsa FileExistsError; atomik "yoksa oluştur"
        else:
            os.replace(tmp, path)
            tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def load_status() -> dict:
    try:
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def set_status(layer: str, ok: bool, detail: str) -> None:
    st = load_status()
    entry = st.get(layer, {})
    stamp = now_local().isoformat(timespec="seconds")
    if ok:
        entry["son_basari"] = stamp
        entry["son_kayit"] = detail
    else:
        entry["son_hata"] = stamp
        entry["hata"] = detail[:500]
    st[layer] = entry
    write_atomic(STATUS_FILE, json.dumps(st, ensure_ascii=False, indent=2) + "\n", once=False)


def start_date() -> dt.date | None:
    try:
        return dt.date.fromisoformat(START_FILE.read_text().strip())
    except Exception:
        return None


def fmt_day(d: dt.date) -> str:
    return f"{d.day} {MONTH_TR[d.month - 1]} {d.year} {DAY_TR[d.weekday()]}"


def short_day(d: dt.date) -> str:
    return f"{DAY_TR_SHORT[d.weekday()]} {d.day} {MONTH_TR[d.month - 1][:3]}"


def iso_week_id(d: dt.date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def week_days(week_id: str) -> list[dt.date]:
    y, w = week_id.split("-W")
    monday = dt.date.fromisocalendar(int(y), int(w), 1)
    return [monday + dt.timedelta(days=i) for i in range(7)]


def month_weeks(month_id: str) -> list[str]:
    """Bir aya ait ISO haftaları: Perşembesi o ayda olan haftalar."""
    y, m = map(int, month_id.split("-"))
    d = dt.date(y, m, 1)
    weeks = []
    while d.month == m:
        if d.weekday() == 3:
            weeks.append(iso_week_id(d))
        d += dt.timedelta(days=1)
    return weeks


# --- ayar: defterler ve makineler ---------------------------------------------------
# ayar.json yoksa tek bir adsız defter vardır: kök HAFIZA_HOME, kapsam
# HAFIZA_TRANSCRIPT_PREFIX (yoksa ana dizin), rol "tek". Bugünkü davranış budur.

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,252}$")
RPATH_RE = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
DAILY_NAME = re.compile(r"^\d{4}-\d\d-\d\d\.md$")
WEEKLY_NAME = re.compile(r"^\d{4}-W\d\d\.md$")
MONTHLY_NAME = re.compile(r"^\d{4}-\d\d\.md$")
ROLES = ("tek", "ana", "uydu")


class ConfigError(Exception):
    pass


class Defter:
    """Bir kayıt ağacı: kendi kökü, kapsamı (dizin önekleri) ve makineler arası rolü."""

    def __init__(self, ad: str, kok: Path, onekler: list[str], rol: str = "tek",
                 uydular: list[dict] | None = None, hepsi: bool = False):
        self.ad = ad
        self.kok = kok
        self.onekler = onekler      # kodlanmış proje dizini önekleri
        self.rol = rol
        self.uydular = uydular or []
        self.hepsi = hepsi          # adsız tek defter: oturum hook'u her oturumda konuşur

    def owns(self, encoded: str) -> bool:
        return any(encoded.startswith(p) for p in self.onekler) and not encoded.startswith(WORK_ENC)


MAKINE: str | None = None
CUR = Defter("", HAFIZA_HOME, [PREFIX], hepsi=True)


def _rel_safe(v, what: str) -> str:
    if not isinstance(v, str) or not RPATH_RE.match(v) or ".." in v.split("/"):
        raise ConfigError(f"{what}: ana dizine göre, '..' ve özel karakter içermeyen bir yol olmalı: {v!r}")
    return v


def _parse_satellites(v, makine: str, where: str) -> list[dict]:
    if not isinstance(v, list) or not v:
        raise ConfigError(f"{where}: rol 'ana' ise en az bir uydu gerekir")
    out, seen = [], set()
    for u in v:
        if not isinstance(u, dict):
            raise ConfigError(f"{where}: uydu bir nesne olmalı")
        ad, host = u.get("ad"), u.get("ssh")
        if not isinstance(ad, str) or not NAME_RE.match(ad) or ad == makine or ad in seen:
            raise ConfigError(f"{where}: uydu adı geçersiz, yinelenmiş ya da bu makinenin adı: {ad!r}")
        if not isinstance(host, str) or not HOST_RE.match(host):
            raise ConfigError(f"{where}: uydu '{ad}' için ssh hedefi geçersiz: {host!r}")
        seen.add(ad)
        out.append({"ad": ad, "ssh": host, "yol": _rel_safe(u.get("yol", ".claude/hafiza"), f"{where}: uydu '{ad}' yolu")})
    return out


def _parse_role(src: dict, makine: str, where: str) -> tuple[str, list[dict]]:
    rol = src.get("rol", "tek")
    if rol not in ROLES:
        raise ConfigError(f"{where}: rol {ROLES} içinden biri olmalı: {rol!r}")
    if rol != "ana" and src.get("uydular"):
        raise ConfigError(f"{where}: uydu listesi yalnız 'ana' rolünde olur")
    return rol, (_parse_satellites(src.get("uydular"), makine, where) if rol == "ana" else [])


def load_config() -> tuple[str | None, list[Defter]]:
    """ayar.json'u okur. Dosya yoksa bugünkü tek defter döner; bozuksa ConfigError."""
    try:
        raw = CONFIG_FILE.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, [Defter("", HAFIZA_HOME, [PREFIX], hepsi=True)]
    try:
        cfg = json.loads(raw)
    except ValueError as e:
        raise ConfigError(f"{tilde(CONFIG_FILE)} JSON değil: {e}")
    if not isinstance(cfg, dict):
        raise ConfigError(f"{tilde(CONFIG_FILE)}: bir nesne olmalı")
    makine = cfg.get("makine")
    if not isinstance(makine, str) or not NAME_RE.match(makine):
        raise ConfigError(f"makine: küçük harf, rakam, '-' ve '_' ile bir ad olmalı: {makine!r}")
    books = cfg.get("defterler")
    if books is None:
        rol, uydular = _parse_role(cfg, makine, "ayar")
        return makine, [Defter("", HAFIZA_HOME, [PREFIX], rol, uydular, hepsi=True)]
    if "rol" in cfg or "uydular" in cfg:
        raise ConfigError("defterler tanımlıyken rol ve uydular defterin içinde yazılır")
    if not isinstance(books, dict) or not books:
        raise ConfigError("defterler: en az bir defter içeren bir nesne olmalı")
    out: list[Defter] = []
    for ad, b in books.items():
        where = f"defter '{ad}'"
        if not NAME_RE.match(ad) or not isinstance(b, dict):
            raise ConfigError(f"{where}: ad küçük harf, rakam, '-' ve '_' ile yazılır; değer bir nesnedir")
        pre = b.get("onekler")
        if not isinstance(pre, list) or not pre or not all(isinstance(x, str) and x.strip() for x in pre):
            raise ConfigError(f"{where}: onekler en az bir dizin yolu içeren bir liste olmalı")
        enc = []
        for x in pre:
            path = Path(x).expanduser()
            if not path.is_absolute():
                raise ConfigError(f"{where}: önek mutlak ya da ~ ile başlayan bir yol olmalı: {x!r}")
            enc.append(encode_dir(path))
        sub = b.get("dizin", f"defterler/{ad}")
        if sub != "." and not (isinstance(sub, str) and sub.startswith("defterler/") and NAME_RE.match(sub[10:])):
            raise ConfigError(f"{where}: dizin ya '.' (var olan kayıt ağacı) ya da 'defterler/<ad>' olur: {sub!r}")
        kok = HAFIZA_HOME if sub == "." else HAFIZA_HOME / sub
        rol, uydular = _parse_role(b, makine, where)
        out.append(Defter(ad, kok, enc, rol, uydular))
    for i, a in enumerate(out):
        for b in out[i + 1:]:
            if a.kok == b.kok:
                raise ConfigError(f"defter '{a.ad}' ve '{b.ad}' aynı dizini paylaşıyor")
            if {(u["ssh"], u["yol"]) for u in a.uydular} & {(u["ssh"], u["yol"]) for u in b.uydular}:
                raise ConfigError(f"defter '{a.ad}' ve '{b.ad}' aynı uyduda aynı yola yazıyor; "
                                  "her defterin uyduda kendi kökü olmalı")
            for x in a.onekler:
                for y in b.onekler:
                    if x.startswith(y) or y.startswith(x):
                        raise ConfigError(f"defter '{a.ad}' ve '{b.ad}' önekleri örtüşüyor; "
                                          "bir oturum tek bir deftere düşmelidir")
    return makine, out


def activate(d: Defter) -> None:
    """Bundan sonraki bütün okuma ve yazmalar bu defterin kayıt ağacına gider."""
    global CUR, RECORDS, DAILY_DIR, WEEKLY_DIR, MONTHLY_DIR, REMOTE_DIR, STATUS_FILE, START_FILE
    CUR = d
    RECORDS = d.kok / "kayitlar"
    DAILY_DIR, WEEKLY_DIR, MONTHLY_DIR = RECORDS / "gunluk", RECORDS / "haftalik", RECORDS / "aylik"
    REMOTE_DIR = RECORDS / "uzak"
    STATUS_FILE, START_FILE = d.kok / "durum.json", d.kok / "baslangic"


def book_label() -> str:
    return f"[{CUR.ad}] " if CUR.ad else ""


# --- hasat -----------------------------------------------------------------------

TAG_DROP = re.compile(
    r"<(system-reminder|ide_selection|ide_opened_file|ide_diagnostics|local-command-stdout|"
    r"local-command-stderr|command-message)[^>]*>.*?</\1>", re.S)
CMD_NAME = re.compile(r"<command-name>(.*?)</command-name>", re.S)
CMD_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")
TS_KEY = re.compile(r'"timestamp":\s*"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)')
COMMIT_LINE = re.compile(r"^\[[\w./+-]+(?: \(root-commit\))? ([0-9a-f]{7,12})\]", re.M)


def parse_ts(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def user_prompt_text(content) -> str | None:
    if isinstance(content, str):
        raw = content
    elif isinstance(content, list):
        parts = []
        for b in content:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                parts.append(b.get("text", ""))
            elif b.get("type") == "image":
                parts.append("[görsel]")
        raw = "\n".join(parts)
    else:
        return None
    if raw.lstrip().startswith("<task-notification>"):
        return None
    name = CMD_NAME.search(raw)
    if name:
        args = CMD_ARGS.search(raw)
        raw = (name.group(1).strip() + " " + (args.group(1).strip() if args else "")).strip()
    raw = TAG_DROP.sub("", raw).strip()
    return raw or None


def tool_detail(name: str, inp: dict) -> str | None:
    if not isinstance(inp, dict):
        return None
    if name == "Bash":
        d = inp.get("description") or (inp.get("command") or "")[:160]
        return f"Bash: {d}"
    if name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        return None  # dosya listesine gider
    if name in ("Agent", "Task"):
        return f"{name}: {inp.get('description', '')}"
    if name == "Skill":
        return f"Skill: {inp.get('skill', '')}"
    if name == "WebSearch":
        return f"WebSearch: {(inp.get('query') or '')[:100]}"
    return None


def result_text(content) -> str:
    if isinstance(content, str):
        return content[:RESULT_SCAN_MAX]
    if isinstance(content, list):
        out = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                out.append(b.get("text", ""))
        return "\n".join(out)[:RESULT_SCAN_MAX]
    return ""


def harvest(day: dt.date) -> dict:
    start = dt.datetime.combine(day, dt.time(0), TZ)
    end = start + dt.timedelta(days=1)
    sessions: dict[str, dict] = {}
    files = []
    if PROJECTS_DIR.is_dir():
        for d in sorted(PROJECTS_DIR.iterdir()):
            if not d.is_dir() or not CUR.owns(d.name):
                continue
            for f in d.glob("*.jsonl"):
                try:
                    if f.stat().st_mtime >= start.timestamp():
                        files.append(f)
                except OSError:
                    continue
    # Ön süzgeç: satırdaki zaman damgalarının hiçbiri günün penceresinde değilse
    # satır çözülmez. JSON dizesi içindeki tırnaklar kaçışlı olduğu için
    # '"timestamp":"' (araya boşluk girebilir) yalnız gerçek anahtarlarda geçer; iç içe bir anahtar da
    # pencereye düşerse satır yine çözülür ve asıl karar üst düzey alanla verilir.
    start_s = start.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    end_s = end.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    for f in sorted(files):
        s = None
        title = None
        before = False
        with open(f, encoding="utf-8", errors="replace") as fh:
            for lineno, line in enumerate(fh, 1):
                if len(line) < 4000 and '"ai-title"' in line:
                    pass
                else:
                    tss = TS_KEY.findall(line)
                    if not any(start_s <= x < end_s for x in tss):
                        if tss and max(tss) < start_s and '"sessionId"' in line:
                            before = True
                        continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                t = rec.get("type")
                if t == "ai-title":
                    title = rec.get("aiTitle") or title
                    continue
                if t not in ("user", "assistant") or rec.get("isSidechain"):
                    continue
                ts = parse_ts(rec.get("timestamp"))
                if ts is None:
                    continue
                if ts < start:
                    before = True
                    continue
                if ts >= end:
                    continue
                if s is None:
                    s = sessions.setdefault(f.stem, {
                        "id": f.stem, "transcript": str(f), "cwd": rec.get("cwd") or "",
                        "branches": [], "first": ts, "last": ts, "prompts": [], "notes": [],
                        "tools": Counter(), "details": [], "files": [], "prs": [], "commits": [],
                    })
                s["first"] = min(s["first"], ts)
                s["last"] = max(s["last"], ts)
                br = rec.get("gitBranch")
                if br and br not in s["branches"]:
                    s["branches"].append(br)
                msg = rec.get("message") or {}
                content = msg.get("content")
                if t == "user":
                    ps = rec.get("promptSource")
                    if ps and ps != "system" and not rec.get("isMeta"):
                        txt = user_prompt_text(content)
                        if txt:
                            s["prompts"].append({"ts": ts, "line": lineno, "uuid": rec.get("uuid"),
                                                 "text": redact(txt)})
                    elif isinstance(content, list):
                        for b in content:
                            if isinstance(b, dict) and b.get("type") == "tool_result":
                                rt = result_text(b.get("content"))
                                for u in PR_URL.findall(rt):
                                    if u not in s["prs"]:
                                        s["prs"].append(u)
                                for c in COMMIT_LINE.findall(rt):
                                    if c not in s["commits"]:
                                        s["commits"].append(c)
                elif t == "assistant" and isinstance(content, list):
                    for b in content:
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "text" and b.get("text", "").strip():
                            s["notes"].append(redact(b["text"].strip()[:NOTE_KEEP]))
                        elif b.get("type") == "tool_use":
                            name = b.get("name", "?")
                            s["tools"][name] += 1
                            inp = b.get("input") or {}
                            fp = inp.get("file_path") or inp.get("notebook_path") if isinstance(inp, dict) else None
                            if name in ("Write", "Edit", "MultiEdit", "NotebookEdit") and fp:
                                if fp not in s["files"]:
                                    s["files"].append(fp)
                            det = tool_detail(name, inp)
                            if det and len(s["details"]) < TOOL_DETAILS_PER_SESSION:
                                s["details"].append(redact(det))
        if s is not None:
            s["title"] = title or ""
            s["continued"] = before
    out = sorted(sessions.values(), key=lambda x: x["first"])
    return {"date": day.isoformat(), "sessions": out}


# --- model ------------------------------------------------------------------------

def read_prompt(name: str) -> str:
    return (PROMPTS / name).read_text(encoding="utf-8")


def extract_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```\s*$", "", text)
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j < i:
        raise ValueError("modelin cevabında JSON yok")
    return json.loads(text[i:j + 1])


def ask_model(prompt: str, model: str, fake: dict | None = None) -> dict:
    if FAKE_MODEL:
        return fake if fake is not None else {}
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, HAFIZA_JOB="1")
    cmd = [CLAUDE_BIN, "-p", "--model", model, "--output-format", "json", "--tools", "",
           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}']
    last_err = None
    for attempt in (1, 2):
        try:
            p = subprocess.run(cmd, input=prompt, text=True, capture_output=True, cwd=WORK_DIR,
                               env=env, timeout=TIMEOUT)
            if p.returncode != 0:
                raise RuntimeError(f"claude çıkış kodu {p.returncode}: {p.stderr.strip()[:300]}")
            outer = json.loads(p.stdout)
            if outer.get("is_error") or not isinstance(outer.get("result"), str):
                raise RuntimeError(f"claude hata döndü: {str(outer.get('result'))[:300]}")
            return extract_json(outer["result"])
        except Exception as e:  # bir kez yeniden dene
            last_err = e
            log(f"model çağrısı başarısız (deneme {attempt}): {e}")
    raise RuntimeError(f"model çağrısı iki kez başarısız: {last_err}")


# --- günlük ------------------------------------------------------------------------

def hhmm(ts: dt.datetime) -> str:
    return ts.astimezone(TZ).strftime("%H:%M")


def session_for_model(s: dict) -> str:
    lines = [f"OTURUM {s['id']}",
             f"başlık: {s['title'] or '-'}",
             f"dizin: {tilde(s['cwd'])} · dal: {', '.join(s['branches']) or '-'}",
             f"saat: {hhmm(s['first'])}-{hhmm(s['last'])}" + (" (önceki günden sürüyor)" if s["continued"] else "")]
    if not s["prompts"]:
        lines.append("KULLANICI: (bu gün yazılmış söz yok; başsız ya da süren oturum)")
    for p in s["prompts"]:
        lines.append(f"KULLANICI {hhmm(p['ts'])}: {p['text'][:PROMPT_MODEL_MAX]}")
    notes = s["notes"]
    if len(notes) > NOTES_PER_SESSION:
        notes = notes[:4] + ["…"] + notes[-(NOTES_PER_SESSION - 5):]
    notes = [n[:LAST_NOTE_MAX] if i >= len(notes) - 2 else n[:NOTE_MAX] for i, n in enumerate(notes)]
    for n in notes:
        lines.append(f"AJAN: {n}")
    if s["details"]:
        lines.append("ARAÇ AYRINTISI: " + " | ".join(s["details"]))
    if s["tools"]:
        lines.append("ARAÇLAR: " + ", ".join(f"{k} {v}" for k, v in s["tools"].most_common()))
    if s["files"]:
        lines.append("DOSYALAR: " + ", ".join(tilde(x) for x in s["files"][:30]))
    if s["prs"]:
        lines.append("PR: " + ", ".join(s["prs"]))
    if s["commits"]:
        lines.append("COMMIT: " + ", ".join(s["commits"]))
    return "\n".join(lines)


def summarize_day(day: dt.date, sessions: list[dict]) -> tuple[str, dict]:
    if not sessions:
        return "Bu gün kayda geçen oturum yok.", {}
    template = read_prompt("gunluk.md")
    batches, cur, size = [], [], 0
    for s in sessions:
        block = session_for_model(s)
        if cur and size + len(block) > BATCH_CHARS:
            batches.append(cur)
            cur, size = [], 0
        cur.append((s, block))
        size += len(block)
    if cur:
        batches.append(cur)
    per_session: dict = {}
    day_parts = []
    for i, batch in enumerate(batches, 1):
        ids = [s["id"] for s, _ in batch]
        body = "\n\n".join(b for _, b in batch)
        prompt = (template.replace("{{TARIH}}", fmt_day(day))
                  .replace("{{PARCA}}", f"{i}/{len(batches)}")
                  .replace("{{OTURUMLAR}}", body))
        fake = {"gun_ozeti": f"(deneme) {len(ids)} oturum.",
                "oturumlar": {x: {"ne_yapildi": "(deneme özeti)", "kararlar": [], "dersler": [],
                                  "acik_kalanlar": []} for x in ids}}
        res = ask_model(prompt, MODEL_DAILY, fake)
        got = res.get("oturumlar") or {}
        for x in ids:
            if isinstance(got.get(x), dict):
                per_session[x] = got[x]
        if res.get("gun_ozeti"):
            day_parts.append(str(res["gun_ozeti"]).strip())
    if len(day_parts) == 1:
        day_summary = day_parts[0]
    else:
        joined = "\n".join(f"- {p}" for p in day_parts)
        prompt = read_prompt("gun-ozeti.md").replace("{{TARIH}}", fmt_day(day)).replace("{{PARCALAR}}", joined)
        day_summary = str(ask_model(prompt, MODEL_DAILY, {"gun_ozeti": joined}).get("gun_ozeti") or joined).strip()
    return day_summary, per_session


def _list(v) -> list[str]:
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str) and v.strip():
        return [v.strip()]
    return []


def quote_block(text: str) -> str:
    return "\n".join("> " + ln if ln.strip() else ">" for ln in text.splitlines())


def render_daily(day: dt.date, h: dict, day_summary: str, per: dict, model: str) -> str:
    ss = h["sessions"]
    n_prompts = sum(len(s["prompts"]) for s in ss)
    out = [f"# Günlük kayıt · {fmt_day(day)}",
           f"<!-- hafiza:gunluk v1 · tarih: {day.isoformat()} · oturum: {len(ss)} · söz: {n_prompts} · "
           + (f"makine: {MAKINE} · dilim: {TZ.key} · " if MAKINE else "") +
           f"üretildi: {now_local().isoformat(timespec='seconds')} · model: {model} -->",
           "",
           "> Kayıpsız katman: bir kez yazılır, değiştirilmez. Söylediklerin aynen durur; "
           "ajanın yaptıkları özetlenir, tam metin her oturumun transkriptindedir.",
           "",
           "## Günün özeti",
           "",
           day_summary.strip() or "(özet üretilemedi)",
           "",
           f"## Oturumlar ({len(ss)})",
           ""]
    for i, s in enumerate(ss, 1):
        m = per.get(s["id"]) or {}
        title = s["title"] or (s["prompts"][0]["text"].splitlines()[0][:70] if s["prompts"] else "Başsız oturum")
        span = f"{hhmm(s['first'])}-{hhmm(s['last'])}" + (" (önceki günden sürüyor)" if s["continued"] else "")
        out.append(f"### {i}. {title}")
        out.append("")
        out.append(f"- **Saat:** {span} · **Dizin:** `{tilde(s['cwd']) or '-'}`"
                   + (f" · **Dal:** `{', '.join(s['branches'])}`" if s["branches"] else ""))
        out.append(f"- **Oturum:** `{s['id']}` · **Transkript:** `{tilde(s['transcript'])}`")
        out.append(f"- **Ne yapıldı:** {str(m.get('ne_yapildi') or '(özet üretilemedi; transkripte bak)').strip()}")
        for key, label in (("kararlar", "Kararlar"), ("dersler", "Dersler"), ("acik_kalanlar", "Açık kalanlar")):
            items = _list(m.get(key))
            if len(items) == 1:
                out.append(f"- **{label}:** {items[0]}")
            elif items:
                out.append(f"- **{label}:**")
                out.extend(f"  - {x}" for x in items)
        if s["prs"]:
            out.append("- **PR:** " + ", ".join(s["prs"]))
        if s["commits"]:
            out.append("- **Commit:** " + ", ".join(f"`{c}`" for c in s["commits"]))
        if s["files"]:
            shown = [f"`{tilde(x)}`" for x in s["files"][:15]]
            more = f" (+{len(s['files']) - 15})" if len(s["files"]) > 15 else ""
            out.append("- **Dokunulan dosyalar:** " + ", ".join(shown) + more)
        if s["tools"]:
            out.append("- **Araçlar:** " + " · ".join(f"{k} {v}" for k, v in s["tools"].most_common(8)))
        out.append("")
        out.append(f"#### Söylediklerin ({len(s['prompts'])}, aynen)")
        out.append("")
        if not s["prompts"]:
            out.append("_Bu gün yazılmış söz yok._")
            out.append("")
        for p in s["prompts"]:
            text = p["text"]
            if len(text) > PROMPT_VERBATIM_MAX:
                text = text[:PROMPT_VERBATIM_MAX] + f"\n… [kısaltıldı; tam metin transkriptin {p['line']}. satırında]"
            out.append(quote_block(f"**{hhmm(p['ts'])}**\n{text}"))
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def replace_keeping(path: Path, text: str, what: str) -> None:
    """Kaydı yeniden yazar; eskisi .onceki-<an> adıyla yanında kalır.

    Eski dosya önce ikinci bir adla bağlanır, yenisi sonra tek adımda yerine taşınır:
    yarıda kesilen koşu kaydı adsız bırakmaz."""
    if os.path.lexists(path):
        stamp = f"{now_local():%Y%m%d%H%M%S}"
        n = 1
        while True:
            backup = path.with_name(f"{path.name}.onceki-{stamp}" + (f"-{n}" if n > 1 else ""))
            try:
                os.link(path, backup, follow_symlinks=False)
                break
            except FileExistsError:
                n += 1
        log(f"eski {what} {backup.name} olarak saklandı")
    write_atomic(path, text, once=False)


def valid_day(name: str) -> bool:
    """YYYY-AA-GG.md biçiminde ve gerçek bir takvim günü mü?"""
    if not DAILY_NAME.match(name):
        return False
    try:
        dt.date.fromisoformat(name[:-3])
        return True
    except ValueError:
        return False


def daily_path(day: dt.date) -> Path:
    return DAILY_DIR / f"{day.isoformat()}.md"


def check_daily(text: str, h: dict) -> None:
    """Kayıpsızlık şartı: her oturum ve her söz dosyada olmalı."""
    n_sessions = len(re.findall(r"^### \d+\. ", text, re.M))
    if n_sessions != len(h["sessions"]):
        raise AssertionError(f"oturum sayısı tutmuyor: dosyada {n_sessions}, hasatta {len(h['sessions'])}")
    for s in h["sessions"]:
        if f"`{s['id']}`" not in text:
            raise AssertionError(f"oturum dosyada yok: {s['id']}")
    n_prompts = len(re.findall(r"^> \*\*\d\d:\d\d\*\*$", text, re.M))
    want = sum(len(s["prompts"]) for s in h["sessions"])
    if n_prompts != want:
        raise AssertionError(f"söz sayısı tutmuyor: dosyada {n_prompts}, hasatta {want}")


def make_daily(day: dt.date, force: bool = False) -> Path:
    path = daily_path(day)
    if path.exists() and not force:
        raise FileExistsError(str(path))
    h = harvest(day)
    summary, per = summarize_day(day, h["sessions"])
    text = render_daily(day, h, summary, per, "deneme" if FAKE_MODEL else MODEL_DAILY)
    check_daily(text, h)
    if force:
        replace_keeping(path, text, "günlük")
    else:
        write_atomic(path, text, once=True)
    log(f"günlük yazıldı: {tilde(path)} ({len(h['sessions'])} oturum)")
    return path


# --- haftalık ve aylık ------------------------------------------------------------

def strip_verbatim(md: str) -> str:
    """Model girdisi için günlükten söz bloklarını çıkar (özetler ve bağlantılar kalır)."""
    return re.sub(r"^#### Söylediklerin.*?(?=^### |\Z)", "", md, flags=re.S | re.M)


def _refs(v, allowed: set[str]) -> list[str]:
    return [x for x in _list(v) if x in allowed]


def render_rollup_common(out: list[str], res: dict, ref_key: str, allowed: set[str], link) -> None:
    """Kaynağı gösterilemeyen satır yazılmaz. Model hiçbir satırda geçerli kaynak
    göstermediyse (örneğin kimlik biçimini tutturamadıysa) boş bir özet yazmak
    yerine hata verir."""
    topics = res.get("konular") or []
    out += ["## Konular", ""]
    n = 0
    dropped = 0
    for t in topics:
        if not isinstance(t, dict):
            continue
        refs = _refs(t.get(ref_key), allowed)
        if not refs:
            dropped += 1
            continue
        n += 1
        out.append(f"### {str(t.get('baslik') or 'Konu').strip()}")
        out.append("")
        out.append(str(t.get("ozet") or "").strip())
        out.append("")
        out.append("Kaynak: " + ", ".join(link(r) for r in refs))
        out.append("")
    if n == 0:
        out += ["_Birleştirilecek konu yok._", ""]
    out += ["## Tekrar eden dersler: terfi önerileri", "",
            "> Öneridir, uygulanmış değildir. Uygun görülen ders kurala, skill'e, hook'a ya da teste terfi eder.", ""]
    k = 0
    for p in res.get("terfi_onerileri") or []:
        if not isinstance(p, dict):
            continue
        refs = _refs(p.get(ref_key), allowed)
        if not refs:
            dropped += 1
            continue
        k += 1
        out.append(f"- **{str(p.get('ders') or '').strip()}** · öneri: {str(p.get('basamak') or '?').strip()} · "
                   f"{str(p.get('gerekce') or '').strip()} · kaynak: " + ", ".join(link(r) for r in refs))
    if k == 0:
        out.append("_Bu dönemde tekrar eden ders yok._")
    out += ["", "## Açık kalanlar", ""]
    m = 0
    for a in res.get("acik_kalanlar") or []:
        if not isinstance(a, dict):
            continue
        refs = _refs(a.get(ref_key) or a.get("kaynak"), allowed)
        if not refs:
            dropped += 1
            continue
        m += 1
        out.append(f"- {str(a.get('is') or '').strip()} · " + ", ".join(link(r) for r in refs))
    if m == 0:
        out.append("_Açık kalan iş kaydı yok._")
    out.append("")
    if dropped:
        log(f"kaynağı listede olmayan {dropped} satır yazılmadı")
        if n + k + m == 0:
            raise RuntimeError(f"model hiçbir satırda geçerli kaynak göstermedi ({dropped} satır atıldı); özet yazılmadı")


# --- kaynaklar: bir haftanın günlükleri (bu makine ve uydular) ----------------------

HDR_DAILY = re.compile(r"^<!-- hafiza:gunluk v1 · tarih: (\d{4}-\d\d-\d\d) · (.*?)-->$", re.M)
HDR_SOURCES = re.compile(r"^<!-- hafiza:kaynak · kaynaklar: (.*?) · iz: ([0-9a-f]{16}) -->$", re.M)
HDR_STAMP = re.compile(r"· üretildi: (\S+)")


def is_regular(path: Path) -> bool:
    """Bağ olmayan, tek adlı sıradan dosya mı? Bağ izlenmez."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1


def daily_header(text: str) -> dict | None:
    m = HDR_DAILY.search(text[:2000])
    if not m:
        return None
    rest = m.group(2)

    def field(name: str) -> str | None:
        f = re.search(rf"(?:^|· ){name}: (\S+)", rest)
        return f.group(1) if f else None

    n = field("oturum")
    return {"tarih": m.group(1), "makine": field("makine"), "dilim": field("dilim"),
            "oturum": int(n) if n and n.isdigit() else 0}


def remote_copy_problem(text: str, day: str, machine: str) -> str | None:
    """Uzak günlük kopyası bu güne ve bu makineye mi ait? Değilse sebebi döner.
    Makine ve dilim yazmayan eski günlük, durduğu makinenin günlüğü sayılır."""
    if not valid_day(day + ".md"):
        return "ad gerçek bir takvim günü değil"
    h = daily_header(text)
    if h is None:
        return "hafiza günlük başlığı yok"
    if h["tarih"] != day:
        return f"başlıktaki tarih ({h['tarih']}) dosya adını tutmuyor"
    if h["makine"] not in (None, machine):
        return f"başlıktaki makine ({h['makine']}) dizin adını tutmuyor"
    return None


def remote_copies(machine: str) -> list[Path]:
    d = REMOTE_DIR / machine / "gunluk"
    return sorted(p for p in d.glob("????-??-??.md") if valid_day(p.name)) if d.is_dir() else []


def week_sources(week_id: str) -> list[dict]:
    """Haftanın birleştirilecek günlükleri. 'ana' rolünde kimlik gün@makine, yoksa gün."""
    ana = CUR.rol == "ana"
    out = []
    for d in week_days(week_id):
        k = d.isoformat()
        p = daily_path(d)
        if p.exists():
            text = p.read_text(encoding="utf-8")
            if (daily_header(text) or {}).get("dilim") in (None, TZ.key):  # başka dilimle kesilmiş gün birleştirilmez
                out.append({"ref": f"{k}@{MAKINE}" if ana else k, "day": k, "makine": MAKINE if ana else None,
                            "rel": f"../gunluk/{k}.md", "text": text})
        if not ana:
            continue
        for u in CUR.uydular:
            rp = REMOTE_DIR / u["ad"] / "gunluk" / f"{k}.md"
            if not is_regular(rp):
                continue
            text = rp.read_text(encoding="utf-8", errors="replace")
            if remote_copy_problem(text, k, u["ad"]):
                continue
            if (daily_header(text) or {}).get("dilim") not in (None, TZ.key):
                continue  # başka saat dilimiyle kesilmiş gün birleştirilmez; status söyler
            out.append({"ref": f"{k}@{u['ad']}", "day": k, "makine": u["ad"],
                        "rel": f"../uzak/{u['ad']}/gunluk/{k}.md", "text": text})
    return out


def fingerprint(sources: list[dict]) -> str:
    h = hashlib.sha256()
    for s in sorted(sources, key=lambda x: x["ref"]):
        h.update(f"{s['ref']}\0{hashlib.sha256(s['text'].encode('utf-8')).hexdigest()}\n".encode())
    return h.hexdigest()[:16]


def weekly_stale(week_id: str) -> bool:
    """Haftalık yazıldıktan sonra kaynakları değişti mi (geç gelen ya da yeniden üretilen günlük)?"""
    p = weekly_path(week_id)
    if CUR.rol != "ana" or not p.exists():
        return False
    src = week_sources(week_id)
    if not src:
        return False
    m = HDR_SOURCES.search(p.read_text(encoding="utf-8")[:4000])
    if m:
        return m.group(2) != fingerprint(src)
    return any(s["makine"] != MAKINE for s in src)  # kaynak yazmayan eski haftalık yalnız bu makineyi görmüştü


def generated_at(path: Path) -> dt.datetime | None:
    try:
        m = HDR_STAMP.search(path.read_text(encoding="utf-8")[:2000])
        return dt.datetime.fromisoformat(m.group(1)) if m else None
    except (OSError, ValueError):
        return None


def monthly_stale(month_id: str) -> bool:
    """Kaynak haftalıklarından biri aylıktan sonra yeniden üretildi mi?"""
    mp = monthly_path(month_id)
    if CUR.rol != "ana" or not mp.exists():
        return False
    made = generated_at(mp)
    if made is None:
        return False
    stamps = [generated_at(weekly_path(w)) for w in month_weeks(month_id) if weekly_path(w).exists()]
    return any(s is not None and s > made for s in stamps)


def weekly_path(week_id: str) -> Path:
    return WEEKLY_DIR / f"{week_id}.md"


def refuse_on_satellite(what: str) -> None:
    if CUR.rol == "uydu":
        raise RuntimeError(f"bu makine uydu: {what} ana makinede üretilir ve buraya gönderilir")


def make_weekly(week_id: str, force: bool = False) -> Path:
    refuse_on_satellite("haftalık")
    path = weekly_path(week_id)
    if path.exists() and not force:
        raise FileExistsError(str(path))
    days = week_days(week_id)
    ana = CUR.rol == "ana"
    src = week_sources(week_id)
    if not src:
        raise RuntimeError(f"{week_id} için hiç günlük yok")
    by_ref = {s["ref"]: s for s in src}
    by_day: dict[str, list[dict]] = {}
    for s in src:
        by_day.setdefault(s["day"], []).append(s)
    refs = sorted(by_ref)
    corpus = "\n\n".join(f"=== GÜNLÜK {r} ===\n{strip_verbatim(by_ref[r]['text'])}" for r in refs)
    prompt = (read_prompt("haftalik.md").replace("{{HAFTA}}", week_id)
              .replace("{{KAYNAK_BICIMI}}", "YYYY-AA-GG@makine" if ana else "YYYY-AA-GG")
              .replace("{{GUNLER}}", ", ".join(refs)).replace("{{GUNLUKLER}}", corpus))
    fake = {"gunler": {k: "(deneme) gün özeti." for k in by_day},
            "konular": [{"baslik": "Deneme konusu", "ozet": "(deneme)", "gunler": refs[:2]}],
            "terfi_onerileri": [], "acik_kalanlar": []}
    res = ask_model(prompt, MODEL_ROLLUP, fake)

    def link(r: str) -> str:
        s = by_ref[r]
        label = short_day(dt.date.fromisoformat(s["day"])) + (f"@{s['makine']}" if ana else "")
        return f"[{label}]({s['rel']})"

    first, last = days[0], days[-1]
    out = [f"# Haftalık özet · {week_id} ({first.day} {MONTH_TR[first.month - 1]} - {last.day} {MONTH_TR[last.month - 1]} {last.year})",
           f"<!-- hafiza:haftalik v1 · hafta: {week_id} · kaynak günlük: {len(by_day)}/7 · "
           f"üretildi: {now_local().isoformat(timespec='seconds')} · model: {'deneme' if FAKE_MODEL else MODEL_ROLLUP} -->"]
    if ana:
        out.append(f"<!-- hafiza:kaynak · kaynaklar: {', '.join(refs)} · iz: {fingerprint(src)} -->")
    out += ["",
            f"> Türetilmiş katman: elle düzenlenmez, günlüklerden yeniden üretilir "
            f"(`hafiza.sh weekly --week {week_id} --force`). Her satır dayandığı günlüğü gösterir.",
            "", "## Gün gün", ""]
    gunler = res.get("gunler") or {}
    for d in days:
        k = d.isoformat()
        if k in by_day:
            total = sum((daily_header(s["text"]) or {}).get("oturum", 0) for s in by_day[k])
            cnt = f" · {total} oturum" if total else ""
            links = ", ".join(f"[{s['makine']}]({s['rel']})" for s in by_day[k]) if ana else f"[günlük](../gunluk/{k}.md)"
            out.append(f"- **{short_day(d)}** ({links}){cnt}: "
                       f"{str(gunler.get(k) or '(özet üretilemedi; günlüğe bak)').strip()}")
        else:
            out.append(f"- **{short_day(d)}**: kayıt yok.")
    out.append("")
    render_rollup_common(out, res, "gunler", set(refs), link)
    if force:
        replace_keeping(path, "\n".join(out).rstrip() + "\n", "haftalık")
    else:
        write_atomic(path, "\n".join(out).rstrip() + "\n", once=True)
    log(f"haftalık yazıldı: {tilde(path)} ({len(src)} günlük)")
    return path


def monthly_path(month_id: str) -> Path:
    return MONTHLY_DIR / f"{month_id}.md"


def make_monthly(month_id: str, force: bool = False) -> Path:
    refuse_on_satellite("aylık")
    path = monthly_path(month_id)
    if path.exists() and not force:
        raise FileExistsError(str(path))
    weeks = month_weeks(month_id)
    present = {w: weekly_path(w).read_text(encoding="utf-8") for w in weeks if weekly_path(w).exists()}
    if not present:
        raise RuntimeError(f"{month_id} için hiç haftalık yok")
    corpus = "\n\n".join(f"=== HAFTALIK {k} ===\n{v}" for k, v in sorted(present.items()))
    prompt = (read_prompt("aylik.md").replace("{{AY}}", month_id)
              .replace("{{HAFTALAR}}", ", ".join(sorted(present))).replace("{{HAFTALIKLAR}}", corpus))
    fake = {"haftalar": {k: "(deneme) hafta özeti." for k in present},
            "konular": [{"baslik": "Deneme konusu", "ozet": "(deneme)", "haftalar": sorted(present)[:2]}],
            "terfi_onerileri": [], "acik_kalanlar": []}
    res = ask_model(prompt, MODEL_ROLLUP, fake)
    allowed = set(present)

    def link(r: str) -> str:
        return f"[{r}](../haftalik/{r}.md)"

    y, m = map(int, month_id.split("-"))
    out = [f"# Aylık özet · {MONTH_TR[m - 1]} {y}",
           f"<!-- hafiza:aylik v1 · ay: {month_id} · kaynak haftalık: {len(present)}/{len(weeks)} · "
           f"üretildi: {now_local().isoformat(timespec='seconds')} · model: {'deneme' if FAKE_MODEL else MODEL_ROLLUP} -->",
           "",
           f"> Türetilmiş katman: elle düzenlenmez, haftalıklardan yeniden üretilir "
           f"(`hafiza.sh monthly --month {month_id} --force`). Her satır dayandığı haftalığı gösterir.",
           "", "## Hafta hafta", ""]
    haftalar = res.get("haftalar") or {}
    for w in weeks:
        if w in present:
            out.append(f"- **{w}** ([haftalık](../haftalik/{w}.md)): "
                       f"{str(haftalar.get(w) or '(özet üretilemedi; haftalığa bak)').strip()}")
        else:
            out.append(f"- **{w}**: kayıt yok.")
    out.append("")
    render_rollup_common(out, res, "haftalar", allowed, link)
    if force:
        replace_keeping(path, "\n".join(out).rstrip() + "\n", "aylık")
    else:
        write_atomic(path, "\n".join(out).rstrip() + "\n", once=True)
    log(f"aylık yazıldı: {tilde(path)} ({len(present)} haftalık)")
    return path


# --- taşıma: ana makine uydularla konuşur (ssh + rsync, dış servis yok) -------------
# Bağlantıyı yalnız ana makine başlatır. Uzak makineye giden her yol ayarda biçim
# denetiminden geçmiştir ve yine de tırnaklanır; uzaktan gelen her ad biçim
# denetiminden, her dosya bağ ve başlık denetiminden geçer.

HASH_LINE = re.compile(r"^([0-9a-f]{64}) [ *](\S+)$")
BIG_LINE = re.compile(r"^BUYUK (\S+)$")
# Sınırı aşan dosyanın özeti alınmaz, adı BUYUK diye bildirilir: içerik hiç aktarılmaz.
HASH_LOOP = ('command -v sha256sum >/dev/null 2>&1 || command -v shasum >/dev/null 2>&1 || exit 97; '
             'for f in {globs}; do if [ -f "$f" ] && [ ! -L "$f" ]; then '
             'if [ "$(wc -c < "$f")" -gt {max} ]; then echo "BUYUK $f"; '
             'else sha256sum "$f" 2>/dev/null || shasum -a 256 "$f" || exit 98; fi; fi; done')


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run_remote(host: str, script: str) -> str:
    # Liste biçiminde argüman, kabuk yok; host ayarda HOST_RE'den geçmiştir (tire ile başlayamaz).
    p = subprocess.run(SSH + SSH_OPTS + [host, script], capture_output=True, text=True, timeout=REMOTE_TIMEOUT)
    if p.returncode != 0:
        raise RuntimeError(f"ssh {host} çıkış kodu {p.returncode}: {p.stderr.strip()[:300]}")
    return p.stdout


def run_rsync(args: list[str]) -> None:
    cmd = ["rsync", "--timeout=60", "-e", " ".join(shlex.quote(x) for x in SSH + SSH_OPTS)] + args
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=REMOTE_TIMEOUT)
    if p.returncode != 0:
        raise RuntimeError(f"rsync çıkış kodu {p.returncode}: {p.stderr.strip()[:300]}")


def remote_hashes(host: str, base: str, patterns: dict[str, re.Pattern]) -> tuple[dict[str, str], list[str]]:
    """Uzak dizindeki kayıtların özetleri ve sınırı aşan adlar. patterns: glob -> o globun
    kabul ettiği ad biçimi. Bağlar listeye girmez; biçimi tutmayan ad yok sayılır."""
    script = f"cd {shlex.quote(base)} && " + HASH_LOOP.format(globs=" ".join(patterns), max=REMOTE_FILE_MAX)

    def known(rel: str) -> bool:
        for glob, name_re in patterns.items():
            d = glob.rsplit("/", 1)[0] + "/" if "/" in glob else ""
            if rel.startswith(d) and name_re.match(rel[len(d):]):
                return True
        return False

    out, big = {}, []
    for line in run_remote(host, script).splitlines():
        m = HASH_LINE.match(line.strip())
        if m and known(m.group(2)):
            out[m.group(2)] = m.group(1)
            continue
        m = BIG_LINE.match(line.strip())
        if m and known(m.group(1)):
            big.append(m.group(1))
    return out, big


def private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def read_plain(path: Path) -> bytes | None:
    """Sıradan dosyayı bağ izlemeden okur; bağ, çok adlı ya da aşırı büyük dosyada None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > REMOTE_FILE_MAX:
            return None
        return f.read()


def pull_dailies(u: dict) -> str:
    """Uydunun günlüklerini kayitlar/uzak/<uydu>/gunluk altına alır. Var olan kopyanın
    üzerine yazmaz; uydu bir günü yeniden ürettiyse eski kopya .onceki-* olarak kalır.
    Alınmayan dosya varsa alınabilenler alınır, sonra iş hata verir: eksik gün sessiz kalmaz."""
    ad, host = u["ad"], u["ssh"]
    base = f"{u['yol']}/kayitlar/gunluk"
    remote, big = remote_hashes(host, base, {"????-??-??.md": DAILY_NAME})
    rejected = [f"{n} (çok büyük)" for n in big]
    dest = REMOTE_DIR / ad / "gunluk"
    for d in (REMOTE_DIR, REMOTE_DIR / ad, dest):
        private_dir(d)
    need = []
    for name, digest in sorted(remote.items()):
        if not valid_day(name):
            rejected.append(f"{name} (ad gerçek bir takvim günü değil)")
            continue
        have = read_plain(dest / name)
        if have is None or sha256(have) != digest:
            need.append(name)
    taken = changed = 0
    if need:
        private_dir(WORK_DIR)
        tmp = Path(tempfile.mkdtemp(prefix="cekim-", dir=WORK_DIR))
        try:
            (tmp / "liste").write_text("\n".join(need) + "\n", encoding="utf-8")
            private_dir(tmp / "gelen")
            run_rsync([f"--files-from={tmp / 'liste'}", f"{host}:{base}/", f"{tmp / 'gelen'}/"])
            for name in need:
                data = read_plain(tmp / "gelen" / name)
                if data is None or sha256(data) != remote[name]:
                    rejected.append(f"{name} (bağ, çok büyük ya da aktarım sırasında değişti)")
                    continue
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    rejected.append(f"{name} (metin değil)")
                    continue
                problem = remote_copy_problem(text, name[:-3], ad)
                if problem:
                    rejected.append(f"{name} ({problem})")
                    continue
                target = dest / name
                if os.path.lexists(target):
                    if not is_regular(target):
                        rejected.append(f"{name} (buradaki kopya sıradan dosya değil)")
                        continue
                    log(f"{book_label()}{ad}: {name} uyduda yeniden üretilmiş; haftası bayat sayılır")
                    replace_keeping(target, text, "uzak günlük")
                    changed += 1
                else:
                    write_atomic(target, text, once=True)
                taken += 1
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    detail = f"{len(remote)} günlük, " + (f"{taken} alındı" if need else "yeni yok") \
        + (f" ({changed} yeniden üretilmiş)" if changed else "")
    if rejected:
        raise RuntimeError(f"{detail}; {len(rejected)} dosya alınmadı: " + ", ".join(rejected[:8]))
    return detail


LINK_DAILY = re.compile(r"\]\(\.\./(?:uzak/([a-z0-9][a-z0-9_-]*)/)?gunluk/(\d{4}-\d\d-\d\d\.md)\)")
STAGE_DIR = ".hafiza-gelen"


def localize(text: str, me: str, recipient: str) -> str:
    """Haftalıktaki günlük bağlantılarını alıcı makinenin yerleşimine çevirir: alıcının
    kendi günlüğü gunluk/ altında, bu makineninki orada uzak/<bu makine>/ altındadır."""
    def sub(m: re.Match) -> str:
        owner = m.group(1) or me
        where = "gunluk" if owner == recipient else f"uzak/{owner}/gunluk"
        return f"](../{where}/{m.group(2)})"
    return LINK_DAILY.sub(sub, text)


def push_records(u: dict) -> str:
    """Birleşik özetleri, bu makinenin ve öteki uyduların günlüklerini uyduya gönderir
    (özetin gösterdiği her kaynak alıcıda açılabilsin diye). Dosyalar önce uyduda gizli
    bir hazırlık dizinine iner, sonra tek bir komutla yerlerine taşınır: yarıda kesilen
    gönderim uydudaki kaydı yerinden etmez. Uyduda farklı duran dosya silinmez,
    .onceki-* adıyla yanında kalır."""
    ad, host = u["ad"], u["ssh"]
    base = f"{u['yol']}/kayitlar"
    sources = [("haftalik", WEEKLY_DIR, WEEKLY_NAME), ("aylik", MONTHLY_DIR, MONTHLY_NAME),
               (f"uzak/{MAKINE}/gunluk", DAILY_DIR, DAILY_NAME)]
    sources += [(f"uzak/{o['ad']}/gunluk", REMOTE_DIR / o["ad"] / "gunluk", DAILY_NAME)
                for o in CUR.uydular if o["ad"] != ad]
    outbox: dict[str, bytes] = {}
    for sub, d, name_re in sources:
        for p in sorted(d.iterdir()) if d.is_dir() else []:
            if not name_re.match(p.name) or (name_re is DAILY_NAME and not valid_day(p.name)):
                continue
            data = read_plain(p)
            if data is None:
                log(f"{book_label()}{ad}: {p.name} gönderilmedi (sıradan dosya değil)")
                continue
            if sub == "haftalik":
                data = localize(data.decode("utf-8"), MAKINE, ad).encode("utf-8")
            outbox[f"{sub}/{p.name}"] = data
    if not outbox:
        return "gönderilecek kayıt yok"
    q = shlex.quote
    subs = [x for x, _, _ in sources]
    private = sorted({"uzak"} | {x.rsplit("/", 1)[0] for x in subs if x.startswith("uzak/")}
                     | {x for x in subs if x.startswith("uzak/")})
    run_remote(host, f"umask 077; mkdir -p {q(base)} && cd {q(base)} && rm -rf {STAGE_DIR} && mkdir -p "
               + " ".join(q(x) for x in subs) + " && chmod 700 " + " ".join(q(x) for x in private))
    patterns = {"haftalik/????-W??.md": WEEKLY_NAME, "aylik/????-??.md": MONTHLY_NAME}
    patterns.update({f"{x}/????-??-??.md": DAILY_NAME for x in subs if x.startswith("uzak/")})
    remote, _ = remote_hashes(host, base, patterns)
    send = sorted(r for r, data in outbox.items() if remote.get(r) != sha256(data))
    if not send:
        return f"{len(outbox)} kayıt, yeni yok"
    private_dir(WORK_DIR)
    tmp = Path(tempfile.mkdtemp(prefix="gonderim-", dir=WORK_DIR))
    try:
        for r in send:
            f = tmp / "giden" / STAGE_DIR / r
            private_dir(f.parent)
            f.write_bytes(outbox[r])
            os.chmod(f, 0o600)  # kayıtlar yalnız sahibince okunur; -p bu izni uyduya taşır
        for d, _, _ in os.walk(tmp / "giden"):
            os.chmod(d, 0o700)  # -p ara dizinlerin iznini de taşır
        (tmp / "liste").write_text("\n".join(f"{STAGE_DIR}/{r}" for r in send) + "\n", encoding="utf-8")
        run_rsync(["-p", f"--files-from={tmp / 'liste'}", f"{tmp / 'giden'}/", f"{host}:{base}/"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # Yerine taşıma: var olan dosya önce boş bir .onceki-* adına alınır (önceki yedeğin üzerine yazılmaz).
    stamp = f"{now_local():%Y%m%d%H%M%S}"
    script = [f"cd {q(base)} || exit 1", "n=0",
              'yerles() { if [ -e "$1" ] || [ -L "$1" ]; then b="$1.onceki-' + stamp + '"; '
              'while [ -e "$b" ] || [ -L "$b" ]; do b="$b-1"; done; mv -- "$1" "$b" || exit 1; n=$((n+1)); fi; '
              f'mv -- "{STAGE_DIR}/$1" "$1" || exit 1; }}']
    script += [f"yerles {q(r)}" for r in send]
    script += [f"rm -rf {STAGE_DIR}", 'echo "SAKLANAN $n"']
    out = run_remote(host, "\n".join(script))
    kept = re.search(r"^SAKLANAN (\d+)$", out, re.M)
    if kept and int(kept.group(1)):
        log(f"{book_label()}{ad}: uyduda farklı duran {kept.group(1)} kayıt .onceki-{stamp} olarak saklandı")
    return f"{len(outbox)} kayıt, {len(send)} gönderildi"


def transport(what: str, u: dict, fn) -> None:
    """Ulaşılamayan uydu bu makinenin kendi işini durdurmaz: hata kayda ve duruma yazılır."""
    layer = f"uzak:{u['ad']}:" + ("cek" if what == "çekme" else "gonder")
    try:
        detail = fn(u)
        log(f"{book_label()}{what} {u['ad']}: {detail}")
        set_status(layer, True, f"{what}: {detail}")
    except Exception as e:
        log(f"HATA {book_label()}{what} {u['ad']}: {e}")
        set_status(layer, False, f"{what}: {e}")


# --- zamanlama: ne zaman ne beklenir -----------------------------------------------

def due_days(now: dt.datetime, catchup: int) -> list[dt.date]:
    today = now.date()
    sd = start_date()
    days = []
    for i in range(catchup, 0, -1):
        d = today - dt.timedelta(days=i)
        if sd and d < sd:
            continue
        if not daily_path(d).exists():
            days.append(d)
    return days


def last_complete_week(now: dt.datetime) -> str:
    monday = now.date() - dt.timedelta(days=now.weekday())
    return iso_week_id(monday - dt.timedelta(days=7))


def prev_month(now: dt.datetime) -> str:
    first = now.date().replace(day=1)
    p = first - dt.timedelta(days=1)
    return f"{p.year}-{p.month:02d}"


def month_complete(month_id: str, now: dt.datetime) -> bool:
    """Ayın son haftası bitmiş ve o haftanın haftalığı üretilebilir durumda mı?"""
    weeks = month_weeks(month_id)
    last_sunday = week_days(weeks[-1])[-1]
    return now.date() > last_sunday


def recent_weeks(now: dt.datetime, n: int) -> list[str]:
    monday = now.date() - dt.timedelta(days=now.weekday())
    return [iso_week_id(monday - dt.timedelta(days=7 * i)) for i in range(n, 0, -1)]


def warnings(now: dt.datetime) -> list[str]:
    w = []
    sd = start_date()
    if sd is None:
        return w
    uydu = CUR.rol == "uydu"
    y = now.date() - dt.timedelta(days=1)
    if now.hour >= 4 and y >= sd and not daily_path(y).exists():
        w.append(f"Dünün günlük kaydı yok ({y.isoformat()}). Gece işi çalışmamış olabilir: {tilde(LOG_DIR / 'hafiza.log')}")
    wk = last_complete_week(now)
    wk_end = week_days(wk)[-1]
    wait = dt.timedelta(days=SUMMARY_LATE_DAYS if uydu else 0)
    this_monday_5 = dt.datetime.combine(now.date() - dt.timedelta(days=now.weekday()), dt.time(5), TZ)
    if now >= this_monday_5 + wait and wk_end >= sd and not weekly_path(wk).exists():
        w.append(f"Geçen haftanın özeti ana makineden gelmedi ({wk})." if uydu
                 else f"Geçen haftanın özeti üretilmemiş ({wk}).")
    pm = prev_month(now)
    pm_last = dt.date.fromisoformat(pm + "-01").replace(day=28)
    if month_complete(pm, now) and pm_last >= sd \
            and (now.date() - week_days(month_weeks(pm)[-1])[-1]).days >= 2 + wait.days \
            and not monthly_path(pm).exists():
        w.append(f"Geçen ayın özeti ana makineden gelmedi ({pm})." if uydu
                 else f"Geçen ayın özeti üretilmemiş ({pm}).")
    if CUR.rol == "ana":
        for u in CUR.uydular:
            copies = remote_copies(u["ad"])
            newest = dt.date.fromisoformat(copies[-1].stem) if copies else None
            if newest is None:
                if (y - sd).days >= SATELLITE_SILENT_DAYS:
                    w.append(f"{u['ad']} makinesinden hiç günlük gelmedi.")
            elif (y - newest).days >= SATELLITE_SILENT_DAYS:
                w.append(f"{u['ad']} makinesinden {(y - newest).days} gündür günlük gelmiyor (son: {newest.isoformat()}).")
    st = load_status()
    for layer in ["gunluk", "haftalik", "aylik"] + sorted(k for k in st if k.startswith("uzak:")):
        e = st.get(layer) or {}
        if e.get("son_hata") and e.get("son_hata", "") > e.get("son_basari", ""):
            w.append(f"Son {layer} işi hata verdi ({e['son_hata'][:16]}): {e.get('hata', '')[:160]}")
    return [book_label() + x for x in w]


# --- komutlar ------------------------------------------------------------------------

BOOKS: list[Defter] = [CUR]


def each_book(a, fn) -> int:
    """Komutu seçilen defterde, defter seçilmediyse hepsinde sırayla koşar."""
    want = getattr(a, "defter", None)
    books = [d for d in BOOKS if want is None or d.ad == want]
    if not books:
        print(f"hafiza: '{want}' adında defter yok (ayar: {tilde(CONFIG_FILE)})", file=sys.stderr)
        return 2
    rc = 0
    for d in books:
        activate(d)
        rc = max(rc, fn(a))
    return rc


def cmd_harvest(a) -> int:
    day = dt.date.fromisoformat(a.date)
    h = harvest(day)
    if a.json:
        print(json.dumps(h, ensure_ascii=False, default=str, indent=1))
    else:
        ss = h["sessions"]
        print(f"{book_label()}{day}: oturum {len(ss)} · söz {sum(len(s['prompts']) for s in ss)} · "
              f"model girdisi {sum(len(session_for_model(s)) for s in ss)} karakter")
        for s in ss:
            print(f"  {hhmm(s['first'])}-{hhmm(s['last'])} {s['id'][:8]} söz {len(s['prompts']):3d} "
                  f"{tilde(s['cwd'])} · {s['title'][:60]}")
    return 0


def run_layer(layer: str, fn, *args) -> bool:
    try:
        p = fn(*args)
        set_status(layer, True, tilde(p))
        return True
    except FileExistsError as e:
        log(f"{layer}: zaten var, dokunulmadı: {tilde(str(e))}")
        return True
    except Exception as e:
        log(f"HATA {book_label()}{layer}: {e}\n{traceback.format_exc()}")
        set_status(layer, False, str(e))
        return False


def cmd_daily(a) -> int:
    if a.date:
        days = [dt.date.fromisoformat(a.date)]
    else:
        days = due_days(now_local(), a.catchup)
    ok = True
    for d in days:
        ok &= run_layer("gunluk", make_daily, d, a.force)
    if not days:
        log(f"{book_label()}günlük: yazılacak gün yok")
    return 0 if ok else 1


def cmd_weekly(a) -> int:
    wk = a.week or last_complete_week(now_local())
    return 0 if run_layer("haftalik", make_weekly, wk, a.force) else 1


def cmd_monthly(a) -> int:
    mo = a.month or prev_month(now_local())
    return 0 if run_layer("aylik", make_monthly, mo, a.force) else 1


def all_for_book(a) -> int:
    """Bir defterin gece işi. Sıra önemlidir: önce bu makinenin günlükleri (uyduya
    ulaşılamasa da yazılır), sonra uydulardan çekme, sonra özetler, en son gönderme."""
    now = now_local()
    log(f"--- hafiza all başlıyor {book_label()}(rol: {CUR.rol}) ---")
    if start_date() is None:
        START_FILE.parent.mkdir(parents=True, exist_ok=True)
        START_FILE.write_text(now.date().isoformat() + "\n")
        log(f"başlangıç tarihi yazıldı: {now.date()}")
    ok = True
    for d in due_days(now, a.catchup):
        ok &= run_layer("gunluk", make_daily, d, False)
    if CUR.rol == "uydu":
        log(f"--- hafiza all bitti {book_label()}({'tamam' if ok else 'HATA var'}; özetler ana makineden gelir) ---")
        return 0 if ok else 1
    ana = CUR.rol == "ana"
    if ana:
        for u in CUR.uydular:
            transport("çekme", u, pull_dailies)
    wk = last_complete_week(now)
    sd = start_date()
    if not weekly_path(wk).exists() and week_days(wk)[-1] >= sd and week_sources(wk):
        ok &= run_layer("haftalik", make_weekly, wk, False)
    if ana:
        for w in recent_weeks(now, REGEN_WEEKS):
            if weekly_stale(w):
                log(f"{book_label()}{w}: kaynak günlükler değişti, haftalık yeniden üretiliyor")
                ok &= run_layer("haftalik", make_weekly, w, True)
    pm = prev_month(now)
    if not monthly_path(pm).exists() and month_complete(pm, now):
        if all(weekly_path(w).exists() or week_days(w)[-1] < sd for w in month_weeks(pm)) \
                and any(weekly_path(w).exists() for w in month_weeks(pm)):
            ok &= run_layer("aylik", make_monthly, pm, False)
    if ana:
        # Yeniden üretim penceresi (beş hafta) bir önceki aydan da geriye uzanabilir.
        months = sorted({f"{d.year}-{d.month:02d}" for w in recent_weeks(now, REGEN_WEEKS)
                         for d in [week_days(w)[3]]} | {pm})
        for mo in months:
            if monthly_stale(mo):
                log(f"{book_label()}{mo}: kaynak haftalık yeniden üretildi, aylık yeniden üretiliyor")
                ok &= run_layer("aylik", make_monthly, mo, True)
    if ana:
        for u in CUR.uydular:
            transport("gönderme", u, push_records)
    log(f"--- hafiza all bitti {book_label()}({'tamam' if ok else 'HATA var'}) ---")
    return 0 if ok else 1


def locked(a, fn) -> int:
    """Gece işi ve elle taşıma aynı anda koşmaz: iki gönderim birbirinin üzerine yazmasın."""
    HAFIZA_HOME.mkdir(parents=True, exist_ok=True)
    fd = os.open(LOCK_FILE, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            log(f"hafiza {a.cmd}: başka bir koşu sürüyor, bu koşu bir şey yapmadan çıktı")
            return 0 if a.cmd == "all" else 1
        return each_book(a, fn)
    finally:
        os.close(fd)


def cmd_all(a) -> int:
    return locked(a, all_for_book)


def cmd_transport_locked(a) -> int:
    return locked(a, cmd_transport)


def cmd_transport(a) -> int:
    """Elle taşıma: gece işinin çekme ya da gönderme adımı, tek başına."""
    if CUR.rol != "ana":
        print(f"{book_label()}bu defterde rol '{CUR.rol}': bağlantıyı yalnız ana makine başlatır", file=sys.stderr)
        return 2 if a.defter is not None or len(BOOKS) == 1 else 0
    what, fn = ("çekme", pull_dailies) if a.cmd == "pull" else ("gönderme", push_records)
    for u in CUR.uydular:
        transport(what, u, fn)
    st = load_status()
    key = ":cek" if a.cmd == "pull" else ":gonder"
    failed = [k for k in st if k.startswith("uzak:") and k.endswith(key)
              and st[k].get("son_hata", "") > st[k].get("son_basari", "")]
    return 1 if failed else 0


def cmd_status(a) -> int:
    now = now_local()
    role = f" · rol: {CUR.rol}" + (f" · makine: {MAKINE}" if MAKINE else "") if CUR.rol != "tek" else ""
    print(f"{book_label()}kayıtlar: {tilde(RECORDS)} · başlangıç: {start_date() or '-'}{role}")
    if not CUR.hepsi and os.environ.get("HAFIZA_TRANSCRIPT_PREFIX"):
        print("  not: HAFIZA_TRANSCRIPT_PREFIX yok sayılıyor; kapsamı ayar.json'daki defterler belirliyor")
    for name, d in (("günlük", DAILY_DIR), ("haftalık", WEEKLY_DIR), ("aylık", MONTHLY_DIR)):
        files = sorted(p.name for p in d.glob("*.md")) if d.is_dir() else []
        print(f"  {name}: {len(files)} dosya" + (f", son: {files[-1]}" if files else ""))
    if CUR.rol == "ana":
        for u in CUR.uydular:
            copies = remote_copies(u["ad"])
            other_tz = sum(1 for p in copies
                           if (daily_header(p.read_text(encoding="utf-8", errors="replace")) or {}).get("dilim")
                           not in (None, TZ.key))
            print(f"  uzak günlük ({u['ad']}): {len(copies)} dosya" + (f", son: {copies[-1].name}" if copies else ""))
            if other_tz:
                print(f"  UYARI: {u['ad']} makinesinin {other_tz} günlüğü başka saat dilimiyle kesilmiş; birleştirilmiyor")
        auto = set(recent_weeks(now, REGEN_WEEKS))
        for p in sorted(WEEKLY_DIR.glob("*.md")) if WEEKLY_DIR.is_dir() else []:
            if WEEKLY_NAME.match(p.name) and weekly_stale(p.stem):
                hint = "sıradaki gece işi yeniden üretir" if p.stem in auto \
                    else f"kendiliğinden üretilmez: hafiza.sh weekly --week {p.stem} --force"
                print(f"  UYARI: {p.stem} haftalığı bayat, sonradan günlük gelmiş ({hint})")
    for w in warnings(now):
        print("  UYARI: " + w)
    return 0


def cmd_verify(a) -> int:
    """Bu makinenin günlüklerini transkriptlerden yeniden hasat ederek denetler.
    Uzak kopyada yalnız başlık denetlenir: kayıpsızlık sözü günlüğü yazan makineye aittir."""
    bad = 0
    for p in sorted(DAILY_DIR.glob("*.md")) if DAILY_DIR.is_dir() else []:
        day = dt.date.fromisoformat(p.stem)
        try:
            check_daily(p.read_text(encoding="utf-8"), harvest(day))
            print(f"  tamam  {book_label()}{p.name}")
        except AssertionError as e:
            bad += 1
            print(f"  FARK   {book_label()}{p.name}: {e}")
    for u in CUR.uydular:
        for p in remote_copies(u["ad"]):
            data = read_plain(p)
            problem = "sıradan dosya değil" if data is None else \
                remote_copy_problem(data.decode("utf-8", errors="replace"), p.stem, u["ad"])
            if problem:
                bad += 1
                print(f"  FARK   {book_label()}uzak/{u['ad']}/{p.name}: {problem}")
            else:
                print(f"  başlık {book_label()}uzak/{u['ad']}/{p.name}")
    return 1 if bad else 0


def section(md: str, heading: str, limit: int) -> str:
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", md, re.S | re.M)
    if not m:
        return ""
    s = m.group(1).strip()
    return s if len(s) <= limit else s[:limit].rsplit("\n", 1)[0] + "\n…"


def session_book(raw: str) -> Defter | None:
    """Oturumun düştüğü defter. Hasatla aynı ölçüt: transkriptin durduğu proje dizininin adı.
    Adsız tek defter her oturumda konuşur (ayar yokken bugünkü davranış)."""
    if len(BOOKS) == 1 and BOOKS[0].hepsi:
        return BOOKS[0]
    name = ""
    try:
        info = json.loads(raw) if raw.strip() else {}
        if isinstance(info, dict):
            if isinstance(info.get("transcript_path"), str) and info["transcript_path"]:
                name = Path(info["transcript_path"]).parent.name
            elif isinstance(info.get("cwd"), str) and info["cwd"]:
                name = encode_dir(Path(info["cwd"]))
    except ValueError:
        pass
    if not name:
        name = encode_dir(Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()))
    for d in BOOKS:
        if d.owns(name):
            return d
    return None


def cmd_hook(a) -> int:
    """SessionStart: kısa bağlam + yüksek sesli bayatlık uyarısı. Asla bloklamaz."""
    try:
        if os.environ.get("HAFIZA_JOB"):
            return 0
        try:
            raw = sys.stdin.read()
        except Exception:
            raw = ""
        book = session_book(raw)
        if book is None:
            return 0  # bu oturum hiçbir defterin kapsamında değil: başka işin özeti buraya girmez
        activate(book)
        if not RECORDS.is_dir():
            return 0
        now = now_local()
        lines = [f"Hafıza kayıtları (günlük → haftalık → aylık): {tilde(RECORDS)}. "
                 "Geçmişte ne yapıldığı sorulursa önce aylık ve haftalık özete, ayrıntı için günlüğe, "
                 "tam metin için günlükteki transkript yoluna in. Günlükler kayıpsızdır ve değiştirilmez; "
                 "haftalık ve aylık dosyalar türetilmiştir, elle düzenlenmez. Skill: /hafiza."]
        if CUR.rol != "tek" or REMOTE_DIR.is_dir():
            lines.append(f"Bu makine: {MAKINE} (rol: {CUR.rol}). Özetler birden çok makinenin günlüklerinden "
                         "türetilir; kaynak gün@makine biçimindedir. Başka makinenin günlüğü "
                         "uzak/<makine>/gunluk/ altındadır ve oradaki transkript yolu o makinededir, burada açılmaz.")
        weeklies = sorted(WEEKLY_DIR.glob("*.md")) if WEEKLY_DIR.is_dir() else []
        dailies = sorted(DAILY_DIR.glob("????-??-??.md")) if DAILY_DIR.is_dir() else []
        monthlies = sorted(MONTHLY_DIR.glob("*.md")) if MONTHLY_DIR.is_dir() else []
        if monthlies:
            lines.append(f"Son aylık: {tilde(monthlies[-1])}")
        if weeklies:
            wmd = weeklies[-1].read_text(encoding="utf-8")
            lines.append(f"Son haftalık: {tilde(weeklies[-1])}\n{section(wmd, 'Gün gün', 2500)}")
            # Sayım bölümün tamamından: kısaltılmış metinden saymak eksik sayar.
            props = section(wmd, "Tekrar eden dersler: terfi önerileri", sys.maxsize)
            n = len(re.findall(r"^- \*\*", props, re.M))
            if n:
                lines.append(f"Son haftalıkta {n} terfi önerisi bekliyor (kurala, skill'e, hook'a ya da teste).")
        if dailies:
            dmd = dailies[-1].read_text(encoding="utf-8")
            lines.append(f"Son günlük: {tilde(dailies[-1])}\n{section(dmd, 'Günün özeti', 900)}")
        warn = warnings(now)
        out = {"hookSpecificOutput": {"hookEventName": "SessionStart",
                                       "additionalContext": "\n\n".join(lines + [f"UYARI: {x}" for x in warn])}}
        if warn:
            out["systemMessage"] = "hafiza: " + " | ".join(warn)
        print(json.dumps(out, ensure_ascii=False))
    except Exception:
        return 0
    return 0


def main(argv=None) -> int:
    global MAKINE, BOOKS
    ap = argparse.ArgumentParser(prog="hafiza", description=__doc__.split("\n")[0])
    ap.add_argument("--defter", help="yalnız bu defter (varsayılan: hepsi)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("harvest", help="bir günün oturumlarını göster (yazmaz)")
    p.add_argument("--date", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_harvest)
    p = sub.add_parser("daily", help="günlük kayıt yaz (varsayılan: eksik son günler)")
    p.add_argument("--date")
    p.add_argument("--catchup", type=int, default=7)
    p.add_argument("--force", action="store_true", help="var olan günlüğü yeniden yaz (eskisi saklanır)")
    p.set_defaults(fn=cmd_daily)
    p = sub.add_parser("weekly", help="haftalık özet (varsayılan: geçen hafta)")
    p.add_argument("--week")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_weekly)
    p = sub.add_parser("monthly", help="aylık özet (varsayılan: geçen ay)")
    p.add_argument("--month")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_monthly)
    p = sub.add_parser("all", help="gece işi: günlük + vadesi gelen haftalık ve aylık")
    p.add_argument("--catchup", type=int, default=7)
    p.set_defaults(fn=cmd_all)
    sub.add_parser("pull", help="ana makine: uyduların günlüklerini çek").set_defaults(fn=cmd_transport_locked)
    sub.add_parser("push", help="ana makine: özetleri ve günlükleri uydulara gönder").set_defaults(fn=cmd_transport_locked)
    sub.add_parser("status", help="durum ve uyarılar").set_defaults(fn=cmd_status)
    sub.add_parser("verify", help="günlükleri transkriptlere karşı denetle").set_defaults(fn=cmd_verify)
    sub.add_parser("hook", help="SessionStart hook çıktısı").set_defaults(fn=cmd_hook)
    a = ap.parse_args(argv)
    try:
        MAKINE, BOOKS = load_config()
    except ConfigError as e:
        if a.cmd == "hook":  # oturumu durdurmaz ama sessiz de kalmaz
            print(json.dumps({"systemMessage": f"hafiza: ayar okunamadı, kayıt yazılmıyor: {e}"}, ensure_ascii=False))
            return 0
        print(f"hafiza: ayar okunamadı: {e}", file=sys.stderr)
        return 2
    activate(BOOKS[0])
    if a.cmd in ("all", "hook", "pull", "push"):
        return a.fn(a)
    return each_book(a, a.fn)


if __name__ == "__main__":
    sys.exit(main())
