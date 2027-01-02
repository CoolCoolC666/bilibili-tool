"""长任务缓存增量落盘 + 批次 CSV 文件测试。"""
import csv
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "web"))

from bilibili_tool.models import VideoInfo


class _FakeItem:
    def __init__(self, value):
        self.value = value


class _Fetcher:
    def fetch_with_retry(self, p):
        return VideoInfo(input_kind="bv", bvid=p.value, status="ok", title="t-" + p.value)


class _Cache:
    def __init__(self, events, fail_first=False, hit=None):
        self.events = events
        self.fail_first = fail_first
        self.hit = hit

    def get_fresh(self, sk, max_age_seconds=0):
        return self.hit(sk) if self.hit else None

    def put(self, info):
        self.events.append("put")

    def save(self):
        self.events.append("save")
        if self.fail_first:
            self.fail_first = False
            raise OSError("locked")


class TestFetchPassCacheCheckpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import web.app as webapp
        cls.webapp = webapp
        cls.client = webapp.app.test_client()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.out = os.path.join(self._tmp.name, "output")
        self.batch_dir = os.path.join(self.out, "batches")
        self.p1 = patch.object(self.webapp, "BATCH_DIR", self.batch_dir)
        self.p2 = patch.object(self.webapp, "DEFAULT_OUT", self.out)
        self.p1.start()
        self.p2.start()

    def tearDown(self):
        self.p2.stop()
        self.p1.stop()
        self._tmp.cleanup()

    def _run(self, n, cache):
        items = [_FakeItem(f"BV{i:010d}") for i in range(n)]
        job = self.webapp.Job("cp", "x", {})
        res = self.webapp._do_fetch_pass(
            job, items, _Fetcher(), cache, 3600, "video", lambda p: p, "视频", 0,
        )
        return job, res

    def _batch_rows(self):
        if not os.path.isdir(self.batch_dir):
            return []
        rows = []
        for name in sorted(os.listdir(self.batch_dir)):
            with open(os.path.join(self.batch_dir, name), encoding="utf-8-sig", newline="") as f:
                rows.append((name, list(csv.reader(f))[1:]))
        return rows

    def test_saves_periodically_and_writes_batch_csv_files(self):
        events = []
        cache = _Cache(events)
        job, res = self._run(120, cache)
        self.assertEqual(len(res), 120)
        self.assertEqual(events.count("save"), 2)
        files = self._batch_rows()
        self.assertEqual(len(files), 3)
        self.assertEqual([len(r) for _, r in files], [50, 50, 20])
        self.assertTrue(all(name.endswith(".csv") for name, _ in files))
        self.assertIn("_video_0001.csv", files[0][0])
        self.assertEqual(sum(len(r) for _, r in files), 120)
        self.assertIn("BV0000000000", files[0][1][0])

    def test_cache_save_error_does_not_abort_pass(self):
        events = []
        cache = _Cache(events, fail_first=True)
        job, res = self._run(120, cache)
        self.assertEqual(len(res), 120)
        self.assertEqual(events.count("save"), 2)
        self.assertTrue(any("缓存保存失败" in line for line in job.log))
        self.assertEqual(len(self._batch_rows()), 3)

    def test_batch_save_error_does_not_abort_pass(self):
        events = []
        cache = _Cache(events)
        with patch.object(self.webapp, "save_csv", side_effect=OSError("disk full")):
            job, res = self._run(120, cache)
        self.assertEqual(len(res), 120)
        self.assertTrue(any("批次保存失败" in line for line in job.log))
        self.assertEqual(self._batch_rows(), [])

    def test_cached_items_not_written_to_batches(self):
        events = []
        calls = {"n": 0}

        def hit(sk):
            calls["n"] += 1
            if calls["n"] <= 60:
                return VideoInfo(input_kind="bv", bvid=sk.value, status="ok", title="cached")
            return None

        cache = _Cache(events, hit=hit)
        job, res = self._run(120, cache)
        self.assertEqual(len(res), 120)
        self.assertEqual(job.from_cache, 60)
        files = self._batch_rows()
        self.assertEqual([len(r) for _, r in files], [50, 10])

    def test_delete_batch_endpoint_removes_batch_files(self):
        os.makedirs(self.batch_dir, exist_ok=True)
        for name in ("a_video_0001.csv", "b_video_0001.csv"):
            with open(os.path.join(self.batch_dir, name), "w", encoding="utf-8-sig") as f:
                f.write("x\n")
        r = self.client.post("/api/author/files/delete-batch", json={"paths": ["batches/*.csv"]})
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertEqual(len(d["deleted"]), 2)
        self.assertEqual(os.listdir(self.batch_dir), [])

    def test_open_batches_folder_endpoint(self):
        with patch.object(self.webapp.os, "startfile", create=True) as m:
            r = self.client.post("/api/open-output-folder", json={"select": "batches"})
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertTrue(d.get("ok"))
        self.assertEqual(d.get("opened"), self.batch_dir)
        self.assertTrue(os.path.isdir(self.batch_dir))


if __name__ == "__main__":
    unittest.main()
