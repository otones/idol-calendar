"""用大模型把微博正文转成结构化数据。

导航博 / 活动博的写法各团差异很大（分段名单、表格、一行一个、emoji 混排），
正则只能覆盖见过的格式。这里把原文交给模型，拿回 JSON；失败就由调用方退回
parse.py 的确定性解析，保证不联网也能用。

配置沿用 vision.py 的（data/.vision.json / VISION_* 环境变量），同一个网关。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import urllib.error
import urllib.request

import vision

ALLOWED_STATUS = {"active", "trainee", "hiatus", "graduated"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

NAV_PROMPT = """你在把一条微博「团体导航博」转成 JSON。各团写法差别很大：
有的用【正式成员】【练习生】【暂休成员】【已毕业成员】分段，有的写「组合成员：名字 @账号」，
有的一行一个 @，有的用表格或 emoji 分列。按内容理解，不要套固定模板。

只输出 JSON，不要解释、不要 Markdown 代码块：
{
  "group_name": "团体名，没有就空",
  "intro": "一句话简介，没有就空",
  "members": [{"name": "人名", "weibo": "微博账号（不带@）", "status": "active|trainee|hiatus|graduated", "note": "括号里的补充"}],
  "schedule": [{"date": "YYYY-MM-DD", "city": "城市", "venue": "场地", "title": "演出名"}],
  "links": {"weibo": "", "bilibili": "", "douyin": "", "qq_group": ""}
}

硬性规则：
1. 只抄原文里真实存在的内容，一个字都不要编。看不清、没写的字段一律留空字符串。
2. name 取原文里的人名。账号形如 @CutieHoney-兜宝Doki 时，name 填「兜宝Doki」，weibo 填「CutieHoney-兜宝Doki」整串。
3. status 判断：正式成员=active；练习生/预备生/研修生=trainee；暂休/病休/留学/活动休止=hiatus；
   已毕业/毕业=graduated。原文没有分段时一律 active。
4. note 放原文括号里的补充，例如（留学）（病休）（支援结束）。
5. schedule 只输出**带明确年份**的场次（如 2026.11.07 或 2026-11-07）。只有「3.1 杭州」这种月日、
   或者这一段的标题是「历史行程」「往期行程」的，一律不要输出——宁可为空，也不要猜年份。
6. 找不到成员就返回空数组，不要用宣传文案充数。
"""

EVENT_PROMPT = """你在把一条微博「单场活动博」转成 JSON。各团/各主办写法差别很大。

只输出 JSON，不要解释、不要 Markdown 代码块：
{
  "date": "YYYY-MM-DD，没有就空",
  "title": "活动名原文",
  "open_time": "开场 HH:MM，没有就空",
  "start_time": "开演 HH:MM，没有就空",
  "venue_name": "场地名",
  "address": "地址",
  "city": "城市",
  "ticket": "票务原文，例如 预售99/现场115",
  "groups": ["参演团体名（去掉@）"]
}

