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

Komutlar: harvest, daily, weekly, monthly, all, status, verify, hook.
Yalnız Python standart kütüphanesi kullanır (3.9+).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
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
            if not d.is_dir() or not d.name.startswith(PREFIX) or d.name.startswith(WORK_ENC):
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
    if force and path.exists():
        backup = path.with_name(path.name + f".onceki-{now_local():%Y%m%d%H%M%S}")
        os.replace(path, backup)
        log(f"--force: eski günlük {backup.name} olarak saklandı")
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
    topics = res.get("konular") or []
    out += ["## Konular", ""]
    n = 0
    for t in topics:
        if not isinstance(t, dict):
            continue
        refs = _refs(t.get(ref_key), allowed)
        if not refs:
            continue  # kaynağı gösterilemeyen satır yazılmaz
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
            continue
        m += 1
        out.append(f"- {str(a.get('is') or '').strip()} · " + ", ".join(link(r) for r in refs))
    if m == 0:
        out.append("_Açık kalan iş kaydı yok._")
    out.append("")


def weekly_path(week_id: str) -> Path:
    return WEEKLY_DIR / f"{week_id}.md"


def make_weekly(week_id: str, force: bool = False) -> Path:
    path = weekly_path(week_id)
    if path.exists() and not force:
        raise FileExistsError(str(path))
    days = week_days(week_id)
    present = {d.isoformat(): daily_path(d).read_text(encoding="utf-8") for d in days if daily_path(d).exists()}
    if not present:
        raise RuntimeError(f"{week_id} için hiç günlük yok")
    corpus = "\n\n".join(f"=== GÜNLÜK {k} ===\n{strip_verbatim(v)}" for k, v in sorted(present.items()))
    prompt = (read_prompt("haftalik.md").replace("{{HAFTA}}", week_id)
              .replace("{{GUNLER}}", ", ".join(sorted(present))).replace("{{GUNLUKLER}}", corpus))
    fake = {"gunler": {k: "(deneme) gün özeti." for k in present},
            "konular": [{"baslik": "Deneme konusu", "ozet": "(deneme)", "gunler": sorted(present)[:2]}],
            "terfi_onerileri": [], "acik_kalanlar": []}
    res = ask_model(prompt, MODEL_ROLLUP, fake)
    allowed = set(present)

    def link(r: str) -> str:
        return f"[{short_day(dt.date.fromisoformat(r))}](../gunluk/{r}.md)"

    first, last = days[0], days[-1]
    out = [f"# Haftalık özet · {week_id} ({first.day} {MONTH_TR[first.month - 1]} - {last.day} {MONTH_TR[last.month - 1]} {last.year})",
           f"<!-- hafiza:haftalik v1 · hafta: {week_id} · kaynak günlük: {len(present)}/7 · "
           f"üretildi: {now_local().isoformat(timespec='seconds')} · model: {'deneme' if FAKE_MODEL else MODEL_ROLLUP} -->",
           "",
           f"> Türetilmiş katman: elle düzenlenmez, günlüklerden yeniden üretilir "
           f"(`hafiza.sh weekly --week {week_id} --force`). Her satır dayandığı günlüğü gösterir.",
           "", "## Gün gün", ""]
    gunler = res.get("gunler") or {}
    for d in days:
        k = d.isoformat()
        if k in present:
            n = re.search(r"· oturum: (\d+)", present[k])
            cnt = f" · {n.group(1)} oturum" if n else ""
            out.append(f"- **{short_day(d)}** ([günlük](../gunluk/{k}.md)){cnt}: "
                       f"{str(gunler.get(k) or '(özet üretilemedi; günlüğe bak)').strip()}")
        else:
            out.append(f"- **{short_day(d)}**: kayıt yok.")
    out.append("")
    render_rollup_common(out, res, "gunler", allowed, link)
    write_atomic(path, "\n".join(out).rstrip() + "\n", once=not force)
    log(f"haftalık yazıldı: {tilde(path)} ({len(present)} günlük)")
    return path


def monthly_path(month_id: str) -> Path:
    return MONTHLY_DIR / f"{month_id}.md"


def make_monthly(month_id: str, force: bool = False) -> Path:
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
    write_atomic(path, "\n".join(out).rstrip() + "\n", once=not force)
    log(f"aylık yazıldı: {tilde(path)} ({len(present)} haftalık)")
    return path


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


def warnings(now: dt.datetime) -> list[str]:
    w = []
    sd = start_date()
    if sd is None:
        return w
    y = now.date() - dt.timedelta(days=1)
    if now.hour >= 4 and y >= sd and not daily_path(y).exists():
        w.append(f"Dünün günlük kaydı yok ({y.isoformat()}). Gece işi çalışmamış olabilir: {tilde(LOG_DIR / 'hafiza.log')}")
    wk = last_complete_week(now)
    wk_end = week_days(wk)[-1]
    this_monday_5 = dt.datetime.combine(now.date() - dt.timedelta(days=now.weekday()), dt.time(5), TZ)
    if now >= this_monday_5 and wk_end >= sd and not weekly_path(wk).exists():
        w.append(f"Geçen haftanın özeti üretilmemiş ({wk}).")
    pm = prev_month(now)
    pm_last = dt.date.fromisoformat(pm + "-01").replace(day=28)
    if month_complete(pm, now) and pm_last >= sd and (now.date() - week_days(month_weeks(pm)[-1])[-1]).days >= 2 \
            and not monthly_path(pm).exists():
        w.append(f"Geçen ayın özeti üretilmemiş ({pm}).")
    st = load_status()
    for layer in ("gunluk", "haftalik", "aylik"):
        e = st.get(layer) or {}
        if e.get("son_hata") and e.get("son_hata", "") > e.get("son_basari", ""):
            w.append(f"Son {layer} işi hata verdi ({e['son_hata'][:16]}): {e.get('hata', '')[:160]}")
    return w


