"""v3.1.3+ /list/<mid>/ 播单链接 → 按 UP 主抓取（Web 端）。

验证：
  1. _parse_uids_from_input 识别播单链接 → uid，不产生 bv/av 噪音项
  2. POST /api/author/list 用播单链接调用 chain（uid=5271600）
  3. 主页面 job（_run_job）只拿到播单链接时 → 明确提示去「按 UP 主抓取」页
"""
import os
import sys
import unittest
from unittest.mock import patch, MagicMock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "web"))

LIST_URL = (
    "https://www.bilibili.com/list/5271600/"
    "?spm_id_from=333.1387.0.0&sort_field=pubtime&tid=0"
    "&oid=117297972905824&bvid=BV1ZTeh6BEtN&desc=0"
)


class TestListUrlAsUp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import web.app as webapp
        cls.webapp = webapp
        cls.client = webapp.app.test_client()

    def test_parse_uids_from_list_url(self):
        self.assertEqual(self.webapp._parse_uids_from_input(LIST_URL), [5271600])
        # 同一段输入里再拼一个纯 UID 也能拿到
        self.assertEqual(
            self.webapp._parse_uids_from_input(LIST_URL + "\n53456"),
            [5271600, 53456],
        )

    def test_author_list_endpoint_reads_uid_from_list_url(self):
        with patch("web.app._build_chain") as mock_build, patch("web.app.AuthorListExporter") as MockExporter:
            mock_chain = MagicMock()
            mock_chain.fetch_author_archives.return_value = [
                {"aid": 1, "bvid": "BV1x", "title": "t", "pubdate": 1789825847,
                 "_source": "uapis.cn", "_completeness": "ok"}
            ]
            mock_build.return_value = (mock_chain, None)
            inst = MagicMock()
            inst.export.return_value = ("/tmp/x.csv", 1)
            MockExporter.return_value = inst
            r = self.client.post(
                "/api/author/list",
                json={"inputs": LIST_URL, "provider": "uapis.cn", "unlimited": True},
            )
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        data = r.get_json()
        self.assertEqual(data["uids"], [5271600])
        _, kwargs = mock_chain.fetch_author_archives.call_args
        self.assertEqual(kwargs.get("uid"), 5271600)
        self.assertTrue(kwargs.get("unlimited"))

    def test_main_job_expands_list_url_into_video_fetch(self):
        """v3.1.4/5+：主页面 /list/ 链接 → 官方播单接口展开成全部视频 → 走视频抓取规则。"""
        archives = [
            {"bvid": "BV1aaaaaaaaa", "aid": 1, "title": "a", "pubdate": 1, "_source": "self-list"},
            {"bvid": "BV1bbbbbbbbb", "aid": 2, "title": "b", "pubdate": 2, "_source": "self-list"},
        ]
        with patch("web.app.SelfListProvider") as mock_list, \
             patch("web.app._build_chain") as mock_build, \
             patch("web.app._do_fetch_pass") as mock_pass, \
             patch("web.app.export_all", return_value={"xlsx": "/tmp/x.xlsx"}):
            mock_list.return_value.fetch_author_archives.return_value = archives
            mock_build.return_value = (MagicMock(), None)
            mock_pass.return_value = []
            job = self.webapp.Job("t1", LIST_URL, {"allow_bare_numbers": False, "no_cache": True})
            self.webapp._run_job(job)
        self.assertEqual(job.status, "done")
        _, kwargs = mock_list.return_value.fetch_author_archives.call_args
        self.assertEqual(kwargs.get("uid"), 5271600)
        items = mock_pass.call_args[0][1]
        self.assertEqual([(p.kind, p.value) for p in items],
                         [("bv", "BV1aaaaaaaaa"), ("bv", "BV1bbbbbbbbb")])
        self.assertEqual(job.total, 2)

    def test_main_job_falls_back_to_chain_when_self_list_fails(self):
        """官方播单接口报错 → 回退降级链（unlimited=True）。"""
        archives = [
            {"bvid": "BV1ccccccccc", "aid": 3, "title": "c", "pubdate": 3, "_source": "uapis.cn"},
        ]
        with patch("web.app.SelfListProvider") as mock_list, \
             patch("web.app._build_chain") as mock_build, \
             patch("web.app._do_fetch_pass") as mock_pass, \
             patch("web.app.export_all", return_value={"xlsx": "/tmp/x.xlsx"}):
            mock_list.return_value.fetch_author_archives.side_effect = RuntimeError("boom")
            chain = MagicMock()
            chain.fetch_author_archives.return_value = archives
            mock_build.return_value = (chain, None)
            mock_pass.return_value = []
            job = self.webapp.Job("t2", LIST_URL, {"allow_bare_numbers": False, "no_cache": True})
            self.webapp._run_job(job)
        self.assertEqual(job.status, "done")
        _, kwargs = chain.fetch_author_archives.call_args
        self.assertEqual(kwargs.get("uid"), 5271600)
        self.assertTrue(kwargs.get("unlimited"))
        items = mock_pass.call_args[0][1]
        self.assertEqual([(p.kind, p.value) for p in items], [("bv", "BV1ccccccccc")])


if __name__ == "__main__":
    unittest.main()
