"""BILIBILI_DATA_DIR 覆盖数据/导出根目录的测试。"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

_PROBE = (
    "import sys; sys.path.insert(0, %r); import web.app as w; "
    "print(w.DEFAULT_CACHE); print(w.DEFAULT_OUT); print(w.DEFAULT_XLSX); print(w.BATCH_DIR)"
) % ROOT


class TestDataDirEnv(unittest.TestCase):
    def test_env_overrides_paths(self):
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, BILIBILI_DATA_DIR=d, PYTHONIOENCODING="utf-8")
            r = subprocess.run([sys.executable, "-c", _PROBE], capture_output=True, text=True, env=env, cwd=ROOT)
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = r.stdout.strip().splitlines()
            self.assertEqual(lines[0], os.path.join(d, "data", "cache.json"))
            self.assertEqual(lines[1], os.path.join(d, "output"))
            self.assertEqual(lines[2], os.path.join(d, "output", "xlsx"))
            self.assertEqual(lines[3], os.path.join(d, "output", "batches"))

    def test_default_is_project_root(self):
        env = {k: v for k, v in os.environ.items() if k != "BILIBILI_DATA_DIR"}
        env["PYTHONIOENCODING"] = "utf-8"
        r = subprocess.run([sys.executable, "-c", _PROBE], capture_output=True, text=True, env=env, cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip().splitlines()[1], os.path.join(ROOT, "output"))


if __name__ == "__main__":
    unittest.main()
