"""kur testleri: geçici bir ev dizininde, launchctl ve crontab çağırmadan.

Koşmak için: python3 -m unittest discover -s kurulum/tests
"""
import json
import os
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "kurulum"))
import kur  # noqa: E402


class Ev(unittest.TestCase):
    """Her test kendi ev dizininde koşar; PATH'in başında launchctl ve crontab'ın sahteleri durur."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="kur-test-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        self.fake = self.home / "sahte-bin"
        self.fake.mkdir()
        self.called = self.home / "zamanlayici-cagrildi"
        # Sahteler durum tutar: crontab yazılanı saklar, launchctl yüklü olanı hatırlar.
        state = self.home / "zamanlayici-durumu"
        (self.fake / "crontab").write_text(
            f"#!/bin/sh\necho crontab \"$@\" >> '{self.called}'\n"
            f"if [ \"$1\" = -l ]; then [ -f '{state}' ] || exit 1; cat '{state}'; exit 0; fi\n"
            f"cat > '{state}'\n")
        (self.fake / "launchctl").write_text(
            f"#!/bin/sh\necho launchctl \"$@\" >> '{self.called}'\n"
            f"case \"$1\" in\n print) [ -f '{state}' ] ;;\n bootstrap) touch '{state}' ;;\n"
            f" bootout) rm -f '{state}' ;;\nesac\n")
        for tool in ("launchctl", "crontab"):
            (self.fake / tool).chmod(0o755)
        self.claude = self.home / ".claude"

    def run_kur(self, *args):
        env = dict(os.environ, HOME=str(self.home), PATH=f"{self.fake}:{os.environ['PATH']}")
        return subprocess.run([sys.executable, str(REPO / "kurulum" / "kur.py"), *args],
                              capture_output=True, text=True, env=env, timeout=120)

    def settings(self):
        return json.loads((self.claude / "settings.json").read_text(encoding="utf-8"))

    def commands(self, event):
        return [h["command"] for g in self.settings()["hooks"].get(event, []) for h in g["hooks"]]


class Kurulum(Ev):
    def test_temiz_eve_kurar(self):
        p = self.run_kur("--no-schedule")
        self.assertEqual(p.returncode, 0, p.stderr)
        for s in kur.DEFAULT_SKILLS:
            self.assertTrue((self.claude / "skills" / s / "SKILL.md").is_file(), s)
        sh = self.claude / "skills" / "hafiza" / "hafiza.sh"
        self.assertTrue(sh.stat().st_mode & stat.S_IXUSR, "çalıştırma izni korunmalı")
        for f in ("codex-parallel-guard.py", "heavy-job-warn.py", "secret-guard.py", "memory-index-guard.sh"):
            self.assertTrue((self.claude / "hooks" / f).is_file(), f)
        self.assertEqual(len(self.commands("SessionStart")), 1)
        self.assertEqual(len(self.commands("PreToolUse")), 3)
        self.assertEqual(len(self.commands("PostToolUse")), 1)
        self.assertNotIn("env", self.settings(), "örnek env bloğu kendiliğinden yazılmaz")
        self.assertFalse(self.called.exists(), "--no-schedule zamanlayıcıya dokunmamalı")

    def test_pycache_kopyalanmaz(self):
        self.run_kur("--no-schedule")
        self.assertEqual(list((self.claude / "skills").rglob("__pycache__")), [])

    def test_ikinci_kosu_hicbir_seyi_degistirmez(self):
        self.run_kur("--no-schedule")
        before = (self.claude / "settings.json").read_bytes()
        p = self.run_kur("--no-schedule")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual((self.claude / "settings.json").read_bytes(), before)
        self.assertEqual(list(self.claude.glob("settings.json.bak-*")), [], "değişiklik yoksa yedek de yok")
        self.assertIn("dokunulmadı", p.stdout)

    def test_var_olan_ayarlar_ve_hooklar_kalir(self):
        self.claude.mkdir()
        mine = {"model": "x", "permissions": {"allow": ["Bash(ls:*)"]},
                "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "benim-hookum.sh"}]}],
                          "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "benim-kapim.py"}]}]}}
        (self.claude / "settings.json").write_text(json.dumps(mine))
        p = self.run_kur("--no-schedule")
        self.assertEqual(p.returncode, 0, p.stderr)
        s = self.settings()
        self.assertEqual(s["model"], "x")
        self.assertEqual(s["permissions"], mine["permissions"])
        self.assertIn("benim-hookum.sh", self.commands("SessionStart"))
        bash = [g for g in s["hooks"]["PreToolUse"] if g.get("matcher") == "Bash"]
        self.assertEqual(len(bash), 1, "aynı matcher için ikinci blok açılmaz")
        self.assertEqual(bash[0]["hooks"][0]["command"], "benim-kapim.py")
        backups = list(self.claude.glob("settings.json.bak-ajan-duzeni-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text()), mine)

    def test_baska_bicimde_bagli_hook_ikinci_kez_eklenmez(self):
        self.claude.mkdir()
        mine = {"hooks": {"SessionStart": [{"hooks": [
            {"type": "command", "command": f"{self.home}/.claude/skills/hafiza/hafiza.sh hook", "timeout": 30}]}]}}
        (self.claude / "settings.json").write_text(json.dumps(mine))
        self.run_kur("--no-schedule")
        self.assertEqual(len(self.commands("SessionStart")), 1)

    def test_bag_olan_settings_bag_kalir(self):
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        (dotfiles / "settings.json").write_text(json.dumps({"model": "x"}))
        self.claude.mkdir()
        (self.claude / "settings.json").symlink_to(dotfiles / "settings.json")
        p = self.run_kur("--no-schedule")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((self.claude / "settings.json").is_symlink(), "bağın yerine düz dosya konmamalı")
        real = json.loads((dotfiles / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(real["model"], "x")
        self.assertIn("SessionStart", real["hooks"])

    def test_bozuk_settings_hicbir_sey_yazmadan_durur(self):
        self.claude.mkdir()
        (self.claude / "settings.json").write_text("{ bozuk")
        p = self.run_kur("--no-schedule")
        self.assertEqual(p.returncode, 1)
        self.assertIn("geçerli JSON değil", p.stderr)
        self.assertEqual((self.claude / "settings.json").read_text(), "{ bozuk")
        self.assertFalse((self.claude / "skills").exists(), "ayar okunamıyorsa dosya da kopyalanmaz")

    def test_farkli_dosyaya_dokunmaz(self):
        target = self.claude / "hooks" / "memory-index-guard.sh"
        target.parent.mkdir(parents=True)
        target.write_text("# benim sürümüm\n")
        p = self.run_kur("--no-schedule")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(target.read_text(), "# benim sürümüm\n")
        self.assertIn("FARKLI", p.stdout)
        self.assertIn(str(target), p.stdout)

    def test_farkli_surumu_olan_skille_hic_dokunmaz(self):
        mine = self.claude / "skills" / "find-session"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("# benim find-session'ım\n")
        p = self.run_kur("--no-schedule")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(sorted(x.name for x in mine.rglob("*")), ["SKILL.md"],
                         "eksik dosyalar eklenmez: yarısı senin yarısı deponun bir skill olurdu")
        self.assertIn("hiçbir dosyasına dokunulmadı", p.stdout)
        self.assertTrue((self.claude / "skills" / "hafiza" / "SKILL.md").is_file(), "öteki skill'ler kurulur")
        self.run_kur("--no-schedule", "--overwrite")
        self.assertTrue((mine / "find-session.sh").is_file())
        self.assertEqual(len(list(mine.glob("SKILL.md.onceki-*"))), 1)

    def test_farkli_surumlu_skillin_hooku_baglanmaz(self):
        mine = self.claude / "skills" / "hafiza"
        mine.mkdir(parents=True)
        (mine / "hafiza.sh").write_text("#!/bin/sh\n# eski sürüm\n")
        p = self.run_kur("--no-schedule")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.commands("SessionStart"), [], "eski sürüm 'hook' komutunu tanımayabilir")
        self.assertIn("atlandı  hook hafiza", p.stdout)

    def test_overwrite_eskisini_saklar(self):
        target = self.claude / "hooks" / "memory-index-guard.sh"
        target.parent.mkdir(parents=True)
        target.write_text("# benim sürümüm\n")
        self.run_kur("--no-schedule", "--overwrite")
        self.assertEqual(target.read_bytes(), (REPO / "hooks" / "memory-index-guard.sh").read_bytes())
        kept = list(target.parent.glob("memory-index-guard.sh.onceki-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(), "# benim sürümüm\n")

    def test_hooks_listesi_yalniz_secileni_baglar(self):
        p = self.run_kur("--no-schedule", "--hooks", "hafiza")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(list(self.settings()["hooks"]), ["SessionStart"])
        self.assertFalse((self.claude / "hooks").exists(), "seçilmeyen hook'un dosyası da kopyalanmaz")

    def test_hooks_none_settings_yazmaz(self):
        self.run_kur("--no-schedule", "--hooks", "none")
        self.assertFalse((self.claude / "settings.json").exists())

    def test_skilli_olmayan_hook_baglanmaz(self):
        p = self.run_kur("--no-schedule", "--skills", "find-session", "--hooks", "hafiza")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("atlandı", p.stdout)
        self.assertFalse((self.claude / "settings.json").exists())

    def test_memory_sync_hooku_skill_ile_gelir(self):
        self.run_kur("--no-schedule")
        self.assertFalse(any("memory-sync" in c for c in self.commands("SessionStart")),
                         "skill kurulmadıysa hook'u da bağlanmaz")
        p = self.run_kur("--no-schedule", "--skills", "hafiza,memory-sync")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(sum("skills/memory-sync/sync.py" in c for c in self.commands("SessionStart")), 1)
        self.assertEqual(len(self.commands("SessionStart")), 2)

    def test_bilinmeyen_ad_reddedilir(self):
        p = self.run_kur("--no-schedule", "--hooks", "yok-boyle-bir-sey")
        self.assertEqual(p.returncode, 1)
        self.assertFalse(self.claude.exists())

    def test_kuru_kosu_yazmaz(self):
        p = self.run_kur("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.claude.exists())
        self.assertIn("kuru koşu", p.stdout)


class GeceIsi(Ev):
    """Zamanlama uçtan uca, sahte zamanlayıcıyla: bu platformun yolu gerçekten koşar."""

    def scheduled(self):
        if sys.platform == "darwin":
            plist = self.home / "Library" / "LaunchAgents" / (kur.LAUNCHD_LABEL + ".plist")
            return plist.read_bytes() if plist.exists() else b""
        state = self.home / "zamanlayici-durumu"
        return state.read_bytes() if state.exists() else b""

    @unittest.skipUnless(sys.platform == "darwin" or sys.platform.startswith("linux"), "launchd ya da cron ister")
    def test_bir_kez_kurulur(self):
        p = self.run_kur()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("gece işi kuruldu", p.stdout)
        first = self.scheduled()
        self.assertIn(b"skills/hafiza/hafiza.sh", first)
        self.assertTrue((self.claude / "hafiza" / "log").is_dir(), "günlüğün yazılacağı dizin hazır olmalı")
        calls = self.called.read_text().count("\n")
        p = self.run_kur()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("gece işi zaten kurulu", p.stdout)
        self.assertEqual(self.scheduled(), first)
        again = self.called.read_text().splitlines()[calls:]
        self.assertFalse([c for c in again if "bootstrap" in c or c.strip() == "crontab -"],
                         "ikinci koşu zamanlayıcıya yazmamalı")

    @unittest.skipUnless(sys.platform == "darwin", "launchd")
    def test_baska_adla_kurulu_ise_dokunmaz(self):
        agents = self.home / "Library" / "LaunchAgents"
        agents.mkdir(parents=True)
        (agents / "com.benim.hafiza.plist").write_text("<string>.claude/skills/hafiza/hafiza.sh all</string>")
        p = self.run_kur()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("zaten kurulu", p.stdout)
        self.assertFalse((agents / (kur.LAUNCHD_LABEL + ".plist")).exists())

    @unittest.skipUnless(sys.platform == "darwin" or sys.platform.startswith("linux"), "launchd ya da cron ister")
    def test_elle_degistirilmis_gece_isine_dokunmaz(self):
        """HAFIZA_* ayarları ve saat gece işinin kaydında yaşar; ikinci koşu onları silmemeli."""
        self.run_kur()
        if sys.platform == "darwin":
            plist = self.home / "Library" / "LaunchAgents" / (kur.LAUNCHD_LABEL + ".plist")
            d = plistlib.loads(plist.read_bytes())
            d["EnvironmentVariables"]["HAFIZA_MODEL_DAILY"] = "benim-modelim"
            plist.write_bytes(plistlib.dumps(d))
        else:
            state = self.home / "zamanlayici-durumu"
            state.write_text(state.read_text().replace("PATH=", "HAFIZA_MODEL_DAILY=benim-modelim PATH="))
        mine = self.scheduled()
        p = self.run_kur("--time", "05:30")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("farklı", p.stdout)
        self.assertIn("--overwrite", p.stdout)
        self.assertEqual(self.scheduled(), mine, "elle yapılan değişiklik yerinde kalmalı")
        p = self.run_kur("--time", "05:30", "--overwrite")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn(b"benim-modelim", self.scheduled())
        if sys.platform == "darwin":
            kept = list((self.home / "Library" / "LaunchAgents").glob("*.onceki-*"))
        else:
            kept = list((self.claude / "hafiza").glob("crontab.onceki-*"))
        self.assertEqual(len(kept), 1, "eski kayıt saklanmalı")
        self.assertIn(b"benim-modelim", kept[0].read_bytes())
        self.assertEqual(kept[0].stat().st_mode & 0o077, 0, "yedeği yalnız sahibi okuyabilmeli")

    def test_kuru_kosu_zamanlayiciya_yazmaz(self):
        self.run_kur("--dry-run")
        self.assertEqual(self.scheduled(), b"")


class OrnekDosya(unittest.TestCase):
    def test_ornekteki_her_komut_bilinen_bir_hook(self):
        example = json.loads(kur.EXAMPLE.read_text(encoding="utf-8"))
        seen = set()
        for groups in example["hooks"].values():
            for g in groups:
                for h in g["hooks"]:
                    name = kur.hook_name(h["command"])
                    self.assertIsNotNone(name, f"kur.py bu komutu tanımıyor: {h['command']}")
                    seen.add(name)
        self.assertEqual(seen, set(kur.HOOKS), "HOOKS tablosu ile örnek dosya aynı hook'ları saymalı")

    def test_her_hookun_dosyasi_depoda(self):
        for name, (mark, fname, skill) in kur.HOOKS.items():
            self.assertTrue((REPO / mark).is_file(), mark)
            if fname:
                self.assertTrue((REPO / "hooks" / fname).is_file(), fname)
            if skill:
                self.assertTrue((REPO / "skills" / skill).is_dir(), skill)


class Zamanlama(unittest.TestCase):
    HOME = Path("/ev/kullanici")

    def test_cron_satiri_bir_kez_eklenir(self):
        line = kur.cron_line(self.HOME, 3, 0, "/a:/b")
        once, state = kur.crontab_with("0 1 * * * baska-is\n", line)
        self.assertEqual(state, "eklendi")
        self.assertIn("0 1 * * * baska-is\n", once)
        twice, state2 = kur.crontab_with(once, line)
        self.assertEqual(state2, "ayni")
        self.assertEqual(twice, once)

    def test_yorumdaki_eski_satir_sayilmaz(self):
        old = "# 0 3 * * * /ev/kullanici/.claude/skills/hafiza/hafiza.sh all\n"
        _, state = kur.crontab_with(old, kur.cron_line(self.HOME, 3, 0, "/a"))
        self.assertEqual(state, "eklendi")

    def test_farkli_cron_satiri_ancak_overwrite_ile_degisir(self):
        mine = "0 1 * * * baska-is\n15 4 * * * HAFIZA_TZ=UTC /ev/kullanici/.claude/skills/hafiza/hafiza.sh all\n"
        line = kur.cron_line(self.HOME, 3, 0, "/a")
        same, state = kur.crontab_with(mine, line)
        self.assertEqual((same, state), (mine, "farkli"))
        new, state = kur.crontab_with(mine, line, overwrite=True)
        self.assertEqual(state, "degisti")
        self.assertEqual(new, "0 1 * * * baska-is\n" + line + "\n", "öteki işler yerinde, satır bir tane")

    def test_sonu_satirsiz_crontab_bozulmaz(self):
        new, _ = kur.crontab_with("0 1 * * * baska-is", kur.cron_line(self.HOME, 3, 0, "/a"))
        self.assertTrue(new.startswith("0 1 * * * baska-is\n"))

    def test_cron_satiri_path_ve_gunluk_tasir(self):
        line = kur.cron_line(self.HOME, 4, 30, "/x/bin:/usr/bin")
        self.assertTrue(line.startswith("30 4 * * * PATH=/x/bin:/usr/bin "))
        self.assertIn("/ev/kullanici/.claude/hafiza/log/cron.log", line)

    def test_plist_gecerli_ve_saatli(self):
        d = plistlib.loads(kur.plist_bytes(self.HOME, 3, 15, "/x/bin:/usr/bin"))
        self.assertEqual(d["Label"], kur.LAUNCHD_LABEL)
        self.assertEqual(d["StartCalendarInterval"], {"Hour": 3, "Minute": 15})
        self.assertEqual(d["EnvironmentVariables"]["PATH"], "/x/bin:/usr/bin")
        self.assertIn("hafiza.sh\" all", d["ProgramArguments"][-1])

    def test_baska_adla_kurulu_launchd_isi_bulunur(self):
        tmp = Path(tempfile.mkdtemp(prefix="kur-test-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertIsNone(kur.other_launchd_job(tmp))
        (tmp / "com.baskasi.is.plist").write_text("<string>~/.claude/skills/hafiza/hafiza.sh all</string>")
        (tmp / (kur.LAUNCHD_LABEL + ".plist")).write_text("skills/hafiza/hafiza.sh")
        self.assertEqual(kur.other_launchd_job(tmp).name, "com.baskasi.is.plist")

    def test_path_tekrarsiz(self):
        parts = kur.job_path(self.HOME).split(":")
        self.assertEqual(len(parts), len(set(parts)))
        self.assertIn("/usr/bin", parts)


if __name__ == "__main__":
    unittest.main()
