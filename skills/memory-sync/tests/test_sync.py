"""memory-sync testleri: iki yerel dizinle, ağa çıkmadan (rsync ve git ister).

Koşmak için: python3 -m unittest discover -s skills/memory-sync/tests
"""
import contextlib
import importlib
import io
import json
import os
import shutil
import sys
import tempfile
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
        self.assertEqual(rc, 0, out)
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
        real_pull = sync.Cift.pull
        calls = []

        def pull(c, dest):
            calls.append(dest)
            if len(calls) == 2:  # plan yapıldı, yazmadan önceki yeniden okuma
                (self.remote / "not-3.md").write_text(note("not-3", "araya girdi"))
            return real_pull(c, dest)

        sync.Cift.pull = pull
        self.addCleanup(setattr, sync.Cift, "pull", real_pull)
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

    def test_silme_komutu_tirnaklidir(self):
        cmd = self.cift().delete_command(["a.md", "b+c.md"])
        self.assertEqual(cmd[-2], "sunucu")
        self.assertEqual(cmd[-1], "cd -- .claude/projects/-ev-proje/memory && rm -f -- a.md b+c.md")

    def test_silme_tuhaf_adi_reddeder(self):
        for bad in ("../x.md", "a b.md", "-rf.md", "x.md; rm -rf ~", "x"):
            with self.assertRaises(sync.Hata, msg=bad):
                self.cift().delete_command([bad])

    def test_uzak_dizin_ve_makine_adi_denetlenir(self):
        for bad in ("a b", "x; rm -rf ~", "$(whoami)", "a'b"):
            with self.assertRaises(sync.Hata, msg=bad):
                self.cift(uzak_dizin=bad)
        for bad in ("-oProxyCommand=x", "a b", "x;y"):
            with self.assertRaises(sync.Hata, msg=bad):
                self.cift(uzak=bad)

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
