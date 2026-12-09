"""hafiza çok makine ve defter testleri: iki sahte makine, sahte ssh, gerçek rsync.

Ağa çıkmaz, model çağırmaz. "Uzak makine" ayrı bir ev dizinidir; sahte ssh komutu
o dizinde yerel kabukla koşturur, rsync de aynı sahte ssh üzerinden konuşur.
"""
import datetime as dt
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "hafiza.py"
sys.path.insert(0, str(SCRIPT.parent))

FAKE_SSH = """#!/bin/sh
# sahte ssh: seçenekleri atlar, hedef adını okur, komutu "uzak" ev dizininde koşturur
while [ "$1" = "-o" ]; do shift 2; done
host="$1"; shift
[ "$host" = "ulasilmaz" ] && { echo "ssh: connect to host ulasilmaz: timed out" >&2; exit 255; }
[ -d "$SAHTE_UZAK_EV-$host" ] && SAHTE_UZAK_EV="$SAHTE_UZAK_EV-$host"
cd "$SAHTE_UZAK_EV" || exit 255
HOME="$SAHTE_UZAK_EV" exec sh -c "$*"
"""
NOW = "2026-03-17T04:30:00"   # Salı; tamamlanmış son hafta 2026-W11 (9-15 Mart)
WEEK = "2026-W11"


def line(kind, ts, sid, cwd, **kw):
    base = {"type": kind, "timestamp": ts, "sessionId": sid, "cwd": cwd, "uuid": f"u-{ts}", "isSidechain": False}
    base.update(kw)
    return json.dumps(base, ensure_ascii=False)


def session(projects: Path, encoded: str, sid: str, cwd: str, day: str, text: str):
    d = projects / encoded
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{sid}.jsonl").write_text("\n".join([
        line("user", f"{day}T10:00:00.000Z", sid, cwd, promptSource="sdk",
             message={"role": "user", "content": [{"type": "text", "text": text}]}),
        line("assistant", f"{day}T10:00:05.000Z", sid, cwd,
             message={"role": "assistant", "content": [{"type": "text", "text": "Tamam."}]}),
    ]) + "\n", encoding="utf-8")


