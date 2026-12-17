"""ajan-ayna testleri. Koşmak için: python3 -m unittest discover -s sablonlar/iki-ajan/tests"""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BETIK = Path(__file__).resolve().parent.parent / "ajan-ayna.py"


class Ayna(unittest.TestCase):
    def setUp(self):
        self.kok = Path(tempfile.mkdtemp())
        (self.kok / ".claude" / "skills" / "teslim").mkdir(parents=True)
        (self.kok / ".claude" / "skills" / "teslim" / "SKILL.md").write_text("---\nname: teslim\n---\nadımlar\n")
        (self.kok / ".codex").mkdir()
        (self.kok / ".codex" / "config.toml").write_text('project_doc_fallback_filenames = ["CLAUDE.md"]\n')
        (self.kok / "CLAUDE.md").write_text("# kurallar\n")

    def tearDown(self):
        shutil.rmtree(self.kok, True)

    def kos(self, *args):
        p = subprocess.run([sys.executable, "-I", str(BETIK), "--kok", str(self.kok), *args],
                           capture_output=True, text=True, timeout=30)
        return p.returncode, p.stderr

    def test_uretim_sonra_denetim_temiz(self):
        self.assertEqual(self.kos("--check")[0], 1)
        self.assertEqual(self.kos()[0], 0)
        self.assertEqual(self.kos("--check"), (0, ""))

    def test_elle_degisen_kopya_sapma_sayilir(self):
        self.kos()
        (self.kok / ".agents" / "skills" / "teslim" / "SKILL.md").write_text("elle düzeltildi\n")
        (self.kok / ".agents" / "skills" / "eski").mkdir()
        (self.kok / ".agents" / "skills" / "eski" / "SKILL.md").write_text("x\n")
        rc, err = self.kos("--check")
        self.assertEqual(rc, 1)
        self.assertIn("farklı: skills/teslim/SKILL.md", err)
        self.assertIn("fazla: skills/eski/SKILL.md", err)

    def test_agents_md_ve_ayar_ve_butce(self):
        self.kos()
        (self.kok / "AGENTS.md").write_text("eski kopya\n")
        self.assertIn("AGENTS.md var", self.kos("--check")[1])
        (self.kok / "AGENTS.md").unlink()
        (self.kok / ".codex" / "config.toml").write_text("")
        self.assertIn("config.toml", self.kos("--check")[1])
        (self.kok / ".codex" / "config.toml").write_text('project_doc_fallback_filenames = ["CLAUDE.md"]\n')
        (self.kok / "CLAUDE.md").write_text("x" * 100)
        rc, err = self.kos("--check", "--butce", "50")
        self.assertEqual(rc, 1)
        self.assertIn("100 bayt > 50", err)


if __name__ == "__main__":
    unittest.main()
