"""memory-sync testleri: iki yerel dizinle, ağa çıkmadan (rsync ve git ister).

Koşmak için: python3 -m unittest discover -s skills/memory-sync/tests
"""
import contextlib
import datetime
import fcntl
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sync = importlib.import_module("sync")

NOTE = """---
name: {name}
metadata:
  type: feedback
  modified: {modified}
---

{body}
"""


def note(name, body, modified="2026-01-01T10:00:00.000Z"):
    return NOTE.format(name=name, body=body, modified=modified)


@unittest.skipUnless(shutil.which("rsync") and shutil.which("git"), "rsync ve git ister")
class Esitleme(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="memory-sync-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.local = self.tmp / "yerel"
        self.remote = self.tmp / "uzak"
        self.local.mkdir()
        self.remote.mkdir()
        os.environ["MEMORY_SYNC_HOME"] = str(self.tmp / "durum")
        self.addCleanup(os.environ.pop, "MEMORY_SYNC_HOME", None)

    # --- yardımcılar ----------------------------------------------------------

    def run_sync(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = sync.main(list(argv))
        return rc, out.getvalue() + err.getvalue()

    def init(self, *extra):
        return self.run_sync("init", "--name", "deneme", "--local", str(self.local), "--remote-dir", str(self.remote),
                             "--local-label", "dizustu", "--remote-label", "sunucu", *extra)

    def both(self, name, text):
        (self.local / name).write_text(text, encoding="utf-8")
        (self.remote / name).write_text(text, encoding="utf-8")

    def seeded(self, n=6):
        """İki tarafta aynı n not + bir indeks; eşleşme kurulmuş."""
        for i in range(n):
            self.both(f"not-{i}.md", note(f"not-{i}", f"gövde {i}\nikinci satır\nüçüncü satır"))
        self.both("MEMORY.md", "# İndeks\n\n- [not-0](not-0.md) — ilk\n- [not-1](not-1.md) — ikinci\n")
        rc, out = self.init()
        self.assertEqual(rc, 0, out)

    def state(self, name):
        return self.tmp / "durum" / "deneme" / name

    def read(self, side, name):
        return (side / name).read_text(encoding="utf-8")

    def patch(self, obj, attr, value):
        real = getattr(obj, attr, None)
        setattr(obj, attr, value)
        self.addCleanup(setattr, obj, attr, real)

    # --- init -----------------------------------------------------------------

    def test_init_hicbir_notu_degistirmez(self):
        self.both("ayni.md", "aynı\n")
        (self.local / "yalniz-yerel.md").write_text("y\n")
        (self.remote / "yalniz-uzak.md").write_text("u\n")
        (self.local / "farkli.md").write_text("bir\n")
        (self.remote / "farkli.md").write_text("iki\n")
        rc, out = self.init()
        self.assertEqual(rc, 0, out)
        self.assertEqual(sorted(p.name for p in self.local.iterdir()), ["ayni.md", "farkli.md", "yalniz-yerel.md"])
        self.assertEqual(sorted(p.name for p in self.remote.iterdir()), ["ayni.md", "farkli.md", "yalniz-uzak.md"])
        self.assertEqual([p.name for p in self.state("ortak").iterdir()], ["ayni.md"],
                         "ortak sürüm yalnız iki tarafta aynı olan dosyadır")
        self.assertIn("iki tarafta aynı: 1", out)
        self.assertIn("iki tarafta farklı: 1", out)

    def test_init_ikinci_kez_force_ister(self):
        self.init()
        rc, out = self.init()
        self.assertEqual(rc, 3)
        self.assertIn("zaten kurulu", out)
        rc, _ = self.init("--force")
        self.assertEqual(rc, 0)

    def test_init_sonrasi_ilk_esitleme_kimseyi_ezmez(self):
        self.both("ayni.md", "aynı\n")
        (self.local / "yalniz-yerel.md").write_text("y\n")
        (self.remote / "yalniz-uzak.md").write_text("u\n")
        (self.local / "farkli.md").write_text("bir\n")
        (self.remote / "farkli.md").write_text("iki\n")
        self.init()
        rc, out = self.run_sync()
        self.assertEqual(rc, 1, out)  # farkli.md çakışma
        self.assertEqual(self.read(self.remote, "yalniz-yerel.md"), "y\n")
        self.assertEqual(self.read(self.local, "yalniz-uzak.md"), "u\n")
        self.assertEqual(self.read(self.local, "farkli.md"), "bir\n")
        self.assertEqual(self.read(self.remote, "farkli.md"), "iki\n")
        self.assertIn("farkli.md", self.state("DIKKAT.md").read_text(encoding="utf-8"))

    def test_kurulmamis_eslesme_soyler(self):
        rc, out = self.run_sync()
        self.assertEqual(rc, 2)
        self.assertIn("init", out)

    def test_ayni_adli_iki_taraf_reddedilir(self):
        rc, out = self.run_sync("init", "--name", "x", "--local", str(self.local), "--remote-dir", str(self.remote),
                                "--local-label", "a", "--remote-label", "a")
        self.assertEqual(rc, 3)

    # --- tek yönlü değişiklikler -----------------------------------------------

    def test_tek_tarafta_degisen_ve_yeni_kopyalanir(self):
        self.seeded()
        (self.local / "not-0.md").write_text(note("not-0", "yerelde değişti"))
        (self.remote / "not-1.md").write_text(note("not-1", "uzakta değişti"))
        (self.local / "yeni-yerel.md").write_text("yy\n")
        (self.remote / "yeni-uzak.md").write_text("yu\n")
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        for name in ("not-0.md", "not-1.md", "yeni-yerel.md", "yeni-uzak.md"):
            self.assertEqual(self.read(self.local, name), self.read(self.remote, name), name)
        self.assertIn("yerelde değişti", self.read(self.remote, "not-0.md"))
        self.assertIn("uzakta değişti", self.read(self.local, "not-1.md"))
        rc, out = self.run_sync("--dry-run")
        self.assertIn("sunucu->dizustu 0, dizustu->sunucu 0", out, "ikinci koşuda iş kalmamalı")

    def test_silme_yayilir(self):
        self.seeded()
        (self.local / "not-0.md").unlink()
        (self.remote / "not-1.md").unlink()
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        self.assertFalse((self.remote / "not-0.md").exists())
        self.assertFalse((self.local / "not-1.md").exists())
        self.assertFalse((self.state("ortak") / "not-0.md").exists())

    def test_silinen_ama_otede_degisen_cakismadir(self):
        self.seeded()
        (self.local / "not-0.md").unlink()
        (self.remote / "not-0.md").write_text(note("not-0", "uzakta değişti"))
        rc, out = self.run_sync()
        self.assertEqual(rc, 1, out)
        self.assertFalse((self.local / "not-0.md").exists(), "iki taraf da olduğu gibi kalır")
        self.assertIn("uzakta değişti", self.read(self.remote, "not-0.md"))

    # --- iki tarafta değişiklik -------------------------------------------------

    def test_farkli_satirlar_birlesir_ve_yeni_damga_kalir(self):
        self.seeded()
        base = self.read(self.local, "not-0.md")
        (self.local / "not-0.md").write_text(
            base.replace("gövde 0", "gövde 0 (yerel)").replace("10:00:00", "11:00:00"))
        (self.remote / "not-0.md").write_text(
            base.replace("üçüncü satır", "üçüncü satır (uzak)").replace("10:00:00", "12:00:00"))
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        merged = self.read(self.local, "not-0.md")
        self.assertEqual(merged, self.read(self.remote, "not-0.md"))
        self.assertIn("gövde 0 (yerel)", merged)
        self.assertIn("üçüncü satır (uzak)", merged)
        self.assertEqual(merged.count("modified:"), 1, "damga satırı çoğalmamalı")
        self.assertIn("modified: 2026-01-01T12:00:00.000Z", merged, "yeni olan damga kalır")
        self.assertNotIn("__memory_sync", merged)

    def test_ayni_satirda_cakisan_not_oldugu_gibi_kalir(self):
        self.seeded()
        (self.local / "not-0.md").write_text(note("not-0", "yerel sürüm"))
        (self.remote / "not-0.md").write_text(note("not-0", "uzak sürüm"))
        rc, out = self.run_sync()
        self.assertEqual(rc, 1, out)
        self.assertIn("yerel sürüm", self.read(self.local, "not-0.md"))
        self.assertIn("uzak sürüm", self.read(self.remote, "not-0.md"))
        self.assertNotIn("<<<<<<<", self.read(self.local, "not-0.md"))
        rc, out = self.run_sync("status")
        self.assertIn("not-0.md", out)
        # Elle düzeltme: iki taraf aynı olunca uyarı kalkar ve ortak sürüm güncellenir.
        self.both("not-0.md", note("not-0", "karar verilmiş sürüm"))
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.state("DIKKAT.md").exists())
        self.assertIn("karar verilmiş", (self.state("ortak") / "not-0.md").read_text(encoding="utf-8"))

    def test_indekste_iki_tarafin_satirlari_da_kalir(self):
        self.seeded()
        base = self.read(self.local, "MEMORY.md")
        (self.local / "MEMORY.md").write_text(base + "- [yerel](yerel.md) — yerelde eklendi\n")
        (self.remote / "MEMORY.md").write_text(base + "- [uzak](uzak.md) — uzakta eklendi\n")
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        merged = self.read(self.local, "MEMORY.md")
        self.assertEqual(merged, self.read(self.remote, "MEMORY.md"))
        self.assertIn("yerelde eklendi", merged)
        self.assertIn("uzakta eklendi", merged)
        self.assertNotIn("<<<<<<<", merged)

    def test_iki_tarafta_ayni_degisiklik_yalniz_ortagi_gunceller(self):
        self.seeded()
        self.both("not-0.md", note("not-0", "ikisinde de aynı yeni hâl"))
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        self.assertIn("aynı yeni hâl", (self.state("ortak") / "not-0.md").read_text(encoding="utf-8"))
        self.assertEqual(list(self.state("yedekler").glob("*.tgz")) if self.state("yedekler").exists() else [], [],
                         "yazılacak bir şey yoksa yedek de alınmaz")

    # --- yolculuk etmeyenler ----------------------------------------------------

    def test_makineye_ozel_ve_tuhaf_adlar_yolculuk_etmez(self):
        self.seeded()
        (self.local / "machine-context.md").write_text("bu makine\n")
        (self.local / ".gizli.md").write_text("gizli\n")
        (self.local / "not.txt").write_text("md değil\n")
        (self.local / "-rf.md").write_text("tuhaf ad\n")
        (self.local / "boşluklu ad.md").write_text("tuhaf ad\n")
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        self.assertEqual(sorted(p.name for p in self.remote.iterdir()),
                         ["MEMORY.md"] + [f"not-{i}.md" for i in range(6)])

    def test_machine_local_listesi_ayarlanir(self):
        self.both("ortak.md", "o\n")
        self.init("--machine-local", "benim.md,oteki.md")
        (self.local / "benim.md").write_text("b\n")
        (self.local / "machine-context.md").write_text("artık yolculuk eder\n")
        self.run_sync()
        self.assertFalse((self.remote / "benim.md").exists())
        self.assertTrue((self.remote / "machine-context.md").exists())

    # --- sembolik bağlar ---------------------------------------------------------

    def secret(self):
        f = self.tmp / "gizli-anahtar"
        f.write_text("GİZLİ-İÇERİK\n", encoding="utf-8")
        return f

    def everything_under(self, d):
        return "".join(p.read_text(encoding="utf-8", errors="replace")
                       for p in d.rglob("*") if p.is_file() and not p.is_symlink())

    def test_yerel_bagin_gosterdigi_dosya_karsiya_gitmez(self):
        self.seeded()
        (self.local / "sizinti.md").symlink_to(self.secret())
        rc, out = self.run_sync()
        self.assertEqual(rc, 1, out)
        self.assertFalse((self.remote / "sizinti.md").exists())
        self.assertNotIn("GİZLİ-İÇERİK", self.everything_under(self.remote))
        self.assertNotIn("GİZLİ-İÇERİK", self.everything_under(self.tmp / "durum"))
        self.assertIn("sizinti.md", self.state("DIKKAT.md").read_text(encoding="utf-8"))

    def test_uzak_bag_bu_makinedeki_dosyayi_nota_cevirmez(self):
        self.seeded()
        (self.remote / "tuzak.md").symlink_to(self.secret())
        rc, out = self.run_sync()
        self.assertEqual(rc, 1, out)  # bağ bildirilir
        self.assertIn("tuzak.md", self.state("DIKKAT.md").read_text(encoding="utf-8"))
        self.assertFalse((self.local / "tuzak.md").exists())
        self.assertFalse((self.state("uzak") / "tuzak.md").exists(), "bağ kopyaya bile inmez")
        self.assertNotIn("GİZLİ-İÇERİK", self.everything_under(self.local))
        self.assertNotIn("GİZLİ-İÇERİK", self.everything_under(self.tmp / "durum"))

    def test_yerel_bagin_gosterdigi_dosya_ezilmez(self):
        self.seeded()
        target = self.secret()
        (self.local / "hedef.md").symlink_to(target)
        (self.remote / "hedef.md").write_text("uzaktan gelen not\n")
        rc, out = self.run_sync()
        self.assertEqual(rc, 1, out)
        self.assertEqual(target.read_text(encoding="utf-8"), "GİZLİ-İÇERİK\n")
        self.assertTrue((self.local / "hedef.md").is_symlink())
        self.assertEqual(self.read(self.remote, "hedef.md"), "uzaktan gelen not\n")

    def test_eslenmis_not_baga_cevrilirse_ne_gider_ne_silinir(self):
        self.seeded()
        before = self.read(self.remote, "not-0.md")
        (self.local / "not-0.md").unlink()
        (self.local / "not-0.md").symlink_to(self.secret())
        rc, out = self.run_sync()
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.read(self.remote, "not-0.md"), before)
        rc, out = self.run_sync("--dry-run")
        self.assertIn("BAĞ (eşitlenmez): not-0.md", out)

    def test_sabit_bagin_icerigi_karsiya_gitmez(self):
        self.seeded()
        os.link(self.secret(), self.local / "sabit.md")
        rc, out = self.run_sync()
        self.assertEqual(rc, 1, out)
        self.assertFalse((self.remote / "sabit.md").exists())
        self.assertNotIn("GİZLİ-İÇERİK", self.everything_under(self.remote))
        self.assertIn("sabit.md", self.state("DIKKAT.md").read_text(encoding="utf-8"))

    def test_sabit_bagli_hedef_dosya_ezilmez(self):
        self.seeded()
        target = self.secret()
        (self.local / "not-0.md").unlink()
        os.link(target, self.local / "not-0.md")
        (self.remote / "not-0.md").write_text(note("not-0", "uzaktan yeni içerik"))
        rc, out = self.run_sync()
        self.assertEqual(rc, 1, out)
        self.assertEqual(target.read_text(encoding="utf-8"), "GİZLİ-İÇERİK\n")

    def test_gelen_not_yerinde_degil_ad_uzerine_yazilir(self):
        """Eşitlenen dosya yerinde açılıp yazılmaz: eski içerik başka bir adla tutuluyorsa o ad değişmez."""
        self.seeded()
        self.run_sync()
        (self.remote / "not-0.md").write_text(note("not-0", "uzakta değişti"))
        before = (self.local / "not-0.md").stat().st_ino
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        self.assertIn("uzakta değişti", self.read(self.local, "not-0.md"))
        self.assertNotEqual((self.local / "not-0.md").stat().st_ino, before, "yeni dosya adın üzerine taşınmalı")
        self.assertEqual([p.name for p in self.local.iterdir() if p.name.startswith(".yaziliyor")], [])

    def test_init_bagi_ortak_surume_almaz(self):
        s = self.secret()
        (self.local / "bag.md").symlink_to(s)
        (self.remote / "bag.md").write_text(s.read_text(encoding="utf-8"), encoding="utf-8")
        self.both("ayni.md", "a\n")
        rc, out = self.init()
        self.assertEqual(rc, 0, out)
        self.assertEqual([p.name for p in self.state("ortak").iterdir()], ["ayni.md"])

    # --- güvenlik ağı -----------------------------------------------------------

    def test_notlarinin_cogunu_yitiren_taraf_esitlenmez(self):
        self.seeded(8)
        for i in range(6):
            (self.local / f"not-{i}.md").unlink()
        rc, out = self.run_sync()
        self.assertEqual(rc, 3, out)
        self.assertEqual(len(list(self.remote.glob("not-*.md"))), 8, "öteki tarafta hiçbir şey silinmemeli")
        self.assertIn("eşitlenmedi", self.state("DIKKAT.md").read_text(encoding="utf-8"))

    def test_bosalan_taraf_az_notla_da_esitlenmez(self):
        self.both("tek.md", "t\n")
        self.both("iki.md", "i\n")
        self.init()
        (self.local / "tek.md").unlink()
        (self.local / "iki.md").unlink()
        rc, _ = self.run_sync()
        self.assertEqual(rc, 3)
        self.assertTrue((self.remote / "tek.md").exists())

    def test_az_notlu_eslesme_calisir(self):
        self.both("tek.md", "t\n")
        self.init()
        (self.local / "yeni.md").write_text("y\n")
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        self.assertTrue((self.remote / "yeni.md").exists())

    def test_yazmadan_once_iki_taraf_yedeklenir(self):
        self.seeded()
        (self.local / "not-0.md").write_text(note("not-0", "değişti"))
        self.run_sync()
        names = sorted(p.name.split("-", 2)[2] for p in self.state("yedekler").glob("*.tgz"))
        self.assertEqual(names, ["dizustu.tgz", "sunucu.tgz"])

    def test_plan_ile_yazma_arasinda_degisen_uzak_yazilmaz(self):
        self.seeded()
        (self.local / "not-0.md").write_text(note("not-0", "yerelde değişti"))
        real = sync.Cift.remote_state
        calls = []

        def remote_state(c):
            calls.append(1)
            if len(calls) == 2:  # plan yapıldı, yazmadan önceki yeniden okuma
                (self.remote / "not-3.md").write_text(note("not-3", "araya girdi"))
            return real(c)

        self.patch(sync.Cift, "remote_state", remote_state)
        rc, out = self.run_sync()
        self.assertEqual(rc, 3, out)
        self.assertNotIn("yerelde değişti", self.read(self.remote, "not-0.md"))
        self.assertIn("yeniden koş", self.state("DIKKAT.md").read_text(encoding="utf-8"))

    def test_kuru_kosu_yazmaz(self):
        self.seeded()
        (self.local / "not-0.md").write_text(note("not-0", "değişti"))
        rc, out = self.run_sync("--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("dizustu->sunucu: not-0.md", out)
        self.assertNotIn("değişti", self.read(self.remote, "not-0.md"))
        self.assertFalse(self.state("son-basari").exists())

    def test_ulasilamayan_uzak_sessiz_kodla_cikar(self):
        self.seeded()
        shutil.rmtree(self.remote)
        rc, out = self.run_sync()
        self.assertEqual(rc, 4, out)
        self.assertFalse(self.state("DIKKAT.md").exists(), "tek seferlik ulaşılamama uyarı yazmaz")

    # --- öteki taraftaki bağlar ve not olmayan dosyalar --------------------------

    def test_uzakta_baga_cevrilen_not_silinmis_sayilmaz(self):
        self.seeded()
        before = self.read(self.local, "not-0.md")
        (self.remote / "not-0.md").unlink()
        (self.remote / "not-0.md").symlink_to(self.secret())
        rc, out = self.run_sync()
        self.assertEqual(self.read(self.local, "not-0.md"), before, "değişmemiş yerel not silinmemeli")
        self.assertTrue((self.state("ortak") / "not-0.md").exists(), "ortak sürüm de yerinde kalır")
        self.assertEqual(rc, 1, out)
        self.assertTrue((self.remote / "not-0.md").is_symlink())
        self.assertIn("not-0.md", self.state("DIKKAT.md").read_text(encoding="utf-8"))
        rc, out = self.run_sync("--dry-run")
        self.assertIn("not-0.md", out)
        self.assertNotIn("silinecek: not-0.md", out)

    def test_uzaktaki_sabit_bagin_icerigi_gelmez(self):
        self.seeded()
        before = self.read(self.local, "not-1.md")
        (self.remote / "not-1.md").unlink()
        os.link(self.secret(), self.remote / "not-1.md")
        os.link(self.secret_two(), self.remote / "yeni-sabit.md")
        rc, out = self.run_sync()
        self.assertEqual(self.read(self.local, "not-1.md"), before)
        self.assertFalse((self.local / "yeni-sabit.md").exists())
        for secret in ("GİZLİ-İÇERİK", "İKİNCİ-GİZLİ"):
            self.assertNotIn(secret, self.everything_under(self.local))
            self.assertNotIn(secret, self.everything_under(self.tmp / "durum"))
        self.assertEqual(rc, 1, out)
        dikkat = self.state("DIKKAT.md").read_text(encoding="utf-8")
        self.assertIn("not-1.md", dikkat)
        self.assertIn("yeni-sabit.md", dikkat)

    def secret_two(self):
        f = self.tmp / "ikinci-anahtar"
        f.write_text("İKİNCİ-GİZLİ\n", encoding="utf-8")
        return f

    def test_uzaktaki_not_olmayan_dosyalar_kopyaya_ve_yedege_inmez(self):
        self.seeded()
        (self.remote / "alt").mkdir()
        (self.remote / "alt" / "derin.md").write_text("ALT-DİZİN\n")
        (self.remote / ".gizli.md").write_text("GİZLİ-DOSYA\n")
        (self.remote / "not.txt").write_text("MD-DEĞİL\n")
        (self.remote / "machine-context.md").write_text("ÖTEKİ-MAKİNE\n")
        (self.local / "not-0.md").write_text(note("not-0", "değişti"))  # yedek alınsın
        rc, out = self.run_sync()
        for text in ("ALT-DİZİN", "GİZLİ-DOSYA", "MD-DEĞİL", "ÖTEKİ-MAKİNE"):
            self.assertNotIn(text, self.everything_under(self.state("uzak")), text)
        self.assertEqual(rc, 0, out)
        remote_backup = list(self.state("yedekler").glob("*-sunucu.tgz"))
        self.assertEqual(len(remote_backup), 1)
        with tarfile.open(remote_backup[0]) as tar:
            members = sorted(m.name for m in tar.getmembers() if m.name != ".")
        self.assertEqual(members, sorted([f"./not-{i}.md" for i in range(6)] + ["./MEMORY.md"]),
                         "öteki tarafın yedeği yalnız notları taşır")

    # --- eşitleme sırasında değişen dosyalar --------------------------------------

    def test_plan_ile_yazma_arasinda_degisen_yerel_not_ezilmez(self):
        self.seeded()
        (self.remote / "not-1.md").write_text(note("not-1", "uzakta değişti"))
        real = sync.plan

        def plan(*args, **kw):
            p = real(*args, **kw)
            (self.local / "not-1.md").write_text(note("not-1", "kullanıcı o arada yazdı"))
            return p

        self.patch(sync, "plan", plan)
        rc, out = self.run_sync()
        self.assertIn("kullanıcı o arada yazdı", self.read(self.local, "not-1.md"))
        self.assertEqual(rc, 3, out)
        self.assertIn("yeniden koş", self.state("DIKKAT.md").read_text(encoding="utf-8"))

    def test_plan_ile_silme_arasinda_degisen_yerel_not_silinmez(self):
        self.seeded()
        (self.remote / "not-2.md").unlink()
        real = sync.plan

        def plan(*args, **kw):
            p = real(*args, **kw)
            (self.local / "not-2.md").write_text(note("not-2", "kullanıcı o arada yazdı"))
            return p

        self.patch(sync, "plan", plan)
        rc, out = self.run_sync()
        self.assertTrue((self.local / "not-2.md").exists(), "o arada yazılan not silinmemeli")
        self.assertIn("kullanıcı o arada yazdı", self.read(self.local, "not-2.md"))
        self.assertEqual(rc, 3, out)

    def test_gonderimden_sonra_yapilan_yerel_duzenleme_kaybolmaz(self):
        """Ortak sürüm yerel dosyadan yeniden okunursa o arada yazılan düzenleme ortak sayılır ve
        sonraki koşu onu öteki taraftaki eski içerikle ezer."""
        self.seeded()
        (self.local / "not-0.md").write_text(note("not-0", "ilk düzenleme"))
        real = sync.Cift.push

        def push(c, *args, **kw):
            real(c, *args, **kw)
            (self.local / "not-0.md").write_text(note("not-0", "ikinci düzenleme"))

        self.patch(sync.Cift, "push", push)
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        self.patch(sync.Cift, "push", real)
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        self.assertIn("ikinci düzenleme", self.read(self.local, "not-0.md"))
        self.assertIn("ikinci düzenleme", self.read(self.remote, "not-0.md"))

    def _remote_changes_before_commit(self, name, text):
        """Öteki taraf son denetimden sonra, yazma başlamadan hemen önce değişir."""
        real = sync.Cift.push

        def push(c, *args, **kw):
            (self.remote / name).write_text(text)
            return real(c, *args, **kw)

        self.patch(sync.Cift, "push", push)

    def test_son_denetimden_sonra_degisen_uzak_not_ezilmez(self):
        self.seeded()
        (self.local / "not-0.md").write_text(note("not-0", "yerelde değişti"))
        self._remote_changes_before_commit("not-0.md", "uzakta son anda yazıldı\n")
        rc, out = self.run_sync()
        self.assertEqual(self.read(self.remote, "not-0.md"), "uzakta son anda yazıldı\n")
        self.assertEqual(rc, 3, out)
        self.assertEqual([p.name for p in self.remote.iterdir() if p.name.startswith(".")], [],
                         "gönderilen geçici dosya geride kalmaz")

    def test_son_denetimden_sonra_degisen_uzak_not_silinmez(self):
        self.seeded()
        (self.local / "not-0.md").unlink()
        self._remote_changes_before_commit("not-0.md", "uzakta son anda yazıldı\n")
        rc, out = self.run_sync()
        self.assertTrue((self.remote / "not-0.md").exists(), "son anda yazılan uzak not silinmemeli")
        self.assertEqual(self.read(self.remote, "not-0.md"), "uzakta son anda yazıldı\n")
        self.assertEqual(rc, 3, out)

    # --- kuru koşu ve durum dosyaları ---------------------------------------------

    def test_kuru_kosu_durum_dizinine_yazmaz(self):
        self.seeded()
        if os.path.lexists(self.state(".kilit")):
            os.unlink(self.state(".kilit"))
        shutil.rmtree(self.state("uzak"))
        (self.remote / "yeni.md").write_text("yeni\n")
        before = sorted(str(p.relative_to(self.tmp)) for p in (self.tmp / "durum").rglob("*"))
        rc, out = self.run_sync("--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("sunucu->dizustu: yeni.md", out)
        after = sorted(str(p.relative_to(self.tmp)) for p in (self.tmp / "durum").rglob("*"))
        self.assertEqual(after, before)

    def test_kuru_kosu_cakismayi_kodla_soyler(self):
        self.seeded()
        (self.local / "not-0.md").write_text(note("not-0", "yerel sürüm"))
        (self.remote / "not-0.md").write_text(note("not-0", "uzak sürüm"))
        rc, out = self.run_sync("--dry-run")
        self.assertEqual(rc, 1, out)
        self.assertIn("ÇAKIŞMA: not-0.md", out)

    def test_durum_dosyalari_bagin_icinden_yazilmaz(self):
        self.seeded()
        victim = self.tmp / "kurban.txt"
        victim.write_text("KURBAN\n")
        if os.path.lexists(self.state(".kilit")):
            os.unlink(self.state(".kilit"))
        os.symlink(victim, self.state(".kilit"))
        rc, _ = self.run_sync()
        self.assertEqual(victim.read_text(), "KURBAN\n", ".kilit bağının hedefi kırpılmamalı")
        os.unlink(self.state(".kilit"))
        self.state("DIKKAT.md").unlink() if self.state("DIKKAT.md").exists() else None
        os.symlink(victim, self.state("DIKKAT.md"))
        (self.local / "not-0.md").write_text(note("not-0", "yerel sürüm"))
        (self.remote / "not-0.md").write_text(note("not-0", "uzak sürüm"))
        rc, out = self.run_sync()
        self.assertEqual(rc, 1, out)
        self.assertEqual(victim.read_text(), "KURBAN\n", "DIKKAT.md bağının hedefi ezilmemeli")
        self.assertFalse(self.state("DIKKAT.md").is_symlink())

    def test_bag_olan_yerel_kok_icerigiyle_yedeklenir(self):
        real = self.tmp / "gercek-hafiza"
        self.local.rename(real)
        self.local.symlink_to(real)
        self.seeded()
        (real / "not-0.md").write_text(note("not-0", "değişti"))
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        backup = next(self.state("yedekler").glob("*-dizustu.tgz"))
        with tarfile.open(backup) as tar:
            files = [m.name for m in tar.getmembers() if m.isfile()]
        self.assertIn("./not-0.md", files)

    def test_ayni_saniyedeki_yedekler_birbirini_ezmez(self):
        self.seeded()
        c = sync.Cift("deneme")
        fixed = datetime.datetime(2026, 1, 2, 3, 4, 5)

        class Saat(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed

        self.patch(sync, "datetime", types.SimpleNamespace(datetime=Saat))
        c.backup(self.local, "dizustu")
        (self.local / "not-0.md").write_text(note("not-0", "değişti"))
        c.backup(self.local, "dizustu")
        archives = sorted(self.state("yedekler").glob("*.tgz"))
        self.assertEqual(len(archives), 2, "aynı saniyedeki ikinci yedek ilkini ezmemeli")

    def test_yedekler_yalniz_sahibince_okunur(self):
        self.seeded()
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        (self.local / "not-0.md").write_text(note("not-0", "değişti"))
        rc, out = self.run_sync()
        archives = sorted(self.state("yedekler").glob("*.tgz"))
        self.assertEqual(len(archives), 2, out)
        for a in archives:
            self.assertEqual(a.stat().st_mode & 0o077, 0, a.name)
        self.assertEqual(self.state("yedekler").stat().st_mode & 0o077, 0)
        self.assertEqual(rc, 0, out)

    # --- init --force -------------------------------------------------------------

    def test_init_force_kosan_eslesmenin_ortagina_dokunmaz(self):
        self.seeded()
        (self.remote / "not-0.md").write_text(note("not-0", "uzakta değişti"))
        before = sorted(p.name for p in self.state("ortak").iterdir())
        fd = os.open(self.state(".kilit"), os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        real_rmtree = shutil.rmtree
        rebuilt = []
        self.patch(sync.shutil, "rmtree", lambda p, *a, **k: (rebuilt.append(str(p)), real_rmtree(p, *a, **k)))
        rc, out = self.init("--force")
        self.assertFalse([p for p in rebuilt if "ortak" in p], "kilit tutulurken ortak sürüm silinmemeli")
        self.assertEqual(sorted(p.name for p in self.state("ortak").iterdir()), before)
        self.assertEqual(rc, 3, out)

    def test_yarida_kalan_init_sonrasi_esitleme_durur(self):
        self.seeded()
        (self.local / "not-0.md").write_text(note("not-0", "yerel sürüm"))
        real = sync.copy_regular
        calls = []

        def copy_regular(src, dst, *args, **kw):
            calls.append(dst)
            if len(calls) == 3:
                raise OSError("disk doldu")
            return real(src, dst, *args, **kw)

        self.patch(sync, "copy_regular", copy_regular)
        with self.assertRaises(OSError):
            self.init("--force")
        self.patch(sync, "copy_regular", real)
        rc, out = self.run_sync()
        self.assertEqual(rc, 3, out)
        self.assertIn("init", self.state("DIKKAT.md").read_text(encoding="utf-8"))
        self.assertIn("yerel sürüm", self.read(self.local, "not-0.md"))
        rc, out = self.init("--force")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_sync()
        self.assertIn(rc, (0, 1), out)

    # --- birleştirme yer tutucusu ---------------------------------------------------

    def test_birlestirme_not_metnindeki_yer_tutucuya_dokunmaz(self):
        text = "gövde\nikinci satır __memory_sync_modified__ burada\nüçüncü satır\ndördüncü\nbeşinci"
        self.both("yt.md", note("yt", text))
        self.both("a.md", "a\n")
        self.init()
        base = self.read(self.local, "yt.md")
        (self.local / "yt.md").write_text(base.replace("gövde", "gövde (yerel)").replace("10:00", "11:00"))
        (self.remote / "yt.md").write_text(base.replace("beşinci", "beşinci (uzak)").replace("10:00", "12:00"))
        rc, out = self.run_sync()
        self.assertEqual(rc, 0, out)
        merged = self.read(self.local, "yt.md")
        self.assertIn("ikinci satır __memory_sync_modified__ burada", merged)
        self.assertIn("modified: 2026-01-01T12:00:00.000Z", merged)

    # --- takılan aktarım -----------------------------------------------------------

    def test_takilan_aktarim_kilidi_birakir(self):
        self.seeded()
        (self.remote / "not-0.md").write_text(note("not-0", "uzakta değişti"))
        fake = self.tmp / "sahte-bin"
        fake.mkdir()
        (fake / "rsync").write_text("#!/bin/sh\nsleep 120 &\nsleep 120\n")
        (fake / "rsync").chmod(0o755)
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import sync; "
                "sync.TRANSFER_TIMEOUT = 2; sys.exit(sync.main(['--name', 'deneme']))")
        env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}")
        try:
            p = subprocess.run([sys.executable, "-c", code, str(Path(sync.__file__).parent)],
                               capture_output=True, text=True, env=env, timeout=30)
        except subprocess.TimeoutExpired:
            self.fail("takılan rsync 30 saniyede durdurulmadı")
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertIn("bitmedi", self.state("esitleme.log").read_text(encoding="utf-8"))

    # --- hook --------------------------------------------------------------------

    def hook(self):
        out = io.StringIO()
        stdin, sys.stdin = sys.stdin, io.StringIO("{}")
        try:
            with contextlib.redirect_stdout(out):
                rc = sync.main(["hook"])
        finally:
            sys.stdin = stdin
        self.assertEqual(rc, 0)
        return out.getvalue()

    def test_hook_sorun_yokken_susar(self):
        self.assertEqual(self.hook(), "", "eşleşme yokken")
        self.seeded()
        self.run_sync()
        self.assertEqual(self.hook(), "")

    def test_hook_cakismayi_ve_bayatligi_soyler(self):
        self.seeded()
        self.run_sync()
        (self.local / "not-0.md").write_text(note("not-0", "yerel"))
        (self.remote / "not-0.md").write_text(note("not-0", "uzak"))
        self.run_sync()
        msg = json.loads(self.hook())["hookSpecificOutput"]["additionalContext"]
        self.assertIn("not-0.md", msg)
        self.state("DIKKAT.md").unlink()
        old = self.state("son-basari").stat().st_mtime - 4 * 86400
        os.utime(self.state("son-basari"), (old, old))
        msg = json.loads(self.hook())["hookSpecificOutput"]["additionalContext"]
        self.assertIn("3 günden uzun", msg)


@unittest.skipUnless(shutil.which("rsync") and shutil.which("git"), "rsync ve git ister")
class SahteSsh(Esitleme):
    """Gerçek ayarın yolu: `uzak` dolu, `uzak_dizin` ev dizinine göre. ssh sahtedir: seçenekleri ve
    makine adını atar, komutu sahte bir "uzak ev dizininde" koşar. Ağa çıkmaz."""

    def setUp(self):
        super().setUp()
        self.remote_home = self.tmp / "uzak-ev"
        shutil.rmtree(self.remote)
        self.remote = self.remote_home / ".claude" / "projects" / "-ev-proje" / "memory"
        self.remote.mkdir(parents=True)
        fake = self.tmp / "sahte-bin"
        fake.mkdir()
        self.ssh_log = self.tmp / "ssh-cagrildi"
        (fake / "ssh").write_text(
            "#!/bin/sh\n"
            f"echo \"$@\" >> '{self.ssh_log}'\n"
            "while [ $# -gt 0 ]; do case \"$1\" in -o) shift 2 ;; -*) shift ;; *) break ;; esac; done\n"
            f"[ -f '{self.tmp}/ssh-kapali' ] && {{ echo 'ssh: connect: Connection refused' >&2; exit 255; }}\n"
            "shift\n"
            f"cd '{self.remote_home}' || exit 255\n"
            "exec sh -c \"$*\"\n")
        (fake / "ssh").chmod(0o755)
        self.addCleanup(os.environ.__setitem__, "PATH", os.environ["PATH"])
        os.environ["PATH"] = f"{fake}:{os.environ['PATH']}"

    def init(self, *extra):
        return self.run_sync("init", "--name", "deneme", "--local", str(self.local), "--remote", "sunucu",
                             "--remote-dir", ".claude/projects/-ev-proje/memory",
                             "--local-label", "dizustu", "--remote-label", "sunucu", *extra)

    def test_sahte_ssh_gercekten_kullanilir(self):
        self.seeded()
        (self.local / "not-0.md").write_text(note("not-0", "yerelde değişti"))
        self.run_sync()
        calls = self.ssh_log.read_text()
        self.assertIn("sunucu sh", calls)
        self.assertIn("rsync --server", calls)

    def test_ulasilamayan_ssh_kod_4(self):
        self.seeded()
        (self.tmp / "ssh-kapali").touch()
        rc, out = self.run_sync()
        self.assertEqual(rc, 4, out)
        self.assertFalse(self.state("DIKKAT.md").exists())

    # Testlerden yalnız uzak dizini doğrudan işaret eden ya da uzak'ı silenler burada anlamsızdır.
    test_ulasilamayan_uzak_sessiz_kodla_cikar = None
    test_ayni_adli_iki_taraf_reddedilir = None
    test_takilan_aktarim_kilidi_birakir = None


class Girdi(unittest.TestCase):
    """Uzak makineye giden komut ve ayar denetimi; ağ gerekmez."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="memory-sync-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.environ["MEMORY_SYNC_HOME"] = str(self.tmp)
        self.addCleanup(os.environ.pop, "MEMORY_SYNC_HOME", None)

    def cift(self, **kw):
        cfg = {"yerel_dizin": str(self.tmp), "uzak": "sunucu", "uzak_dizin": ".claude/projects/-ev-proje/memory"}
        cfg.update(kw)
        return sync.Cift("deneme", cfg)

    def test_yazma_betigi_tirnaklidir(self):
        h = "a" * 64
        script = self.cift().commit_script({"b+c.md": (None, h)}, {"a.md": h})
        self.assertIn("ayni b+c.md -\n", script)
        self.assertIn("mv -f -- .memory-sync-gelen-b+c.md b+c.md || exit 6", script)
        self.assertIn("rm -f -- a.md || exit 6", script)
        head = sync.REMOTE_HEAD.format(dir=sync.shlex.quote(self.cift().remote_dir))
        self.assertIn("cd -- .claude/projects/-ev-proje/memory ", head)

    def test_yazma_betigi_tuhaf_adi_reddeder(self):
        h = "a" * 64
        for bad in ("../x.md", "a b.md", "-rf.md", "x.md; rm -rf ~", "x"):
            with self.assertRaises(sync.Hata, msg=bad):
                self.cift().commit_script({}, {bad: h})
            with self.assertRaises(sync.Hata, msg=bad):
                self.cift().commit_script({bad: (None, h)}, {})

    def test_uzak_dizin_ve_makine_adi_denetlenir(self):
        for bad in ("a b", "x; rm -rf ~", "$(whoami)", "a'b"):
            with self.assertRaises(sync.Hata, msg=bad):
                self.cift(uzak_dizin=bad)
        for bad in ("-oProxyCommand=x", "a b", "x;y"):
            with self.assertRaises(sync.Hata, msg=bad):
                self.cift(uzak=bad)

    def test_uzak_dizin_ev_dizininin_disina_cikamaz(self):
        for bad in ("/etc", "/", "~/../x", "../x", "a/../../b", "a/..", "~root/x", "~", "~/"):
            with self.assertRaises(sync.Hata, msg=bad):
                self.cift(uzak_dizin=bad)
        self.assertEqual(self.cift(uzak_dizin="a/..b/c").remote_dir, "a/..b/c")

    def test_tilde_oneki_ev_dizinine_gore_okunur(self):
        self.assertEqual(self.cift(uzak_dizin="~/.claude/x").remote_dir, ".claude/x")

    def test_kopya_bagin_icinden_okumaz_ve_yazmaz(self):
        real = self.tmp / "gercek"
        real.write_text("içerik\n")
        link = self.tmp / "bag.md"
        link.symlink_to(real)
        with self.assertRaises(sync.Hata):
            sync.copy_regular(link, self.tmp / "cikti.md")
        self.assertFalse((self.tmp / "cikti.md").exists())
        src = self.tmp / "kaynak.md"
        src.write_text("yeni\n")
        with self.assertRaises(sync.Hata):
            sync.copy_regular(src, link)
        self.assertEqual(real.read_text(), "içerik\n")
        with self.assertRaises(sync.Hata):
            sync.read_regular(link)

    def test_kopya_sabit_bagi_okumaz_ve_icinden_yazmaz(self):
        real = self.tmp / "gercek"
        real.write_text("içerik\n")
        hard = self.tmp / "sabit.md"
        os.link(real, hard)
        with self.assertRaises(sync.Hata):
            sync.copy_regular(hard, self.tmp / "cikti.md")
        src = self.tmp / "kaynak.md"
        src.write_text("yeni\n")
        sync.copy_regular(src, hard)  # adın üzerine taşınır; öteki ad eski içeriğiyle kalır
        self.assertEqual(real.read_text(), "içerik\n")
        self.assertEqual(hard.read_text(), "yeni\n")

    def test_kopya_izin_ve_zamani_korur(self):
        src = self.tmp / "kaynak.md"
        src.write_text("x\n")
        os.chmod(src, 0o640)
        os.utime(src, (1_700_000_000, 1_700_000_000))
        sync.copy_regular(src, self.tmp / "hedef.md")
        st = (self.tmp / "hedef.md").stat()
        self.assertEqual(st.st_mode & 0o777, 0o640)
        self.assertEqual(int(st.st_mtime), 1_700_000_000)

    def test_kayip_kurali(self):
        self.assertTrue(sync.lost(0, 1))
        self.assertTrue(sync.lost(3, 8))
        self.assertFalse(sync.lost(4, 8))
        self.assertFalse(sync.lost(1, 3), "az notlu eşleşmede tek silme kayıp sayılmaz")
        self.assertFalse(sync.lost(0, 0))


if __name__ == "__main__":
    unittest.main()