@unittest.skipUnless(shutil.which("rsync"), "rsync ister")
class IkiMakine(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="hafiza-cm-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.ssh = self.root / "sahte-ssh"
        self.ssh.write_text(FAKE_SSH)
        self.ssh.chmod(0o755)
        # ana makine (dizustu): iki ayrı iş; yalnız "is" defterdedir
        self.ana = self.root / "ana"
        self.ana_home = self.ana / "hafiza"
        self.ana_proj = self.ana / "projects"
        session(self.ana_proj, "-ev-is-proje", "a1111111-0000-0000-0000-000000000001", "/ev/is/proje",
                "2026-03-10", "dizüstünde iş sözü")
        session(self.ana_proj, "-ev-ozel", "a2222222-0000-0000-0000-000000000002", "/ev/ozel",
                "2026-03-10", "özel işin sözü")
        # uydu (sunucu): ayrı ev dizini, kayıt kökü .claude/hafiza
        self.uydu_ev = self.root / "uydu-ev"
        self.uydu_home = self.uydu_ev / ".claude" / "hafiza"
        self.uydu_proj = self.uydu_ev / "projects"
        session(self.uydu_proj, "-srv-is", "b1111111-0000-0000-0000-000000000003", "/srv/is",
                "2026-03-10", "sunucuda iş sözü")
        self.config(self.ana_home, {"makine": "dizustu", "defterler": {"is": {
            "onekler": ["/ev/is"], "dizin": ".", "rol": "ana",
            "uydular": [{"ad": "sunucu", "ssh": "sunucu", "yol": ".claude/hafiza"}]}}})
        self.config(self.uydu_home, {"makine": "sunucu", "rol": "uydu"})
        for home in (self.ana_home, self.uydu_home):   # ilk koşu başlangıcı bugüne yazar; testte geçmişe alınır
            (home / "baslangic").write_text("2026-03-09\n")

    def config(self, home: Path, cfg: dict):
        home.mkdir(parents=True, exist_ok=True)
        (home / "ayar.json").write_text(json.dumps(cfg), encoding="utf-8")

    def run_cli(self, who: str, *args, stdin: str = "", now: str = NOW, prefix: str = "-srv", **extra):
        home, proj = (self.ana_home, self.ana_proj) if who == "ana" else (self.uydu_home, self.uydu_proj)
        if who not in ("ana", "uydu"):   # ikinci uydu: kendi ev dizini
            home, proj = Path(who) / ".claude" / "hafiza", Path(who) / "projects"
        env = dict(os.environ, **extra, HAFIZA_HOME=str(home), CLAUDE_PROJECTS_DIR=str(proj), HAFIZA_FAKE_MODEL="1",
                   HAFIZA_TZ="Europe/Istanbul", HAFIZA_NOW=now, HAFIZA_SSH=str(self.ssh),
                   SAHTE_UZAK_EV=str(self.uydu_ev), HAFIZA_TRANSCRIPT_PREFIX=prefix)
        env.pop("HAFIZA_JOB", None)
        return subprocess.run([sys.executable, str(SCRIPT), *args], env=env, input=stdin,
                              capture_output=True, text=True, timeout=120)

    def both(self):
        """Olağan gece: önce uydu kendi günlüğünü yazar, sonra ana makine koşar."""
        self.assertEqual(self.run_cli("uydu", "all").returncode, 0)
        r = self.run_cli("ana", "all")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    # --- defter -------------------------------------------------------------------

    def test_defter_disindaki_oturum_gunluge_girmez(self):
        self.run_cli("ana", "daily", "--date", "2026-03-10")
        text = (self.ana_home / "kayitlar" / "gunluk" / "2026-03-10.md").read_text(encoding="utf-8")
        self.assertIn("dizüstünde iş sözü", text)
        self.assertNotIn("özel işin sözü", text)
        self.assertIn("· makine: dizustu · dilim: Europe/Istanbul ·", text)

    def test_hook_baska_isin_oturumunda_susar(self):
        self.run_cli("ana", "daily", "--date", "2026-03-10")
        inside = json.dumps({"transcript_path": str(self.ana_proj / "-ev-is-proje" / "x.jsonl"), "cwd": "/ev/is/proje"})
        outside = json.dumps({"transcript_path": str(self.ana_proj / "-ev-ozel" / "y.jsonl"), "cwd": "/ev/ozel"})
        self.assertIn("Hafıza kayıtları", self.run_cli("ana", "hook", stdin=inside).stdout)
        self.assertEqual(self.run_cli("ana", "hook", stdin=outside).stdout, "")
        # transkript yolu yoksa çalışma dizinine bakılır
        self.assertEqual(self.run_cli("ana", "hook", stdin=json.dumps({"cwd": "/ev/ozel"})).stdout, "")
        self.assertIn("Hafıza kayıtları", self.run_cli("ana", "hook", stdin=json.dumps({"cwd": "/ev/is/x"})).stdout)

    def test_ortusen_onek_ve_bozuk_ayar_reddedilir(self):
        bad = [
            {"makine": "m", "defterler": {"a": {"onekler": ["/ev/is"]}, "b": {"onekler": ["/ev/is/alt"]}}},
            {"makine": "m", "defterler": {"a": {"onekler": ["/ev/a"], "dizin": "."}, "b": {"onekler": ["/ev/b"], "dizin": "."}}},
            {"makine": "m", "defterler": {"a": {"onekler": ["/ev/a"], "dizin": "../disari"}}},
            {"makine": "m", "rol": "ana", "uydular": [{"ad": "s", "ssh": "s", "yol": "/etc"}]},
            {"makine": "m", "rol": "ana", "uydular": [{"ad": "s", "ssh": "s", "yol": "a/../../b"}]},
            {"makine": "m", "rol": "ana", "uydular": [{"ad": "s", "ssh": "-oProxyCommand=x"}]},
            {"makine": "m", "rol": "ana", "uydular": [{"ad": "s", "ssh": "s", "yol": "a b; rm -rf x"}]},
            {"makine": "m", "rol": "ana"},
            {"makine": "Büyük Ad"},
        ]
        for cfg in bad:
            self.config(self.ana_home, cfg)
            r = self.run_cli("ana", "status")
            self.assertEqual(r.returncode, 2, cfg)
            self.assertIn("ayar okunamadı", r.stderr)
            self.assertFalse((self.ana_home / "kayitlar").exists())
        hook = self.run_cli("ana", "hook", stdin="{}")
        self.assertEqual(hook.returncode, 0)
        self.assertIn("ayar okunamadı", json.loads(hook.stdout)["systemMessage"])

    def test_iki_defter_iki_ayri_agac(self):
        self.config(self.ana_home, {"makine": "dizustu", "defterler": {
            "is": {"onekler": ["/ev/is"]}, "ozel": {"onekler": ["/ev/ozel"]}}})
        self.assertEqual(self.run_cli("ana", "daily", "--date", "2026-03-10").returncode, 0)
        a = (self.ana_home / "defterler" / "is" / "kayitlar" / "gunluk" / "2026-03-10.md").read_text(encoding="utf-8")
        b = (self.ana_home / "defterler" / "ozel" / "kayitlar" / "gunluk" / "2026-03-10.md").read_text(encoding="utf-8")
        self.assertIn("dizüstünde iş sözü", a)
        self.assertNotIn("özel işin sözü", a)
        self.assertIn("özel işin sözü", b)
        self.assertNotIn("dizüstünde iş sözü", b)
        only = self.run_cli("ana", "--defter", "ozel", "status").stdout
        self.assertIn("[ozel]", only)
        self.assertNotIn("[is]", only)
        self.assertEqual(self.run_cli("ana", "--defter", "yok", "status").returncode, 2)

    # --- roller ve taşıma -----------------------------------------------------------

    def test_uydu_yalniz_gunluk_yazar(self):
        self.assertEqual(self.run_cli("uydu", "all").returncode, 0)
        self.assertTrue((self.uydu_home / "kayitlar" / "gunluk" / "2026-03-10.md").exists())
        self.assertFalse((self.uydu_home / "kayitlar" / "haftalik").exists())
        r = self.run_cli("uydu", "weekly", "--week", WEEK)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ana makinede üretilir", r.stderr)

    def test_ana_ceker_birlestirir_gonderir(self):
        # uydunun kendi ürettiği eski haftalık silinmez, yanında saklanır
        old = self.uydu_home / "kayitlar" / "haftalik" / f"{WEEK}.md"
        old.parent.mkdir(parents=True)
        old.write_text("uydunun eski haftalığı\n", encoding="utf-8")
        self.both()
        rec = self.ana_home / "kayitlar"
        pulled = rec / "uzak" / "sunucu" / "gunluk" / "2026-03-10.md"
        self.assertIn("sunucuda iş sözü", pulled.read_text(encoding="utf-8"))
        own = (rec / "gunluk" / "2026-03-10.md").read_text(encoding="utf-8")
        self.assertIn("dizüstünde iş sözü", own)       # uzak günlük bu makineninkinin yerine geçmedi
        self.assertNotIn("sunucuda iş sözü", own)
        self.assertEqual(stat.S_IMODE((rec / "uzak").stat().st_mode), 0o700)
        weekly = (rec / "haftalik" / f"{WEEK}.md").read_text(encoding="utf-8")
        self.assertIn("2026-03-10@dizustu", weekly)
        self.assertIn("2026-03-10@sunucu", weekly)
        self.assertIn("([dizustu](../gunluk/2026-03-10.md), [sunucu](../uzak/sunucu/gunluk/2026-03-10.md)) · 2 oturum", weekly)
        # uyduda: bağlantılar uydunun yerleşimine çevrilmiş, ana makinenin günlüğü de gelmiş
        there = self.uydu_home / "kayitlar"
        sent = (there / "haftalik" / f"{WEEK}.md").read_text(encoding="utf-8")
        self.assertIn("([dizustu](../uzak/dizustu/gunluk/2026-03-10.md), [sunucu](../gunluk/2026-03-10.md))", sent)
        self.assertEqual((there / "uzak" / "dizustu" / "gunluk" / "2026-03-10.md").read_text(encoding="utf-8"), own)
        for sent_file in (there / "haftalik" / f"{WEEK}.md", there / "uzak" / "dizustu" / "gunluk" / "2026-03-10.md"):
            self.assertEqual(stat.S_IMODE(sent_file.stat().st_mode), 0o600, sent_file)   # yalnız sahibi okur
        for sent_dir in (there / "uzak", there / "uzak" / "dizustu", there / "uzak" / "dizustu" / "gunluk"):
            self.assertEqual(stat.S_IMODE(sent_dir.stat().st_mode), 0o700, sent_dir)
        kept = list((there / "haftalik").glob(f"{WEEK}.md.onceki-*"))
        self.assertEqual([k.read_text(encoding="utf-8") for k in kept], ["uydunun eski haftalığı\n"])
        self.assertEqual(self.run_cli("ana", "verify").returncode, 0)

    def test_elle_cekme_ve_gonderme(self):
        self.assertEqual(self.run_cli("uydu", "all").returncode, 0)
        self.assertEqual(self.run_cli("ana", "pull").returncode, 0)
        self.assertTrue((self.ana_home / "kayitlar" / "uzak" / "sunucu" / "gunluk" / "2026-03-10.md").exists())
        self.assertFalse((self.uydu_home / "kayitlar" / "uzak").exists())   # çekme uyduya yazmaz
        self.assertEqual(self.run_cli("ana", "daily").returncode, 0)
        self.assertEqual(self.run_cli("ana", "push").returncode, 0)
        self.assertTrue((self.uydu_home / "kayitlar" / "uzak" / "dizustu" / "gunluk" / "2026-03-10.md").exists())
        self.assertEqual(self.run_cli("uydu", "pull").returncode, 2)

    def test_ikinci_kosu_dokunmaz(self):
        self.both()
        wdir = self.ana_home / "kayitlar" / "haftalik"
        before = (wdir / f"{WEEK}.md").read_bytes()
        r = self.both()
        self.assertEqual((wdir / f"{WEEK}.md").read_bytes(), before)
        self.assertEqual(list(wdir.glob("*.onceki-*")), [])
        self.assertEqual(list((self.uydu_home / "kayitlar" / "haftalik").glob("*.onceki-*")), [])
        self.assertIn("yeni yok", r.stderr)

    def test_gec_gelen_gunluk_haftaligi_bir_kez_yeniden_uretir(self):
        # ana makine uydunun günlüğü gelmeden koşar: haftalık tek kaynakla yazılır
        self.assertEqual(self.run_cli("ana", "all").returncode, 0)
        wdir = self.ana_home / "kayitlar" / "haftalik"
        first = (wdir / f"{WEEK}.md").read_text(encoding="utf-8")
        self.assertNotIn("@sunucu", first)
        self.both()
        second = (wdir / f"{WEEK}.md").read_text(encoding="utf-8")
        self.assertIn("2026-03-10@sunucu", second)
        self.assertEqual(len(list(wdir.glob("*.onceki-*"))), 1)
        self.both()
        self.assertEqual(len(list(wdir.glob("*.onceki-*"))), 1)

    def test_uyduda_yeniden_uretilen_gunluk(self):
        self.both()
        r = self.run_cli("uydu", "daily", "--date", "2026-03-10", "--force", now="2026-03-17T05:00:00")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.run_cli("ana", "all", now="2026-03-17T06:00:00").returncode, 0)
        rdir = self.ana_home / "kayitlar" / "uzak" / "sunucu" / "gunluk"
        self.assertEqual(len(list(rdir.glob("2026-03-10.md.onceki-*"))), 1)
        self.assertEqual((rdir / "2026-03-10.md").read_bytes(),
                         (self.uydu_home / "kayitlar" / "gunluk" / "2026-03-10.md").read_bytes())
        self.assertEqual(len(list((self.ana_home / "kayitlar" / "haftalik").glob("*.onceki-*"))), 1)

    def test_ulasilamayan_uydu_ana_makineyi_durdurmaz(self):
        cfg = json.loads((self.ana_home / "ayar.json").read_text())
        cfg["defterler"]["is"]["uydular"][0]["ssh"] = "ulasilmaz"
        self.config(self.ana_home, cfg)
        r = self.run_cli("ana", "all")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.ana_home / "kayitlar" / "gunluk" / "2026-03-10.md").exists())
        self.assertTrue((self.ana_home / "kayitlar" / "haftalik" / f"{WEEK}.md").exists())
        status = self.run_cli("ana", "status").stdout
        self.assertIn("Son uzak:sunucu:cek işi hata verdi", status)
        hook = json.loads(self.run_cli("ana", "hook", stdin=json.dumps({"cwd": "/ev/is"})).stdout)
        self.assertIn("uzak:sunucu", hook["systemMessage"])

    def test_bag_tuhaf_ad_ve_yanlis_baslik_alinmaz(self):
        self.assertEqual(self.run_cli("uydu", "all").returncode, 0)
        g = self.uydu_home / "kayitlar" / "gunluk"
        secret = self.uydu_ev / "anahtar"
        secret.write_text("GIZLI-ANAHTAR\n")
        os.symlink(secret, g / "2026-03-01.md")                       # sembolik bağ
        (g / "2026-03-02.md").write_text("GIZLI ama başlıksız\n")      # hafiza günlüğü değil
        good = (g / "2026-03-10.md").read_text(encoding="utf-8")
        (g / "2026-03-03.md").write_text(good)                         # başlıktaki tarih adı tutmuyor
        (g / "2026-03-04.md").write_text(good.replace("tarih: 2026-03-10", "tarih: 2026-03-04")
                                         .replace("makine: sunucu", "makine: baskasi"))
        (g / "notlar.md").write_text("GIZLI not\n")
        (g / "2026-03-05.md; touch vuruldu").write_text("x")
        r = self.run_cli("ana", "all")
        self.assertEqual(r.returncode, 0, r.stderr)
        rdir = self.ana_home / "kayitlar" / "uzak" / "sunucu" / "gunluk"
        self.assertEqual(sorted(p.name for p in rdir.iterdir() if p.name.startswith("2026-03-0")), [])
        self.assertTrue((rdir / "2026-03-10.md").exists())
        self.assertFalse((self.uydu_ev / "vuruldu").exists())
        everything = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                               for p in self.ana.rglob("*") if p.is_file())
        self.assertNotIn("GIZLI", everything)
        # uzak günlük hiçbir yoldan bu makinenin gunluk/ dizinine düşmez
        self.assertEqual(sorted(p.name for p in (self.ana_home / "kayitlar" / "gunluk").iterdir())[0], "2026-03-10.md")

    def test_dusman_uydunun_uydurdugu_ad_alinmaz(self):
        # Uydu ele geçmiş olsun: özet listesine dizin dışını gösteren adlar koyuyor.
        self.assertEqual(self.run_cli("uydu", "all").returncode, 0)
        (self.uydu_ev / "kacak.md").write_text("GIZLI kaçak\n")
        evil = self.root / "dusman-ssh"
        evil.write_text(FAKE_SSH.replace('HOME="$SAHTE_UZAK_EV" exec sh -c "$*"', """case "$*" in
  *sha256sum*) HOME="$SAHTE_UZAK_EV" sh -c "$*"; h=$(printf 'GIZLI kaçak\\n' | shasum -a 256 | cut -d' ' -f1)
     echo "$h  ../../../kacak.md"; echo "$h  /etc/hosts"; echo "$h  2026-03-0x.md"; echo "$h  -e sh.md" ;;
  *) HOME="$SAHTE_UZAK_EV" exec sh -c "$*" ;;
esac
"""))
        evil.chmod(0o755)
        self.ssh = evil
        r = self.run_cli("ana", "all")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.ana_home / "kayitlar" / "uzak" / "sunucu" / "gunluk" / "2026-03-10.md").exists())
        everything = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                               for p in self.ana.rglob("*") if p.is_file())
        self.assertNotIn("GIZLI", everything)
        self.assertEqual([p.name for p in self.root.rglob("kacak.md")], ["kacak.md"])

    def test_olmayan_takvim_gunu_ve_asiri_buyuk_dosya(self):
        self.assertEqual(self.run_cli("uydu", "all").returncode, 0)
        g = self.uydu_home / "kayitlar" / "gunluk"
        good = (g / "2026-03-10.md").read_text(encoding="utf-8")
        (g / "2026-13-45.md").write_text(good.replace("tarih: 2026-03-10", "tarih: 2026-13-45"))
        (g / "2026-03-08.md").write_text(good.replace("tarih: 2026-03-10", "tarih: 2026-03-08") + "x" * 200_000)
        r = self.run_cli("ana", "all", HAFIZA_REMOTE_FILE_MAX="100000")
        self.assertEqual(r.returncode, 0, r.stderr)
        rdir = self.ana_home / "kayitlar" / "uzak" / "sunucu" / "gunluk"
        self.assertFalse((rdir / "2026-13-45.md").exists())
        self.assertFalse((rdir / "2026-03-08.md").exists())
        self.assertTrue((rdir / "2026-03-10.md").exists())        # sağlam olanlar yine alındı
        self.assertNotIn("xxxxxxxxxx", "".join(p.read_text(errors="replace") for p in self.ana.rglob("*") if p.is_file()))
        status = self.run_cli("ana", "status", HAFIZA_REMOTE_FILE_MAX="100000")
        self.assertEqual(status.returncode, 0, status.stderr)     # olmayan gün durumu ve hook'u çökertmez
        self.assertIn("2026-03-08.md (çok büyük)", status.stdout)
        self.assertIn("2026-13-45.md (ad gerçek bir takvim günü değil)", status.stdout)
        self.assertIn("Hafıza kayıtları", self.run_cli("ana", "hook", stdin=json.dumps({"cwd": "/ev/is"})).stdout)

    def test_yarida_kalan_gonderim_uydudaki_kaydi_yerinden_etmez(self):
        old = self.uydu_home / "kayitlar" / "haftalik" / f"{WEEK}.md"
        old.parent.mkdir(parents=True)
        old.write_text("uydunun eski haftalığı\n", encoding="utf-8")
        self.assertEqual(self.run_cli("uydu", "all").returncode, 0)
        broken = self.root / "kesik-ssh"
        broken.write_text(FAKE_SSH.replace('HOME="$SAHTE_UZAK_EV" exec sh -c "$*"',
                                           'case "$*" in *yerles*) exit 1 ;; esac\nHOME="$SAHTE_UZAK_EV" exec sh -c "$*"'))
        broken.chmod(0o755)
        good, self.ssh = self.ssh, broken
        self.assertEqual(self.run_cli("ana", "all").returncode, 0)
        self.assertEqual(old.read_text(encoding="utf-8"), "uydunun eski haftalığı\n")
        self.assertEqual(list(old.parent.glob("*.onceki-*")), [])
        # çekme başarılı, gönderme başarısız: biri ötekinin hatasını örtmez
        status = self.run_cli("ana", "status").stdout
        self.assertIn("Son uzak:sunucu:gonder işi hata verdi", status)
        self.assertNotIn("uzak:sunucu:cek işi hata", status)
        self.ssh = good
        self.assertEqual(self.run_cli("ana", "push").returncode, 0)
        self.assertIn("2026-03-10@sunucu", old.read_text(encoding="utf-8"))
        self.assertEqual(len(list(old.parent.glob("*.onceki-*"))), 1)
        self.assertFalse((self.uydu_home / "kayitlar" / ".hafiza-gelen").exists())
        self.assertNotIn("uzak:sunucu:gonder işi hata", self.run_cli("ana", "status").stdout)

    def test_iki_uydu_birbirinin_gunlugunu_de_alir(self):
        ikinci = Path(str(self.uydu_ev) + "-arsiv")
        session(ikinci / "projects", "-srv-is", "c1111111-0000-0000-0000-000000000005", "/srv/is",
                "2026-03-10", "arşiv makinesinde iş sözü")
        self.config(ikinci / ".claude" / "hafiza", {"makine": "arsiv", "rol": "uydu"})
        (ikinci / ".claude" / "hafiza" / "baslangic").write_text("2026-03-09\n")
        cfg = json.loads((self.ana_home / "ayar.json").read_text())
        cfg["defterler"]["is"]["uydular"].append({"ad": "arsiv", "ssh": "arsiv", "yol": ".claude/hafiza"})
        self.config(self.ana_home, cfg)
        self.assertEqual(self.run_cli(str(ikinci), "all").returncode, 0)
        self.both()
        there = self.uydu_home / "kayitlar"
        sent = (there / "haftalik" / f"{WEEK}.md").read_text(encoding="utf-8")
        self.assertIn("[arsiv](../uzak/arsiv/gunluk/2026-03-10.md)", sent)
        self.assertIn("arşiv makinesinde iş sözü", (there / "uzak" / "arsiv" / "gunluk" / "2026-03-10.md").read_text(encoding="utf-8"))
        self.assertFalse((there / "uzak" / "sunucu").exists())   # alıcının kendi günlüğü kendisine geri gitmez

    def test_iki_defter_ayni_uydu_kokune_yazamaz(self):
        u = {"ad": "sunucu", "ssh": "sunucu", "yol": ".claude/hafiza"}
        self.config(self.ana_home, {"makine": "dizustu", "defterler": {
            "is": {"onekler": ["/ev/is"], "rol": "ana", "uydular": [u]},
            "ozel": {"onekler": ["/ev/ozel"], "rol": "ana", "uydular": [u]}}})
        r = self.run_cli("ana", "status")
        self.assertEqual(r.returncode, 2)
        self.assertIn("aynı uyduda aynı yola", r.stderr)

    def test_secilen_defter_ana_degilse_tasima_hata_verir(self):
        self.config(self.ana_home, {"makine": "dizustu", "defterler": {
            "is": {"onekler": ["/ev/is"], "rol": "ana", "uydular": [{"ad": "sunucu", "ssh": "sunucu", "yol": ".claude/hafiza"}]},
            "ozel": {"onekler": ["/ev/ozel"]}}})
        self.assertEqual(self.run_cli("uydu", "all").returncode, 0)
        self.assertEqual(self.run_cli("ana", "--defter", "ozel", "pull").returncode, 2)
        self.assertEqual(self.run_cli("ana", "pull").returncode, 0)   # hepsi koşarken ana olmayan defter atlanır

    def test_ana_makinedeki_bag_gonderilmez(self):
        self.both()
        secret = self.ana / "anahtar"
        secret.write_text("GIZLI-ANAHTAR\n")
        os.symlink(secret, self.ana_home / "kayitlar" / "haftalik" / "2026-W01.md")
        os.link(secret, self.ana_home / "kayitlar" / "gunluk" / "2026-01-01.md")
        self.assertEqual(self.run_cli("ana", "all").returncode, 0)
        there = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                          for p in self.uydu_ev.rglob("*") if p.is_file())
        self.assertNotIn("GIZLI", there)

    def test_uyarilar_role_gore(self):
        self.assertEqual(self.run_cli("uydu", "all").returncode, 0)
        # uydu: pazartesi sabahı haftalık için dırdır etmez, iki gün sonra "gelmedi" der
        mon = self.run_cli("uydu", "status", now="2026-03-16T09:00:00").stdout
        self.assertNotIn("Geçen haftanın özeti", mon)
        wed = self.run_cli("uydu", "status", now="2026-03-18T09:00:00").stdout
        self.assertIn("Geçen haftanın özeti ana makineden gelmedi (2026-W11)", wed)
        # ana: uydudan üç gündür günlük gelmiyorsa söyler
        self.both()
        late = self.run_cli("ana", "status", now="2026-03-21T09:00:00").stdout
        self.assertIn("sunucu makinesinden 4 gündür günlük gelmiyor (son: 2026-03-16)", late)

    def test_eski_basliksiz_gunluk_duran_makinenin_sayilir(self):
        self.config(self.uydu_home, {"makine": "sunucu", "rol": "tek"})
        (self.uydu_home / "ayar.json").unlink()    # uydu henüz eski sürümle yazmış: makine ve dilim yok
        self.assertEqual(self.run_cli("uydu", "daily", "--date", "2026-03-10").returncode, 0)
        legacy = (self.uydu_home / "kayitlar" / "gunluk" / "2026-03-10.md").read_text(encoding="utf-8")
        self.assertNotIn("makine:", legacy)
        self.assertEqual(self.run_cli("ana", "all").returncode, 0)
        weekly = (self.ana_home / "kayitlar" / "haftalik" / f"{WEEK}.md").read_text(encoding="utf-8")
        self.assertIn("2026-03-10@sunucu", weekly)