硬性规则：
1. 只抄原文，不推测。缺的字段留空字符串。
2. 时间是 24 小时制 HH:MM；只写了「晚上7点」这类就换算成 19:00，写不清就留空。
3. groups 只放「参演/共演」名单里的团体，不要放主办方、票务号、粉丝群。
4. 原文没写年份时，date 留空，不要自己补。
"""


def available() -> bool:
    return vision.available()


def _text_model(conf: dict) -> str:
    return (os.environ.get("TEXT_MODEL") or conf.get("text_model")
            or os.environ.get("VISION_MODEL") or conf.get("model") or "deepseek-v4.1-flash")


def _chat(prompt: str, text: str, timeout: int = 150) -> str:
    conf = vision._conf()
    if not conf["api_key"]:
        raise vision.VisionError("没有配置模型密钥（VISION_API_KEY）")
    body = {
        "model": _text_model(conf),
        "messages": [{"role": "user", "content": prompt + "\n\n===== 微博原文 =====\n" + text}],
        "temperature": 0,
        "max_tokens": 2000,
    }
    req = urllib.request.Request(
        conf["base_url"] + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + conf["api_key"]},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise vision.VisionError(f"模型接口 {e.code}") from e
    except Exception as e:  # noqa: BLE001
        raise vision.VisionError(f"连不上模型接口：{e}") from e
    try:
        return d["choices"][0]["message"]["content"]
    except Exception as e:  # noqa: BLE001
        raise vision.VisionError("模型返回结构异常") from e


def _str(v) -> str:
    return v.strip() if isinstance(v, str) else ("" if v is None else str(v).strip())


def _hhmm(v) -> str:
    s = _str(v)
    m = re.search(r"(\d{1,2})\s*[:：]\s*(\d{2})", s)
    if not m:
        return ""
    h, mi = int(m.group(1)), int(m.group(2))
    return f"{h:02d}:{mi:02d}" if h <= 23 and mi <= 59 else ""


def _date(v) -> str:
    s = _str(v)
    m = re.search(r"(\d{4})\D{1,3}(\d{1,2})\D{1,3}(\d{1,2})", s)
    if not m:
        return ""
    y, mo, d = (int(x) for x in m.groups())
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return ""
    return f"{y:04d}-{mo:02d}-{d:02d}"


def parse_nav(text: str) -> dict:
    """返回 parsed 结构（和 parse.parse_nav 同形），engine 标为 llm。"""
    data = vision._extract_json(_chat(NAV_PROMPT, text))
    warnings: list[str] = []

    members, seen = [], set()
    for m in (data.get("members") or []):
        if not isinstance(m, dict):
            continue
        name = _str(m.get("name"))[:14]
        if not name or name in seen:
            continue
        seen.add(name)
        status = _str(m.get("status")).lower()
        members.append({
            "name": name,
            "weibo": _str(m.get("weibo")).lstrip("@"),
            "status": status if status in ALLOWED_STATUS else "active",
            "role": {"active": "正式成员", "trainee": "练习生",
                     "hiatus": "暂休", "graduated": "已毕业"}[status if status in ALLOWED_STATUS else "active"],
            "note": _str(m.get("note")) or None,
        })

    # 行程硬校验：年份必须在原文里出现过，否则视为模型自己补的
    years = set(re.findall(r"(20\d{2})", text))
    schedule = []
    dropped = 0
    for row in (data.get("schedule") or []):
        if not isinstance(row, dict):
            continue
        d = _date(row.get("date"))
        if not d or d[:4] not in years:
            dropped += 1
            continue
        city = _str(row.get("city"))
        venue = _str(row.get("venue"))
        schedule.append({
            "date": d, "city": city, "venue": venue,
            "title": _str(row.get("title")) or f"{city} {venue}".strip(),
        })
    if dropped:
        warnings.append(f"模型给出 {dropped} 条行程的年份在原文里找不到，已丢弃")

    links = data.get("links") or {}
    qq = _str(links.get("qq_group")) if isinstance(links, dict) else ""

    return {
        "kind": "nav",
        "engine": "llm",
        "group_name": _str(data.get("group_name")),
        "intro": _str(data.get("intro")),
        "members": members,
        "schedule": schedule,
        "qq": qq,
        "confidence": 0.9 if members else 0.3,
        "warnings": warnings,
    }


def parse_event(text: str) -> dict:
    data = vision._extract_json(_chat(EVENT_PROMPT, text))
    groups, seen = [], set()
    for g in (data.get("groups") or []):
        name = _str(g).lstrip("@").strip()
        if name and name not in seen:
            seen.add(name)
            groups.append(name)
    date = _date(data.get("date"))
    if date and date[:4] not in set(re.findall(r"(20\d{2})", text)):
        date = ""
    return {
        "kind": "event",
        "engine": "llm",
        "date": date,
        "title": _str(data.get("title")),
        "open_time": _hhmm(data.get("open_time")),
        "start_time": _hhmm(data.get("start_time")),
        "venue_name": _str(data.get("venue_name")),
        "address": _str(data.get("address")),
        "city": _str(data.get("city")),
        "ticket": _str(data.get("ticket")),
        "groups": groups,
        "confidence": 0.9 if (date and groups) else 0.6,
        "warnings": [],
    }


def classify(text: str) -> str:
    """判断一条微博是 nav（成员+行程）/ event（单场活动）/ other。"""
    prompt = ('判断这条微博属于哪一类，只回一个词：\n'
              'nav = 团体导航博（有成员名单，可能还有行程表）\n'
              'event = 单场活动的宣发（有时间/地点/参演团体）\n'
              'other = 其他\n'
              '只输出 nav / event / other，不要别的字。')
    try:
        out = _chat(prompt, text, timeout=60).strip().lower()
    except vision.VisionError:
        return ""
    for k in ("nav", "event", "other"):
        if k in out:
            return k
    return ""
