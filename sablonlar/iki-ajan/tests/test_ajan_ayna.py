"""ajan-ayna testleri. Koşmak için: python3 -m unittest discover -s sablonlar/iki-ajan/tests"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BETIK = Path(__file__).resolve().parent.parent / "ajan-ayna.py"
AYAR = 'project_doc_fallback_filenames = ["CLAUDE.md"]\n'


class Ayna(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.kok = self.tmp / "proje"
        self.skill = self.kok / ".claude" / "skills" / "teslim"
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text("---\nname: teslim\n---\nadımlar\n")
        (self.kok / ".codex").mkdir()
        (self.kok / ".codex" / "config.toml").write_text(AYAR)
        (self.kok / "CLAUDE.md").write_text("# kurallar\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, True)

    def kos(self, *args):
        p = subprocess.run([sys.executable, "-I", str(BETIK), "--kok", str(self.kok), *args],
                           capture_output=True, text=True, timeout=30)
        return p.returncode, p.stderr

    def ayna(self):
        return self.kok / ".agents" / "skills"

    def test_uretim_sonra_denetim_temiz(self):
        self.assertEqual(self.kos("--check")[0], 1)
        self.assertEqual(self.kos()[0], 0)
        self.assertEqual(self.kos("--check"), (0, ""))
        self.assertEqual(sorted(p.name for p in (self.kok / ".agents").iterdir()), ["skills"])  # geçici dizin kalmaz

    def test_elle_degisen_kopya_sapma_sayilir(self):
        self.kos()
        (self.ayna() / "teslim" / "SKILL.md").write_text("elle düzeltildi\n")
        (self.ayna() / "eski").mkdir()
        (self.ayna() / "eski" / "SKILL.md").write_text("x\n")
        rc, err = self.kos("--check")
        self.assertEqual(rc, 1)
        self.assertIn("farklı: skills/teslim/SKILL.md", err)
        self.assertIn("fazla: skills/eski/SKILL.md", err)

    def test_calistirma_izni_sapma_sayilir(self):
        betik = self.skill / "calistir.sh"
        betik.write_text("#!/bin/sh\necho x\n")
        betik.chmod(0o755)
        self.kos()
        (self.ayna() / "teslim" / "calistir.sh").chmod(0o644)
        rc, err = self.kos("--check")
        self.assertEqual(rc, 1)
        self.assertIn("izin: skills/teslim/calistir.sh", err)

    def test_kok_ve_ic_dizin_agents_md(self):
        self.kos()
        (self.kok / "AGENTS.md").write_text("eski kopya\n")
        rc, err = self.kos("--check")
        self.assertEqual(rc, 1)
        self.assertIn("AGENTS.md var", err)
        (self.kok / "AGENTS.md").unlink()
        (self.kok / "alt").mkdir()
        (self.kok / "alt" / "AGENTS.override.md").write_text("x\n")
        rc, err = self.kos("--check")
        self.assertEqual(rc, 1)
        self.assertIn("alt/AGENTS.override.md var", err)

    def test_ayar_etkin_olmali(self):
        self.kos()
        for metin in ("", "# " + AYAR, AYAR + 'project_doc_fallback_filenames = []\n',
                      '[profil]\n' + AYAR, 'project_doc_fallback_filenames = ["X.md"]\n'):
            (self.kok / ".codex" / "config.toml").write_text(metin)
            rc, err = self.kos("--check")
            self.assertEqual(rc, 1, metin)
            self.assertIn("config.toml", err, metin)

    def test_butce_ayardan_ve_secenekten(self):
        self.kos()
        (self.kok / "CLAUDE.md").write_text("x" * 100)
        rc, err = self.kos("--check", "--butce", "50")
        self.assertEqual(rc, 1)
        self.assertIn("100 bayt > 50", err)
        (self.kok / ".codex" / "config.toml").write_text(AYAR + "project_doc_max_bytes = 60\n")
        rc, err = self.kos("--check")
        self.assertEqual(rc, 1)
        self.assertIn("100 bayt > 60", err)

    def test_kaynak_yoksa_ayna_silinmez(self):
        self.kos()
        shutil.rmtree(self.kok / ".claude")
        rc, err = self.kos()
        self.assertEqual(rc, 1)
        self.assertIn(".claude/skills yok", err)
        self.assertTrue((self.ayna() / "teslim" / "SKILL.md").is_file())

    def test_baglantilar_reddedilir(self):
        disari = self.tmp / "disari"
        (disari / "skills" / "baska").mkdir(parents=True)
        (disari / "skills" / "baska" / "SKILL.md").write_text("dışarıdaki\n")
        (disari / "sir.txt").write_text("gizli\n")
        # ayna dizininin üstü dışarıya bağ: silinmez, yazılmaz
        (self.kok / ".agents").symlink_to(disari, target_is_directory=True)
        rc, err = self.kos()
        self.assertEqual(rc, 1)
        self.assertIn("bağ", err)
        self.assertTrue((disari / "skills" / "baska" / "SKILL.md").is_file())
        (self.kok / ".agents").unlink()
        # kaynakta dosya ya da dizin bağı: kopyalanmaz, sessiz de geçilmez
        os.symlink(disari / "sir.txt", self.skill / "sir.txt")
        rc, err = self.kos()
        self.assertEqual(rc, 1)
        self.assertIn("teslim/sir.txt", err)
        self.assertFalse((self.ayna() / "teslim" / "sir.txt").exists())
        (self.skill / "sir.txt").unlink()
        os.symlink(disari / "skills" / "baska", self.kok / ".claude" / "skills" / "baska")
        rc, err = self.kos("--check")
        self.assertEqual(rc, 1)
        self.assertIn("skills/baska", err)


if __name__ == "__main__":
    unittest.main()
