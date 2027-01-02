"""联合投稿全部作者（staff）抓取与导出测试。"""
import csv
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "web"))

from bilibili_tool import BilibiliVideoFetcher, ParsedItem, VideoInfo
from bilibili_tool.exporter import save_csv, save_json, save_txt, save_xlsx


def _resp(data):
    r = MagicMock()
    r.json.return_value = {"code": 0, "data": data}
    return r


class TestHydrateStaff(unittest.TestCase):
    def setUp(self):
        self.f = BilibiliVideoFetcher()
        self.item = ParsedItem(kind="bv", value="BV1aaaaaaaaa", raw="BV1aaaaaaaaa")

    def test_staff_becomes_all_authors(self):
        data = {
            "aid": 1, "bvid": "BV1aaaaaaaaa", "title": "联合投稿",
            "owner": {"mid": 927587, "name": "木鱼水心"},
            "staff": [
                {"mid": 927587, "name": "木鱼水心", "title": "UP主"},
                {"mid": 473837611, "name": "新华社", "title": "出品"},
                {"mid": 488055582, "name": "新华网", "title": "策划"},
            ],
        }
        with patch.object(self.f.sess, "get", return_value=_resp(data)):
            info = self.f.fetch(self.item)
        self.assertEqual(
            info.authors,
            [
                {"mid": 927587, "name": "木鱼水心", "role": "UP主"},
                {"mid": 473837611, "name": "新华社", "role": "出品"},
                {"mid": 488055582, "name": "新华网", "role": "策划"},
            ],
        )

    def test_no_staff_falls_back_to_owner(self):
        data = {
            "aid": 1, "bvid": "BV1aaaaaaaaa", "title": "单作者",
            "owner": {"mid": 1, "name": "蓝天上CC"},
        }
        with patch.object(self.f.sess, "get", return_value=_resp(data)):
            info = self.f.fetch(self.item)
        self.assertEqual(info.authors, [{"mid": 1, "name": "蓝天上CC", "role": "UP主"}])


class TestExportAuthors(unittest.TestCase):
    def _videos(self):
        joint = VideoInfo(
            bvid="BV1aaaaaaaaa", title="联合投稿", up_mid=927587, up_name="木鱼水心",
            status="ok",
            authors=[
                {"mid": 927587, "name": "木鱼水心", "role": "UP主"},
                {"mid": 473837611, "name": "新华社", "role": "出品"},
            ],
        )
        old = VideoInfo(bvid="BV1bbbbbbbbb", title="旧缓存", up_name="蓝天上CC", status="ok")
        return joint, old

    def test_csv_and_json(self):
        joint, old = self._videos()
        with tempfile.TemporaryDirectory() as d:
            with open(save_csv([joint, old], os.path.join(d, "t.csv")), encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            with open(save_json([joint, old], os.path.join(d, "t.json")), encoding="utf-8") as f:
                data = json.load(f)
        self.assertEqual(rows[0]["全部作者"], "木鱼水心(UP主); 新华社(出品)")
        self.assertEqual(rows[1]["全部作者"], "蓝天上CC")  # 旧记录（无 authors）退回主 UP
        self.assertEqual(data[0]["authors"][1], {"mid": 473837611, "name": "新华社", "role": "出品"})
        self.assertEqual(data[1]["authors"], [])

    def test_xlsx_and_txt(self):
        from openpyxl import load_workbook
        joint, old = self._videos()
        with tempfile.TemporaryDirectory() as d:
            wb = load_workbook(save_xlsx([joint, old], os.path.join(d, "t.xlsx")))
            ws = wb.active
            headers = [c.value for c in ws[1]]
            col = headers.index("全部作者") + 1
            self.assertEqual(ws.cell(row=2, column=col).value, "木鱼水心(UP主); 新华社(出品)")
            self.assertEqual(ws.cell(row=3, column=col).value, "蓝天上CC")
            with open(save_txt([joint, old], os.path.join(d, "t.txt")), encoding="utf-8") as f:
                txt = f.read()
        self.assertIn("全部作者: 木鱼水心(UP主); 新华社(出品)", txt)
        self.assertEqual(txt.count("全部作者"), 1)  # 单作者不重复列


class TestPublicVideoAuthors(unittest.TestCase):
    def test_public_video_includes_authors(self):
        import web.app as webapp
        v = VideoInfo(
            bvid="BV1aaaaaaaaa", up_name="木鱼水心",
            authors=[
                {"mid": 1, "name": "木鱼水心", "role": "UP主"},
                {"mid": 2, "name": "新华社", "role": "出品"},
            ],
        )
        self.assertEqual(webapp.Job._public_video(v)["authors"], v.authors)


if __name__ == "__main__":
    unittest.main()
