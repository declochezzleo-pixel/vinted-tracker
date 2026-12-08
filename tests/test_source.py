"""Hygiène du code : aucune séquence d'échappement invalide (dans une f-string HTML/JS, « \\. » devient « . »
en silence et casse une expression régulière JavaScript ; py_compile ne le signale pas)."""
import glob
import os
import unittest
import warnings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Source(unittest.TestCase):
    def test_no_syntax_warnings(self):
        files = glob.glob(os.path.join(ROOT, "*.py")) + glob.glob(os.path.join(ROOT, "tests", "*.py"))
        self.assertTrue(files)
        for path in files:
            with open(path, encoding="utf-8") as f:
                src = f.read()
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                try:
                    compile(src, path, "exec")
                except SyntaxError as e:          # SyntaxWarning transformé en erreur
                    self.fail(f"{os.path.basename(path)} : {e}")


if __name__ == "__main__":
    unittest.main()