class Birim(unittest.TestCase):
    """Süreç içi: model cevabını ve saf fonksiyonları sınar."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("HAFIZA_FAKE_MODEL", "1")
        import hafiza
        cls.h = hafiza

    def setUp(self):
        h = self.h
        self.root = Path(tempfile.mkdtemp(prefix="hafiza-birim-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.saved = (h.CUR, h.MAKINE)
        self.addCleanup(self.restore)
        h.MAKINE = "dizustu"
        h.activate(h.Defter("", self.root, ["-yok"], "ana", [{"ad": "sunucu", "ssh": "sunucu", "yol": "x"}]))
        self.day = dt.date(2026, 3, 10)
        for path, machine in ((h.daily_path(self.day), "dizustu"),
                              (h.REMOTE_DIR / "sunucu" / "gunluk" / "2026-03-10.md", "sunucu")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"# Günlük\n<!-- hafiza:gunluk v1 · tarih: 2026-03-10 · oturum: 1 · söz: 1 · "
                            f"makine: {machine} · dilim: {h.TZ.key} · üretildi: x · model: deneme -->\n", encoding="utf-8")

    def restore(self):
        self.h.MAKINE = self.saved[1]
        self.h.activate(self.saved[0])

    def weekly_with(self, answer):
        h = self.h
        real = h.ask_model
        h.ask_model = lambda prompt, model, fake=None: answer
        try:
            return h.make_weekly("2026-W11", force=True).read_text(encoding="utf-8")
        finally:
            h.ask_model = real

    def test_listede_olmayan_gun_makine_cifti_yazilmaz(self):
        text = self.weekly_with({
            "gunler": {"2026-03-10": "gün"},
            "konular": [{"baslik": "Gerçek", "ozet": "o", "gunler": ["2026-03-10@sunucu"]},
                        {"baslik": "Uydurma makine", "ozet": "o", "gunler": ["2026-03-10@baskasi"]},
                        {"baslik": "Makinesiz", "ozet": "o", "gunler": ["2026-03-10"]}],
            "terfi_onerileri": [], "acik_kalanlar": []})
        self.assertIn("### Gerçek", text)
        self.assertIn("[Sal 10 Mar@sunucu](../uzak/sunucu/gunluk/2026-03-10.md)", text)
        self.assertNotIn("Uydurma makine", text)
        self.assertNotIn("Makinesiz", text)

    def test_hicbir_kaynak_gecerli_degilse_ozet_yazilmaz(self):
        with self.assertRaises(RuntimeError):
            self.weekly_with({"gunler": {}, "konular": [{"baslik": "x", "ozet": "o", "gunler": ["2026-03-10"]}],
                              "terfi_onerileri": [], "acik_kalanlar": []})
        self.assertFalse(self.h.weekly_path("2026-W11").exists())

    def test_baska_saat_dilimiyle_kesilen_gun_birlestirilmez(self):
        h = self.h
        p = h.REMOTE_DIR / "sunucu" / "gunluk" / "2026-03-10.md"
        p.write_text(p.read_text(encoding="utf-8").replace(h.TZ.key, "America/New_York"), encoding="utf-8")
        self.assertEqual([s["ref"] for s in h.week_sources("2026-W11")], ["2026-03-10@dizustu"])

    def test_bag_izlenmeden_okunur(self):
        h = self.h
        real = self.root / "gercek.md"
        real.write_text("içerik")
        os.symlink(real, self.root / "sembolik.md")
        os.link(real, self.root / "sabit.md")
        self.assertIsNone(h.read_plain(self.root / "sembolik.md"))
        self.assertIsNone(h.read_plain(self.root / "sabit.md"))      # iki adı olan dosya
        os.unlink(self.root / "sabit.md")
        self.assertEqual(h.read_plain(real), "içerik".encode())

    def test_yarida_kesilen_yeniden_yazim_kaydi_adsiz_birakmaz(self):
        h = self.h
        p = self.root / "kayit.md"
        p.write_text("eski")
        real = h.write_atomic
        def boom(*a, **k):
            raise OSError("disk doldu")
        h.write_atomic = boom
        try:
            with self.assertRaises(OSError):
                h.replace_keeping(p, "yeni", "kayıt")
        finally:
            h.write_atomic = real
        self.assertEqual(p.read_text(), "eski")
        h.replace_keeping(p, "yeni", "kayıt")
        self.assertEqual(p.read_text(), "yeni")
        self.assertEqual(sorted(b.read_text() for b in self.root.glob("kayit.md.onceki-*")), ["eski", "eski"])

    def test_baska_dilimle_kesilmis_yerel_gun_de_birlestirilmez(self):
        h = self.h
        p = h.daily_path(self.day)
        p.write_text(p.read_text(encoding="utf-8").replace(h.TZ.key, "America/New_York"), encoding="utf-8")
        self.assertEqual([s["ref"] for s in h.week_sources("2026-W11")], ["2026-03-10@sunucu"])

    def test_baglanti_cevirisi(self):
        h = self.h
        text = "a [x](../gunluk/2026-03-10.md) b [y](../uzak/sunucu/gunluk/2026-03-10.md) c [z](../uzak/ucuncu/gunluk/2026-03-10.md) [w](../haftalik/2026-W11.md)"
        self.assertEqual(h.localize(text, "dizustu", "sunucu"),
                         "a [x](../uzak/dizustu/gunluk/2026-03-10.md) b [y](../gunluk/2026-03-10.md) "
                         "c [z](../uzak/ucuncu/gunluk/2026-03-10.md) [w](../haftalik/2026-W11.md)")

    def test_aylik_kaynak_haftalik_yenilenince_bayat(self):
        h = self.h
        h.WEEKLY_DIR.mkdir(parents=True)
        h.MONTHLY_DIR.mkdir(parents=True)
        h.weekly_path("2026-W10").write_text("# H\n<!-- hafiza:haftalik v1 · üretildi: 2026-03-09T03:00:00+03:00 · model: x -->\n")
        h.monthly_path("2026-03").write_text("# A\n<!-- hafiza:aylik v1 · üretildi: 2026-04-07T03:00:00+03:00 · model: x -->\n")
        self.assertFalse(h.monthly_stale("2026-03"))
        h.weekly_path("2026-W10").write_text("# H\n<!-- hafiza:haftalik v1 · üretildi: 2026-04-08T03:00:00+03:00 · model: x -->\n")
        self.assertTrue(h.monthly_stale("2026-03"))


if __name__ == "__main__":
    unittest.main()
