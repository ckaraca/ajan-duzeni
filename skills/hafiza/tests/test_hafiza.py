"""hafiza testleri: sentetik transkriptlerle, model çağırmadan.

Koşmak için: python3 -m unittest discover -s ~/.claude/skills/hafiza/tests
"""
import datetime as dt
import atexit
import importlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(tempfile.mkdtemp(prefix="hafiza-test-"))
atexit.register(shutil.rmtree, ROOT, True)
os.environ.update({
    "HAFIZA_HOME": str(ROOT / "hafiza"),
    "CLAUDE_PROJECTS_DIR": str(ROOT / "projects"),
    "HAFIZA_TRANSCRIPT_PREFIX": "-ev",
    "HAFIZA_FAKE_MODEL": "1",
    "HAFIZA_TZ": "Europe/Istanbul",
})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
hafiza = importlib.import_module("hafiza")

PROJ = ROOT / "projects" / "-ev-proje"
OTHER = ROOT / "projects" / "-baska-kullanici"
CALISMA = ROOT / "projects" / hafiza.WORK_ENC


def entry(kind, ts, sid, **kw):
    base = {"type": kind, "timestamp": ts, "sessionId": sid, "cwd": "/ev/proje",
            "gitBranch": "main", "uuid": f"u-{ts}", "isSidechain": False}
    base.update(kw)
    return json.dumps(base, ensure_ascii=False)


def user(ts, sid, text, source="sdk", meta=None):
    kw = {"message": {"role": "user", "content": [{"type": "text", "text": text}]}, "promptSource": source}
    if meta:
        kw["isMeta"] = True
    return entry("user", ts, sid, **kw)


def assistant(ts, sid, text=None, tool=None):
    content = []
    if text:
        content.append({"type": "text", "text": text})
    if tool:
        content.append({"type": "tool_use", "id": "t1", "name": tool[0], "input": tool[1]})
    return entry("assistant", ts, sid, message={"role": "assistant", "content": content})


def tool_result(ts, sid, text):
    return entry("user", ts, sid, message={"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": text}]})


