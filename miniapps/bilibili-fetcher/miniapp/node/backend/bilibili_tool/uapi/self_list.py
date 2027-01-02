"""v3.1.5+ self-list provider: B 站官方播单列表接口（/x/v2/medialist/resource/list）。

对应网页 /list/<mid>/（"UP主的全部视频"）。免 cookie 可用（2026-10 实测）。

接口要点（实测）：
  - 参数: type=1&biz_id=<mid>&oid=<游标>&otype=2&mobi_app=web&ps=50
          &direction=false&desc=true&sort_field=1&tid=0&with_current=true
  - desc=true 按 pubtime 降序（最新在前，页内与跨页单调）
  - 翻页游标 oid = 上一页最后一条的 id(aid)；该条会在下一页首条重复出现 → 按 aid 去重
  - has_more 不可靠（total=30 时仍返回 True），next_start_key 恒为 '' → 不拿来判终页
  - item 字段: id(=aid) / bv_id(=bvid) / title / pubtime / duration(秒,int) / tid / cover
    / cnt_info.play；没有 bvid / play 这两个名字
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import List, Optional

import requests

from .base import (
    ArchiveProvider,
    UapiError,
    UapiNotFoundError,
    UapiRateLimitError,
)
from .uapis_cn import TZ_BJ


class SelfListProvider(ArchiveProvider):
    """B 站官方播单列表接口直连（免 key / 免 cookie / 免费）。

    缺点：
      - 官方无契约接口，可能变动
      - 只含播单内条目（隐藏 / 受限视频不在列表里）
      - 受 B 站风控（HTTP 412 / -799）影响
    """

    name = "self-list"
    description = (
        "B 站官方播单列表接口 /x/v2/medialist/resource/list"
        "（对应 /list/<mid>/，免 cookie，免费）"
    )
    requires_key = False
    key_hint = ""
    key_prefix = ""

    LIST_URL = "https://api.bilibili.com/x/v2/medialist/resource/list"
    PAGE_SIZE = 50
    # shortcut: 300 页 ≈ 15000 条上限（新华社约 9139 条），超过时截断
    MAX_PAGES = 300
    # B 站偶发软限流：HTTP 200 / code=0 但 media_list 为空（有时 total_count=0），并非真正到末尾。
    # 实测 9000+ 条的大 UP 连续翻页约 50~70 次就会遇到；退避后重试即可继续。
    EMPTY_RETRY_DELAYS = (1.0, 2.0, 4.0, 6.0)

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        sess: Optional[requests.Session] = None,
        timeout: float = 15.0,
        interval_ms: int = 250,
        **kwargs,
    ):
        super().__init__(api_key=None, interval_ms=interval_ms)
        self.sess = sess or requests.Session()
        # 注意：必须直接覆盖，requests 默认带 User-Agent: python-requests/x，setdefault 不生效（实测会 412）
        self.sess.headers["User-Agent"] = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        self.timeout = timeout
        self.last_reported_total = 0

    def fetch_author_archives(
        self,
        uid: int,
        *,
        days: Optional[int] = None,
        max_count: Optional[int] = None,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
        keyword: Optional[str] = None,
    ) -> List[dict]:
        """按 UP 主 UID 拉播单列表（倒序），客户端做时间 / 关键词 / 条数过滤。"""
        if not isinstance(uid, int) or uid <= 0:
            raise ValueError(f"uid 必须是正整数，got: {uid!r}")

        start_ts: Optional[int] = None
        end_ts: Optional[int] = None
        if since is not None or until is not None:
            start_ts = self._to_ts(since) if since is not None else None
            end_ts = self._to_ts(until) if until is not None else None
        elif days is not None and days > 0:
            since_dt = datetime.now(TZ_BJ) - timedelta(days=days)
            since_dt = since_dt.replace(hour=0, minute=0, second=0, microsecond=0)
            start_ts = int(since_dt.timestamp())
        keyword_lower = keyword.lower() if keyword else None

        collected: List[dict] = []
        seen = set()
        oid = 0
        last_reported_total = 0
        for _ in range(self.MAX_PAGES):
            data = self._request_until_items(uid, oid)
            items = data.get("media_list") or []
            total = data.get("total_count") or 0
            if total:
                last_reported_total = total
            if not items:
                break

            new_count = 0
            reached_end = False
            for it in items:
                aid = it.get("id")
                bvid = it.get("bv_id") or ""
                if not aid or not bvid or aid in seen:
                    continue
                seen.add(aid)
                new_count += 1
                ts = it.get("pubtime") or 0
                if start_ts is not None and ts < start_ts:
                    # 倒序排列：一旦早于 start_ts 就到末尾了
                    reached_end = True
                    break
                if end_ts is not None and ts >= end_ts:
                    continue
                if keyword_lower and keyword_lower not in (it.get("title") or "").lower():
                    continue
                collected.append(self._normalize(it))
                if max_count and len(collected) >= max_count:
                    self.last_reported_total = last_reported_total
                    return collected

            if reached_end or new_count == 0:
                break
            cursor = items[-1].get("id") or 0
            if not cursor or cursor == oid:
                break
            oid = cursor
            self._sleep_interval()

        self.last_reported_total = last_reported_total
        return collected

    # ---- 内部 ----

    def _request_until_items(self, uid: int, oid: int) -> dict:
        """拿一页；空 media_list 视为软限流退避重试（首请求 oid=0 的空结果直接返回）。

        实测软限流响应有两种：data 缺 media_list 键（total_count 仍在），
        或 media_list=[] 且 total_count=0 / has_more=False —— 与「真到末尾」不同，
        真到末尾会返回重复条目页（new_count=0 在调用方判停）。
        """
        data: dict = {}
        for attempt in range(len(self.EMPTY_RETRY_DELAYS) + 1):
            data = self._request(uid, oid)
            if data.get("media_list") or oid == 0:
                return data
            if attempt < len(self.EMPTY_RETRY_DELAYS):
                time.sleep(self.EMPTY_RETRY_DELAYS[attempt])
        return data

    def _request(self, uid: int, oid: int) -> dict:
        params = {
            "type": 1,
            "biz_id": uid,
            "oid": oid,
            "otype": 2,
            "mobi_app": "web",
            "ps": self.PAGE_SIZE,
            "direction": "false",
            "desc": "true",
            "sort_field": 1,
            "tid": 0,
            "with_current": "true",
        }
        try:
            r = self.sess.get(self.LIST_URL, params=params, timeout=self.timeout)
        except requests.Timeout as e:
            raise UapiError(f"self-list 超时：{e}") from e
        except requests.RequestException as e:
            raise UapiError(f"self-list 网络错误：{e}") from e

        if r.status_code == 412:
            raise UapiRateLimitError("B 站 HTTP 412 风控（self-list）", status_code=412)
        if r.status_code != 200:
            raise UapiError(f"self-list HTTP {r.status_code}", status_code=r.status_code)
        try:
            data = r.json()
        except ValueError as e:
            raise UapiError(
                f"self-list 响应非 JSON（HTTP {r.status_code}）：{r.text[:200]}",
                status_code=r.status_code,
            ) from e

        code = data.get("code")
        if code == -799:
            raise UapiRateLimitError("B 站 -799 请求过于频繁（self-list）", code=str(code))
        if code == -404:
            raise UapiNotFoundError(f"UID {uid} 不存在或没有播单（self-list）", code=str(code))
        if code != 0:
            raise UapiError(
                f"B 站 self-list 返回 code={code}: {data.get('message')}",
                code=str(code),
            )
        return data.get("data") or {}

    @staticmethod
    def _normalize(it: dict) -> dict:
        cnt = it.get("cnt_info")
        return {
            "aid": it.get("id"),
            "bvid": it.get("bv_id"),
            "title": it.get("title"),
            "pic": it.get("cover"),
            "duration": it.get("duration"),
            "pubdate": it.get("pubtime"),
            "tid": it.get("tid"),
            "play": cnt.get("play") if isinstance(cnt, dict) else None,
            "state": None,
            "is_ugc_pay": None,
            "is_interactive": None,
            "_source": "self-list",
        }

    @staticmethod
    def _to_ts(dt: datetime) -> int:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ_BJ)
        return int(dt.timestamp())
