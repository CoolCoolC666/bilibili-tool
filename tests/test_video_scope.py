"""v3.1.7+ 视频链接抓取范围（单视频 / 整个合集）测试。"""
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "web"))

from bilibili_tool import BilibiliVideoFetcher, ParsedItem

BV1 = "BV1aaaaaaaaa"
BV2 = "BV1bbbbbbbbb"
BV3 = "BV1ccccccccc"


def _view_resp(data):
    r = MagicMock()
    r.json.return_value = {"code": 0, "data": data}
    return r


class TestFetchSeasonEpisodes(unittest.TestCase):
    def setUp(self):
        self.f = BilibiliVideoFetcher()
        self.item = ParsedItem(kind="bv", value=BV1, raw=BV1)

    def test_season_episodes_flattened_and_deduped(self):
        data = {
            "ugc_season": {
                "title": "测试合集",
                "sections": [
                    {"episodes": [{"bvid": BV1}, {"bvid": BV2}]},
                    {"episodes": [{"bvid": BV2}, {"bvid": BV3}]},
                ],
            }
        }
        with patch.object(self.f.sess, "get", return_value=_view_resp(data)) as m:
            title, bvids = self.f.fetch_season_episodes(self.item)
        self.assertEqual(title, "测试合集")
        self.assertEqual(bvids, [BV1, BV2, BV3])
        self.assertEqual(m.call_args.kwargs["params"], {"bvid": BV1})

    def test_no_season_returns_empty(self):
        with patch.object(self.f.sess, "get", return_value=_view_resp({"title": "x"})):
            self.assertEqual(self.f.fetch_season_episodes(self.item), ("", []))

    def test_request_error_returns_empty(self):
        with patch.object(self.f.sess, "get", side_effect=requests.Timeout("t")):
            self.assertEqual(self.f.fetch_season_episodes(self.item), ("", []))


class TestRunJobVideoScope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import web.app as webapp
        cls.webapp = webapp
        cls.client = webapp.app.test_client()

    def test_season_scope_expands_collection(self):
        with patch("web.app.BilibiliVideoFetcher") as MockFetcher, \
             patch("web.app._do_fetch_pass") as mock_pass, \
             patch("web.app.export_all", return_value={"xlsx": "/tmp/x.xlsx"}):
            MockFetcher.return_value.fetch_season_episodes.return_value = (
                "测试合集", [BV1, BV2, BV3],
            )
            mock_pass.return_value = []
            job = self.webapp.Job("ts1", BV1, {"video_scope": "season", "no_cache": True})
            self.webapp._run_job(job)
        self.assertEqual(job.status, "done")
        items = mock_pass.call_args_list[0][0][1]
        self.assertEqual([p.value for p in items], [BV1, BV2, BV3])
        self.assertEqual(job.total, 3)
        self.assertTrue(any("合集《测试合集》" in line and "新增 2" in line for line in job.log))

    def test_default_scope_single_does_not_expand(self):
        with patch("web.app.BilibiliVideoFetcher") as MockFetcher, \
             patch("web.app._do_fetch_pass") as mock_pass, \
             patch("web.app.export_all", return_value={"xlsx": "/tmp/x.xlsx"}):
            mock_pass.return_value = []
            job = self.webapp.Job("ts2", BV1, {"no_cache": True})
            self.webapp._run_job(job)
        self.assertEqual(job.status, "done")
        MockFetcher.return_value.fetch_season_episodes.assert_not_called()
        items = mock_pass.call_args_list[0][0][1]
        self.assertEqual([p.value for p in items], [BV1])

    def test_api_jobs_passes_video_scope(self):
        with patch("web.app._run_job"):
            r = self.client.post("/api/jobs", json={"targets": BV1, "video_scope": "season"})
            self.assertEqual(r.status_code, 200)
            jid = r.get_json()["id"]
            try:
                self.assertEqual(self.webapp._JOBS[jid].options["video_scope"], "season")
            finally:
                self.webapp._JOBS.pop(jid, None)
            r2 = self.client.post("/api/jobs", json={"targets": BV1, "video_scope": "bogus"})
            jid2 = r2.get_json()["id"]
            try:
                self.assertEqual(self.webapp._JOBS[jid2].options["video_scope"], "single")
            finally:
                self.webapp._JOBS.pop(jid2, None)


if __name__ == "__main__":
    unittest.main()