def write(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# 2026-03-10 İstanbul = UTC+3. Gün penceresi: 2026-03-09T21:00Z - 2026-03-10T21:00Z.
A = "aaaaaaaa-0000-0000-0000-000000000001"
B = "bbbbbbbb-0000-0000-0000-000000000002"
write(PROJ / f"{A}.jsonl", [
    json.dumps({"type": "ai-title", "aiTitle": "Sentetik iş", "sessionId": A}),
    user("2026-03-09T20:30:00.000Z", A, "dünden kalan söz"),                       # önceki gün (23:30 yerel)
    user("2026-03-09T21:05:00.000Z", A, "gece yarısından sonra: devam et"),        # 00:05 yerel
    assistant("2026-03-09T21:06:00.000Z", A, "Devam ediyorum.",
              ("Bash", {"command": "git commit -m x", "description": "Değişikliği commit et"})),
    tool_result("2026-03-09T21:06:30.000Z", A, "[feat/x 1a2b3c4] x\n 1 file changed\nhttps://github.com/org/repo/pull/42"),
    user("2026-03-09T21:07:00.000Z", A, "<task-notification>bitti</task-notification>", source="system"),
    user("2026-03-09T21:08:00.000Z", A, "Another Claude session sent a message", source="system", meta=True),
    user("2026-03-10T09:00:00.000Z", A, "parolam password=supersecret123 ve anahtar sk-abcdefghijklmnop1234"),
    assistant("2026-03-10T09:01:00.000Z", A, None, ("Write", {"file_path": "/ev/proje/a.py", "content": "x"})),
    user("2026-03-10T21:30:00.000Z", A, "ertesi günün sözü"),                       # 00:30 ertesi gün
])
write(PROJ / f"{B}.jsonl", [
    user("2026-03-10T10:00:00.000Z", B, "x" * 7000),
    assistant("2026-03-10T10:00:05.000Z", B, "Tamam."),
])
write(OTHER / "cccccccc-0000-0000-0000-000000000003.jsonl", [user("2026-03-10T10:00:00.000Z", "c", "başka dizin")])
write(CALISMA / "dddddddd-0000-0000-0000-000000000004.jsonl", [user("2026-03-10T10:00:00.000Z", "d", "özetleyicinin kendi oturumu")])

DAY = dt.date(2026, 3, 10)


class Hasat(unittest.TestCase):
    def setUp(self):
        self.h = hafiza.harvest(DAY)
        self.s = {x["id"]: x for x in self.h["sessions"]}

    def test_yalniz_ev_dizini_ve_calisma_dizini_haric(self):
        self.assertEqual(set(self.s), {A, B})

    def test_gun_penceresi_yerel_saatle(self):
        texts = [p["text"] for p in self.s[A]["prompts"]]
        self.assertIn("gece yarısından sonra: devam et", texts)
        self.assertNotIn("dünden kalan söz", texts)
        self.assertNotIn("ertesi günün sözü", texts)
        self.assertTrue(self.s[A]["continued"])
        self.assertFalse(self.s[B]["continued"])

    def test_sistem_mesaji_soz_sayilmaz(self):
        self.assertEqual(len(self.s[A]["prompts"]), 2)

    def test_sir_suzulur(self):
        joined = " ".join(p["text"] for p in self.s[A]["prompts"])
        self.assertNotIn("supersecret123", joined)
        self.assertNotIn("sk-abcdefghijklmnop1234", joined)
        self.assertIn("[gizlendi]", joined)

    def test_pr_commit_dosya(self):
        self.assertEqual(self.s[A]["prs"], ["https://github.com/org/repo/pull/42"])
        self.assertEqual(self.s[A]["commits"], ["1a2b3c4"])
        self.assertEqual(self.s[A]["files"], ["/ev/proje/a.py"])
        self.assertEqual(self.s[A]["title"], "Sentetik iş")


class Gunluk(unittest.TestCase):
    def test_kayipsiz_ve_bir_kez(self):
        p = hafiza.make_daily(DAY)
        text = p.read_text(encoding="utf-8")
        self.assertIn("> gece yarısından sonra: devam et", text)
        self.assertIn(f"`{A}`", text)
        self.assertIn("kısaltıldı; tam metin transkriptin", text)
        hafiza.check_daily(text, hafiza.harvest(DAY))
        with self.assertRaises(FileExistsError):
            hafiza.make_daily(DAY)
        before = p.read_text(encoding="utf-8")
        hafiza.make_daily(DAY, force=True)
        backups = list(p.parent.glob(p.name + ".onceki-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), before)

    def test_eksik_oturum_yakalanir(self):
        h = hafiza.harvest(DAY)
        text = hafiza.render_daily(DAY, {"date": "x", "sessions": h["sessions"][:1]}, "ö", {}, "deneme")
        with self.assertRaises(AssertionError):
            hafiza.check_daily(text, h)


class Haftalik(unittest.TestCase):
    def test_uydurma_kaynak_yazilmaz(self):
        week = hafiza.iso_week_id(DAY)
        if not hafiza.daily_path(DAY).exists():
            hafiza.make_daily(DAY)
        real = hafiza.ask_model
        hafiza.ask_model = lambda prompt, model, fake=None: {
            "gunler": {DAY.isoformat(): "gerçek gün"},
            "konular": [{"baslik": "Gerçek", "ozet": "o", "gunler": [DAY.isoformat()]},
                        {"baslik": "Uydurma", "ozet": "o", "gunler": ["2026-03-11"]}],
            "terfi_onerileri": [{"ders": "uydurma ders", "gunler": ["1999-01-01"], "basamak": "test", "gerekce": "g"}],
            "acik_kalanlar": [],
        }
        try:
            p = hafiza.make_weekly(week, force=True)
        finally:
            hafiza.ask_model = real
        text = p.read_text(encoding="utf-8")
        self.assertIn("### Gerçek", text)
        self.assertNotIn("Uydurma", text)
        self.assertNotIn("uydurma ders", text)
        self.assertIn("kayıt yok", text)  # haftanın öteki günleri

    def test_ay_haftalari(self):
        self.assertEqual(hafiza.month_weeks("2026-11"), ["2026-W45", "2026-W46", "2026-W47", "2026-W48"])
        # 2026-W53'ün perşembesi 31 Aralık: hafta Aralık'a aittir, Ocak'a değil.
        self.assertEqual(hafiza.month_weeks("2026-12")[-1], "2026-W53")
        self.assertEqual(hafiza.month_weeks("2027-01")[0], "2027-W01")


class Hook(unittest.TestCase):
    def test_is_icinde_sessiz(self):
        os.environ["HAFIZA_JOB"] = "1"
        try:
            self.assertEqual(hafiza.cmd_hook(None), 0)
        finally:
            del os.environ["HAFIZA_JOB"]

    def test_terfi_sayisi_kisaltilan_bolumden_sayilmaz(self):
        # Bağlama giden metin kısaltılabilir; öneri sayısı bölümün tamamından sayılır.
        import contextlib, io
        ders = "uzun bir ders cümlesi " * 20
        props = "\n".join(f"- **{i}. {ders}** · öneri: skill · g · kaynak: x" for i in range(12))
        p = hafiza.WEEKLY_DIR / "2099-W01.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# Haftalık\n\n## Gün gün\n\n- g\n\n## Tekrar eden dersler: terfi önerileri\n\n"
                     f"{props}\n\n## Açık kalanlar\n\n- yok\n", encoding="utf-8")
        self.assertGreater(len(props), 4000)
        out = io.StringIO()
        real_stdin = sys.stdin
        sys.stdin = io.StringIO("{}")
        try:
            with contextlib.redirect_stdout(out):
                self.assertEqual(hafiza.cmd_hook(None), 0)
        finally:
            sys.stdin = real_stdin
            p.unlink()
        ctx = json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Son haftalıkta 12 terfi önerisi bekliyor", ctx)


if __name__ == "__main__":
    unittest.main()
