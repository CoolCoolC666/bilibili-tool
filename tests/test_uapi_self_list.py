"""v3.1.5+ self-list provider 测试（mock 网络，零真实请求）。"""
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from bilibili_tool.uapi import (
    AuthorArchiveChain,
    SelfListProvider,
    UapiError,
    UapiNotFoundError,
    UapiRateLimitError,
)
from bilibili_tool.uapi.uapis_cn import TZ_BJ


def _resp(json_data, status_code=200):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data
    r.text = str(json_data)
    return r


def _item(aid, pubtime, title=None, bvid=None, duration=120):
    return {
        "id": aid,
        "bv_id": bvid or f"BV1aid{aid}",
        "title": title or f"video {aid}",
        "pubtime": pubtime,
        "duration": duration,
        "tid": 21,
        "cover": "http://i0.hdslb.com/x.jpg",
        "cnt_info": {"play": 100 + aid},
    }


def _page(items, total=None, has_more=True):
    return {
        "code": 0,
        "data": {
            "media_list": items,
            "total_count": len(items) if total is None else total,
            "has_more": has_more,
            "next_start_key": "",
        },
    }


class TestSelfListProvider(unittest.TestCase):
    def setUp(self):
        self.p = SelfListProvider(interval_ms=0)

    def test_single_page_normalize_and_request_params(self):
        with patch.object(self.p.sess, "get", side_effect=[
            _resp(_page([_item(11, 1758000200, title="newer"), _item(10, 1758000100, title="older")])),
            _resp(_page([_item(10, 1758000100, title="older")], total=2)),  # 仅重复条目 → new_count=0 停
        ]) as m:
            res = self.p.fetch_author_archives(5271600)

        self.assertEqual(len(res), 2)
        first = res[0]
        self.assertEqual(first["aid"], 11)
        self.assertEqual(first["bvid"], "BV1aid11")
        self.assertEqual(first["title"], "newer")
        self.assertEqual(first["pubdate"], 1758000200)
        self.assertEqual(first["duration"], 120)
        self.assertEqual(first["tid"], 21)
        self.assertEqual(first["pic"], "http://i0.hdslb.com/x.jpg")
        self.assertEqual(first["play"], 111)
        self.assertEqual(first["_source"], "self-list")
        self.assertEqual(self.p.last_reported_total, 2)

        _, kwargs = m.call_args_list[0]
        self.assertEqual(m.call_args_list[1].kwargs["params"]["oid"], 10)
        q = kwargs["params"]
        self.assertEqual(q["type"], 1)
        self.assertEqual(q["biz_id"], 5271600)
        self.assertEqual(q["oid"], 0)
        self.assertEqual(q["ps"], 50)
        self.assertEqual(q["desc"], "true")
        self.assertEqual(q["direction"], "false")
        self.assertEqual(kwargs["timeout"], 15.0)

    def test_pagination_cursor_dedup_and_stop_on_repeat(self):
        pages = [
            _page([_item(3, 300), _item(2, 200)], total=3),
            # 下一页首条重复上一页最后一条 (aid=2)
            _page([_item(2, 200), _item(1, 100)], total=3),
            # 若还翻页：整页都是重复（且 has_more 仍为 True）→ 必须停
            _page([_item(1, 100)], total=3),
        ]
        with patch.object(self.p.sess, "get", side_effect=[_resp(x) for x in pages]) as m:
            res = self.p.fetch_author_archives(5271600)

        self.assertEqual([a["aid"] for a in res], [3, 2, 1])
        self.assertEqual(m.call_count, 3)
        oids = [c.kwargs["params"]["oid"] for c in m.call_args_list]
        self.assertEqual(oids, [0, 2, 1])

    def test_has_more_unreliable_stops_on_repeat_page(self):
        with patch.object(self.p.sess, "get", side_effect=[
            _resp(_page([_item(5, 500)], total=1, has_more=True)),
            _resp(_page([_item(5, 500)], total=1, has_more=True)),
        ]) as m:
            res = self.p.fetch_author_archives(5271600)
        self.assertEqual(len(res), 1)
        self.assertEqual(m.call_count, 2)

    def test_empty_page_is_soft_throttle_and_retried(self):
        """实测：B 站偶发 HTTP 200 / code=0 / media_list 为空（total_count 还在或为 0），
        退避后重试要能接着翻，不能当末尾停。"""
        pages = [
            _resp(_page([_item(5, 500), _item(4, 400)], total=3)),
            _resp({"code": 0, "data": {"has_more": True, "total_count": 3, "next_start_key": ""}}),  # 缺 media_list
            _resp(_page([], total=0, has_more=False)),  # 另一种形态：空列表 + total 0
            _resp(_page([_item(4, 400), _item(3, 300)], total=3)),
            _resp(_page([_item(3, 300)], total=3)),  # 仅重复 → 停
        ]
        with patch.object(self.p.sess, "get", side_effect=pages) as m, \
             patch("bilibili_tool.uapi.self_list.time.sleep") as mock_sleep:
            res = self.p.fetch_author_archives(5271600)
        self.assertEqual([a["aid"] for a in res], [5, 4, 3])
        self.assertEqual(m.call_count, 5)
        self.assertEqual([c.args[0] for c in mock_sleep.call_args_list], [1.0, 2.0])

    def test_gives_up_after_empty_retries(self):
        empty = _resp(_page([], total=0, has_more=False))
        with patch.object(self.p.sess, "get", side_effect=[
            _resp(_page([_item(5, 500)], total=1)), empty, empty, empty, empty, empty,
        ]) as m, patch("bilibili_tool.uapi.self_list.time.sleep") as mock_sleep:
            res = self.p.fetch_author_archives(5271600)
        self.assertEqual([a["aid"] for a in res], [5])
        self.assertEqual(m.call_count, 6)
        self.assertEqual([c.args[0] for c in mock_sleep.call_args_list], [1.0, 2.0, 4.0, 6.0])

    def test_days_filter(self):
        now = int(datetime.now(TZ_BJ).timestamp())
        with patch.object(self.p.sess, "get", return_value=_resp(_page([
            _item(2, now - 3600),            # 1 小时内
            _item(1, now - 30 * 86400),      # 30 天前 → 触发截断
        ], total=2))):
            res = self.p.fetch_author_archives(5271600, days=7)
        self.assertEqual([a["aid"] for a in res], [2])

    def test_since_until_filter(self):
        t0 = datetime(2026, 10, 1, tzinfo=TZ_BJ)
        ts = int(t0.timestamp())
        with patch.object(self.p.sess, "get", return_value=_resp(_page([
            _item(3, ts + 2 * 86400),  # >= until → 跳过
            _item(2, ts + 1),          # 区间内
            _item(1, ts - 1),          # < since → 触发截断
        ], total=3))):
            res = self.p.fetch_author_archives(
                5271600, since=t0, until=t0 + timedelta(days=2),
            )
        self.assertEqual([a["aid"] for a in res], [2])

    def test_max_count_stops_early(self):
        with patch.object(self.p.sess, "get", return_value=_resp(_page([
            _item(3, 300), _item(2, 200), _item(1, 100),
        ], total=3))) as m:
            res = self.p.fetch_author_archives(5271600, max_count=2)
        self.assertEqual([a["aid"] for a in res], [3, 2])
        self.assertEqual(m.call_count, 1)

    def test_keyword_filter_full_scan(self):
        pages = [
            _page([_item(3, 300, title="alpha"), _item(2, 200, title="beta")], total=3),
            _page([_item(2, 200, title="beta"), _item(1, 100, title="ALPHA two")], total=3),
            _page([_item(1, 100, title="ALPHA two")], total=3),
        ]
        with patch.object(self.p.sess, "get", side_effect=[_resp(x) for x in pages]):
            res = self.p.fetch_author_archives(5271600, keyword="alpha")
        self.assertEqual([a["aid"] for a in res], [3, 1])

    def test_error_799_and_412_are_rate_limit(self):
        with patch.object(self.p.sess, "get", return_value=_resp({"code": -799, "message": "too fast"})):
            with self.assertRaises(UapiRateLimitError):
                self.p.fetch_author_archives(5271600)
        with patch.object(self.p.sess, "get", return_value=_resp({}, status_code=412)):
            with self.assertRaises(UapiRateLimitError):
                self.p.fetch_author_archives(5271600)

    def test_error_codes_and_timeout(self):
        with patch.object(self.p.sess, "get", return_value=_resp({"code": -404, "message": "啥都木有"})):
            with self.assertRaises(UapiNotFoundError):
                self.p.fetch_author_archives(5271600)
        with patch.object(self.p.sess, "get", return_value=_resp({"code": -400, "message": "bad"})):
            with self.assertRaises(UapiError):
                self.p.fetch_author_archives(5271600)
        with patch.object(self.p.sess, "get", side_effect=requests.Timeout("t")):
            with self.assertRaises(UapiError):
                self.p.fetch_author_archives(5271600)
        with patch.object(self.p.sess, "get", return_value=_resp({}, status_code=500)):
            with self.assertRaises(UapiError):
                self.p.fetch_author_archives(5271600)

    def test_invalid_uid(self):
        with self.assertRaises(ValueError):
            self.p.fetch_author_archives(0)

    def test_chain_metadata_ok(self):
        chain = AuthorArchiveChain([self.p])
        with patch.object(self.p.sess, "get", return_value=_resp(_page([
            _item(2, 200), _item(1, 100),
        ], total=2))):
            res = chain.fetch_author_archives(5271600, unlimited=True)
        self.assertEqual(res[0]["_chain"], "self-list")
        self.assertEqual(res[0]["_completeness"], "ok")
        self.assertEqual(res[0]["_provider_total"], 2)
        self.assertEqual(res[0]["_actual_count"], 2)


class TestSelfListWebIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.join(ROOT, "web"))
        import web.app as webapp
        cls.webapp = webapp

    def test_provider_listed_and_buildable(self):
        ids = [p["id"] for p in self.webapp.AVAILABLE_PROVIDERS]
        self.assertIn("self-list", ids)
        p, err = self.webapp._build_provider("self-list")
        self.assertIsNone(err)
        self.assertEqual(p.name, "self-list")
        chain, err = self.webapp._build_chain("self-list")
        self.assertIsNone(err)
        self.assertEqual(chain.providers[0].name, "self-list")


if __name__ == "__main__":
    unittest.main()
