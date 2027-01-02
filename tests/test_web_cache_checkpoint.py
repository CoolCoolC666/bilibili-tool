"""长任务缓存增量落盘（断点续跑）测试。"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "web"))


class _FakeItem:
    def __init__(self, value):
        self.value = value


class _FakeInfo:
    is_ok = True
    title = "t"
    status = "ok"
    api_code = 0
    error = ""


class _Fetcher:
    def fetch_with_retry(self, p):
        return _FakeInfo()


class _Cache:
    def __init__(self, events, fail_first=False):
        self.events = events
        self.fail_first = fail_first

    def get_fresh(self, sk, max_age_seconds=0):
        return None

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

    def _run(self, n, cache):
        items = [_FakeItem(f"BV{i:010d}") for i in range(n)]
        job = self.webapp.Job("cp", "x", {})
        res = self.webapp._do_fetch_pass(
            job, items, _Fetcher(), cache, 3600, "video", lambda p: p, "视频", 0,
        )
        return job, res

    def test_saves_periodically_during_long_pass(self):
        events = []
        cache = _Cache(events)
        job, res = self._run(120, cache)
        self.assertEqual(len(res), 120)
        self.assertEqual(events.count("save"), 2)
        first_save = events.index("save")
        self.assertLess(first_save, len(events) - 1)
        self.assertEqual(job.processed, 120)

    def test_save_error_does_not_abort_pass(self):
        events = []
        cache = _Cache(events, fail_first=True)
        job, res = self._run(120, cache)
        self.assertEqual(len(res), 120)
        self.assertEqual(events.count("save"), 2)
        self.assertTrue(any("缓存保存失败" in line for line in job.log))


if __name__ == "__main__":
    unittest.main()