# --- komutlar ------------------------------------------------------------------------

def cmd_harvest(a) -> int:
    day = dt.date.fromisoformat(a.date)
    h = harvest(day)
    if a.json:
        print(json.dumps(h, ensure_ascii=False, default=str, indent=1))
    else:
        ss = h["sessions"]
        print(f"{day}: oturum {len(ss)} · söz {sum(len(s['prompts']) for s in ss)} · "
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
        log(f"HATA {layer}: {e}\n{traceback.format_exc()}")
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
        log("günlük: yazılacak gün yok")
    return 0 if ok else 1


def cmd_weekly(a) -> int:
    wk = a.week or last_complete_week(now_local())
    return 0 if run_layer("haftalik", make_weekly, wk, a.force) else 1


def cmd_monthly(a) -> int:
    mo = a.month or prev_month(now_local())
    return 0 if run_layer("aylik", make_monthly, mo, a.force) else 1


def cmd_all(a) -> int:
    now = now_local()
    log("--- hafiza all başlıyor ---")
    if start_date() is None:
        START_FILE.parent.mkdir(parents=True, exist_ok=True)
        START_FILE.write_text(now.date().isoformat() + "\n")
        log(f"başlangıç tarihi yazıldı: {now.date()}")
    ok = True
    days = due_days(now, a.catchup)
    for d in days:
        ok &= run_layer("gunluk", make_daily, d, False)
    wk = last_complete_week(now)
    sd = start_date()
    if not weekly_path(wk).exists() and week_days(wk)[-1] >= sd:
        if any(daily_path(d).exists() for d in week_days(wk)):
            ok &= run_layer("haftalik", make_weekly, wk, False)
    pm = prev_month(now)
    if not monthly_path(pm).exists() and month_complete(pm, now):
        if all(weekly_path(w).exists() or week_days(w)[-1] < sd for w in month_weeks(pm)) \
                and any(weekly_path(w).exists() for w in month_weeks(pm)):
            ok &= run_layer("aylik", make_monthly, pm, False)
    log(f"--- hafiza all bitti ({'tamam' if ok else 'HATA var'}) ---")
    return 0 if ok else 1


def cmd_status(a) -> int:
    now = now_local()
    print(f"kayıtlar: {tilde(RECORDS)} · başlangıç: {start_date() or '-'}")
    for name, d in (("günlük", DAILY_DIR), ("haftalık", WEEKLY_DIR), ("aylık", MONTHLY_DIR)):
        files = sorted(p.name for p in d.glob("*.md")) if d.is_dir() else []
        print(f"  {name}: {len(files)} dosya" + (f", son: {files[-1]}" if files else ""))
    for w in warnings(now):
        print("  UYARI: " + w)
    return 0


def cmd_verify(a) -> int:
    """Yazılmış günlükleri transkriptlerden yeniden hasat ederek denetler."""
    bad = 0
    for p in sorted(DAILY_DIR.glob("*.md")):
        day = dt.date.fromisoformat(p.stem)
        try:
            check_daily(p.read_text(encoding="utf-8"), harvest(day))
            print(f"  tamam  {p.name}")
        except AssertionError as e:
            bad += 1
            print(f"  FARK   {p.name}: {e}")
    return 1 if bad else 0


def section(md: str, heading: str, limit: int) -> str:
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", md, re.S | re.M)
    if not m:
        return ""
    s = m.group(1).strip()
    return s if len(s) <= limit else s[:limit].rsplit("\n", 1)[0] + "\n…"


def cmd_hook(a) -> int:
    """SessionStart: kısa bağlam + yüksek sesli bayatlık uyarısı. Asla bloklamaz."""
    try:
        if os.environ.get("HAFIZA_JOB"):
            return 0
        try:
            sys.stdin.read()
        except Exception:
            pass
        if not RECORDS.is_dir():
            return 0
        now = now_local()
        lines = [f"Hafıza kayıtları (günlük → haftalık → aylık): {tilde(RECORDS)}. "
                 "Geçmişte ne yapıldığı sorulursa önce aylık ve haftalık özete, ayrıntı için günlüğe, "
                 "tam metin için günlükteki transkript yoluna in. Günlükler kayıpsızdır ve değiştirilmez; "
                 "haftalık ve aylık dosyalar türetilmiştir, elle düzenlenmez. Skill: /hafiza."]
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
    ap = argparse.ArgumentParser(prog="hafiza", description=__doc__.split("\n")[0])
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
    sub.add_parser("status", help="durum ve uyarılar").set_defaults(fn=cmd_status)
    sub.add_parser("verify", help="günlükleri transkriptlere karşı denetle").set_defaults(fn=cmd_verify)
    sub.add_parser("hook", help="SessionStart hook çıktısı").set_defaults(fn=cmd_hook)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
