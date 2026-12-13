# -*- coding: utf-8 -*-
"""探测 ievent.life 对我们 2026 年 49 场空壳的覆盖率。

它按日期区间列出全站活动（服务端渲染），每场详情页有：开场/开演、票价、
时间表（团体 + 时段）、出场名单。如果覆盖够，阶段 B 就不必微博 + 识图了。
"""
import calendar
import difflib
import re
import sqlite3
import sys
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
LINK = re.compile(r'<a class="[^"]*__link" href="/event/(\d+)">([^<]+)</a>')


def get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-CN"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode("utf-8", "replace")


def norm(s: str) -> str:
    s = re.sub(r"[\s　]+", "", s or "")
    return re.sub(r"[「」『』【】\[\]（）()◆☆♡!！~～·,，、|｜:：]+", "", s).lower()


def vol(title: str) -> str:
    m = re.search(r"(?i)vol\.?\s*(\d+(?:\.\d+)?)", title or "")
    return m.group(1) if m else ""


conn = sqlite3.connect("/app/data/idol.db")
conn.row_factory = sqlite3.Row
mine = [dict(r) for r in conn.execute("""
    SELECT e.id, e.date, e.title FROM event e
    WHERE e.date BETWEEN '2026-01-01' AND '2026-12-31'
      AND (SELECT COUNT(*) FROM appearance a WHERE a.event_id = e.id) = 0
    ORDER BY e.date""")]
print(f"库里无环节的 2026 场次：{len(mine)} 场\n")

site: list[dict] = []
for m in range(1, 13):
    d1 = f"2026-{m:02d}-01"
    d2 = f"2026-{m:02d}-{calendar.monthrange(2026, m)[1]:02d}"
    url = f"https://ievent.life/event/index?startDate={d1}&endDate={d2}"
    try:
        html = get(url)
    except Exception as e:  # noqa: BLE001
        print(f"  {m:02d} 月抓取失败：{e}")
        continue
    found = LINK.findall(html)
    site.extend({"id": i, "title": t} for i, t in found)
    print(f"  {m:02d} 月：{len(found)} 场")

print(f"\nievent 全年列表 {len(site)} 场（全站，未按城市筛）\n")

hit = 0
for ev in mine:
    t = norm(ev["title"])
    v = vol(ev["title"])
    best, score = None, 0.0
    for s in site:
        st = norm(s["title"])
        r = difflib.SequenceMatcher(None, t, st).ratio()
        if v and vol(s["title"]) == v:
            r += 0.25 if "link" in t or "乌托邦" in t else 0.1
        if r > score:
            best, score = s, r
    ok = score >= 0.62
    hit += ok
    print(f"{'✓' if ok else '×'} {ev['date']} {ev['title'][:30]:30s} -> "
          f"{best['title'][:30] if best else '-':30s} {score:.2f} /event/{best['id'] if best else ''}")

print(f"\n覆盖 {hit}/{len(mine)} 场")
