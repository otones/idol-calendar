# -*- coding: utf-8 -*-
"""ievent.life（推活日记）抓取层。

站点是 Next.js App Router + Laravel API，数据都在 `/API/Event/searchV2`：

    GET /API/Event/searchV2?startDate=&endDate=&page=1&sort=desc&lang=zh-cn&areaCode=330100

几个实测结论（2026-11-25）：
- 地区筛选**只认 `areaCode`**。`cityCode` / `adminLevel1Code` / `city` 一律被忽略，会返回全国，
  所以必须用行政区划代码：杭州 = 330100。
- 每页固定 20 条，`page` 翻页，`data.total` 给总数。
- **列表接口已经带全** persons / props(timetable, officialSite, openTime, startTime, price)，
  不用再逐场抓详情页（详情页只是把同一份对象塞进 flight payload）。
- 登录 Cookie 对返回内容没有影响（实测 total 一致），只是降低风控概率。

时间表的 `sections` 形如：
    {"time_range": "14:30~14:50", "title": "蝴蝶空镜", "type": "person", "pid": 2071}
    {"time_range": "14:15", "title": "开场", "type": "text"}
    {"time_range": "17:00~17:25", "title": "洛洛生日SP", "type": "text"}
`type=person` 是团体环节（pid 可跨场复用），`type=text` 是开场/开演这类时间标记和特殊环节。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request

BASE = "https://ievent.life"
API = f"{BASE}/API/Event/searchV2"
HZ = "330100"                       # 杭州市辖区，唯一有效的地区筛选值
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
COOKIE_FILE = os.environ.get("IEVENT_COOKIE_FILE", "/app/data/ievent_cookie.txt")

# 这些标题是时间标记，不是参演环节
MARKERS = ("开场", "开演", "终演", "结束", "入场", "开催", "open", "start")
# 时间表里混着的流程项，既不是团体也不是 SP，直接丢掉。
# 后特 = 演出后的特典会；检票/检票入场/演出开始是现场流程，都别当参演者。
NOISE = ("换气", "休憩", "中场", "终特", "特典会", "特典", "合影", "抽选", "投票",
         "通贩", "物贩", "撤场", "清场", "准备",
         "后特", "检票", "演出开始", "开演前", "集合", "整列", "入场待")
# 特殊环节关键词
SP_HINT = ("生日", "生誕", "毕业", "卒業", "披露", "お披露目", "周年", "纪念", "纪念sp",
           "花然心动")
# 不是偶像、也不该进日历环节的条目。anikura = アニクラ（动漫歌派对），
# 是散场后的一段活动类型，不是参演者，用户明确不纳入。
NOT_IDOL = ("anikura", "アニクラ", "anikura party")
# 独立的 SP 标记：小赤&蛋蛋sp、某某 SP —— 前后不能粘着英文字母，免得吞掉 Spark 这类团名
SP_RE = re.compile(r"(?:^|[^a-z])sp(?:$|[^a-z])")

# 众包把标题写坏（只留 ???）的，用户核实后在这里改回真名。
# 放在代码里是为了幂等：下次重抓 ievent 又是 ???，不至于把改好的再改坏。
TITLE_FIX = {
    "???": "桃沢生日SP",      # 2026-07-05 桃味天际 minilive 15:10~16:00，用户 11-25 核实
}


class IeventError(RuntimeError):
    pass


def _cookie() -> str:
    """优先读环境变量，其次读设置里存的 cookie 文件；都没有就匿名（照样能用）。"""
    ck = (os.environ.get("IEVENT_COOKIE") or "").strip()
    if ck:
        return ck
    try:
        with open(COOKIE_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _get(url: str) -> str:
    headers = {"User-Agent": UA, "Accept": "application/json, text/plain, */*",
               "Referer": f"{BASE}/event/index", "Accept-Language": "zh-CN,zh;q=0.9"}
    ck = _cookie()
    if ck:
        headers["Cookie"] = ck
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        raise IeventError(f"{url} 抓取失败：{e}") from e


def search(start: str, end: str, page: int = 1, area_code: str = HZ) -> dict:
    q = urllib.parse.urlencode({
        "startDate": start, "endDate": end, "page": page,
        "sort": "desc", "lang": "zh-cn", "areaCode": area_code,
    })
    d = json.loads(_get(f"{API}?{q}"))
    if d.get("status") != "success":
        raise IeventError(f"接口返回异常：{str(d)[:200]}")
    return d["data"]


def events_between(start: str, end: str, area_code: str = HZ, pause: float = 0.6,
                   max_pages: int = 40) -> list[dict]:
    """抓一个日期区间的全部活动，自动翻页。"""
    first = search(start, end, 1, area_code)
    out = list(first.get("events") or [])
    total = int(first.get("total") or 0)
    page = 2
    while len(out) < total and page <= max_pages:
        time.sleep(pause)
        d = search(start, end, page, area_code)
        evs = d.get("events") or []
        if not evs:
            break
        out.extend(evs)
        page += 1
    return out


def crawl_year(year: int, area_code: str = HZ, pause: float = 0.6) -> list[dict]:
    """按自然月抓整年。分月是有意的：一次要整年会被 total 截断，分月还能看出哪个月漏了。"""
    import calendar
    out: list[dict] = []
    for m in range(1, 13):
        last = calendar.monthrange(year, m)[1]
        evs = events_between(f"{year}-{m:02d}-01", f"{year}-{m:02d}-{last:02d}",
                             area_code, pause)
        out.extend(evs)
        time.sleep(pause)
    # 同一条可能跨月重复（区间重叠），按 event_id 去重
    seen: set[int] = set()
    uniq: list[dict] = []
    for e in out:
        eid = e.get("event_id")
        if eid in seen:
            continue
        seen.add(eid)
        uniq.append(e)
    uniq.sort(key=lambda e: (e.get("date") or "", e.get("event_id") or 0))
    return uniq


# ---------- 字段提取 ----------

def prop(ev: dict, name: str):
    return ((ev.get("props") or {}).get(name) or [])


def prop_value(ev: dict, name: str, default=None):
    lst = prop(ev, name)
    if not lst:
        return default
    return (lst[0] or {}).get("value", default)


def sections(ev: dict) -> list[dict]:
    tt = prop(ev, "timetable")
    if not tt:
        return []
    return list(((tt[0] or {}).get("property_addition") or {}).get("sections") or [])


def persons(ev: dict) -> list[dict]:
    return [p for p in (ev.get("persons") or []) if not p.get("deleted_at")]


def venues(ev: dict) -> list[dict]:
    return [v for v in (ev.get("locations") or []) if not v.get("deleted_at")]


def official_url(ev: dict) -> str:
    return (prop_value(ev, "officialSite", "") or "").strip()


def open_time(ev: dict) -> str:
    return (prop_value(ev, "openTime", "") or "").strip()


def start_time(ev: dict) -> str:
    return (prop_value(ev, "startTime", "") or "").strip()


def price(ev: dict) -> str:
    v = prop_value(ev, "price", "")
    if isinstance(v, dict):
        v = v.get("value") or v.get("text") or ""
    return str(v or "").strip()


def price_items(ev: dict) -> list[dict]:
    """票价拆成 [{label, price}]。ievent 存的是 `{"ticket_name":"预售","price":"88"}`，
    正好对应本站 event_ticket 的 label / price 两列。"""
    out: list[dict] = []
    for p in prop(ev, "price"):
        pa = (p or {}).get("property_addition") or {}
        label = str(pa.get("ticket_name") or (p or {}).get("value") or "").strip()
        val = pa.get("price")
        if val is None:
            raw = str((p or {}).get("value") or "")
            label, _, val = raw.partition("|")
            label, val = label.strip(), val.strip()
        out.append({"label": label or "票价", "price": str(val if val is not None else "").strip()})
    return [x for x in out if x["price"]]


def venue_name(ev: dict) -> str:
    vs = venues(ev)
    return (vs[0].get("name") or "").strip() if vs else ""


def split_slot(rng: str) -> tuple[str, str]:
    """'14:30~14:50' → ('14:30', '14:50')；'14:15' → ('14:15', '')。"""
    parts = re.split(r"~|～|〜|-|—|至", rng or "")
    a = parts[0].strip() if parts else ""
    b = parts[1].strip() if len(parts) > 1 else ""
    return a, b


def is_marker(title: str) -> bool:
    t = (title or "").strip().lower()
    return any(t.startswith(m) for m in MARKERS)


def classify(ev: dict, resolve=None, resolve_person=None) -> list[dict]:
    """把时间表拆成统一结构，给落库用。

    `resolve(title)` 返回库里团体 id（没有就 None），用来纠正「type=text 但其实是团体」
    这种众包写法错误 —— ievent 上有人把 NEKORING、织织kaori 标成 text。
    `resolve_person(title)` 返回库里个人（member）id，用来把个人偶像从「待建团」里摘出去。

    返回每项：{kind, subject, pid, slot, start, end, order_no}
    - kind=appearance  团体环节
    - kind=solo        个人偶像环节（Gara / 织织kaori 这种，不是团）
    - kind=sp          特殊环节（生日/毕业/披露/周年/花然心动）
    - kind=open/start  开场、开演（不占顺序）
    """
    out: list[dict] = []
    order = 0
    for s in sections(ev):
        title = (s.get("title") or "").strip()
        title = TITLE_FIX.get(title, title)
        rng = (s.get("time_range") or "").strip()
        st, en = split_slot(rng)
        if not title:
            continue
        pid = s.get("pid") if s.get("type") == "person" else None
        low = title.lower()

        # 1 开场/开演：只当时间点，不占环节顺序
        if is_marker(title) and not pid:
            kind = "open" if ("开场" in title or "入场" in title or low.startswith("open")) else "start"
            out.append({"kind": kind, "subject": title, "pid": None,
                        "slot": rng, "start": st, "end": en, "order_no": None})
            continue

        # 2 流程项直接丢（后特/检票/演出开始这些）
        if not pid and any(k in low for k in NOISE):
            continue

        # 2.5 不是偶像的条目（anikura 这类活动形式）也不落事实
        if not pid and low.strip() in NOT_IDOL:
            continue

        # 3 明确的 SP 环节优先：「1UP-95生日sp」不该被认成团体 1UP 的环节。
        #    放在认团之前，是因为 SP 的名字里往往就带着团名。
        if any(k in low for k in SP_HINT) or SP_RE.search(low):
            order += 1
            out.append({"kind": "sp", "subject": title, "pid": pid,
                        "slot": rng, "start": st, "end": en, "order_no": order})
            continue

        # 4 先认团体（团名优先，避免个人名把同名团吃掉）
        gid = resolve(title) if resolve else None
        mid = None if gid else (resolve_person(title) if resolve_person else None)

        # 5 个人偶像：库里 member 有这个人，就不是待建团
        if mid:
            order += 1
            out.append({"kind": "solo", "subject": title, "pid": pid, "member_id": mid,
                        "slot": rng, "start": st, "end": en, "order_no": order})
            continue

        if pid or gid:
            order += 1
            out.append({"kind": "appearance", "subject": title, "pid": pid,
                        "slot": rng, "start": st, "end": en, "order_no": order})
            continue

        # 6 剩下的不认识：当团体处理（可能是没收录的团），置信度由调用方压低
        order += 1
        out.append({"kind": "appearance", "subject": title, "pid": pid,
                    "slot": rng, "start": st, "end": en, "order_no": order,
                    "unknown": True})
    return out


def summarize(ev: dict) -> dict:
    return {
        "event_id": ev.get("event_id"),
        "title": (ev.get("title") or "").strip(),
        "date": ev.get("date") or "",
        "venue": venue_name(ev),
        "open": open_time(ev),
        "start": start_time(ev),
        "price": price(ev),
        "official_url": official_url(ev),
        "n_person": len(persons(ev)),
        "n_section": len(sections(ev)),
        "persons": [p.get("name") for p in persons(ev)],
    }
