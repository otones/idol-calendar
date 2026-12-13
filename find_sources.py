"""从活动标题倒推主办方账号。

一场拼盘/系列活动的官宣只由主办方发，但**搜关键词搜不到主办方**：搜索结果被
观众直拍 / 抽奖博占满（实测 49 场里，官方公告能排进前三的不到两成）。

所以分两步：
  1. 搜索：每场活动搜 1–3 个词，把出现的账号都收成候选（噪声不重要，只要人在里面）；
  2. 验身：逐个候选翻它的时间线，数「有多少场活动的日期 ±2 天内，它发过带这个系列
     名字 / Vol 号的博」—— 主办方会覆盖全场次，观众号最多覆盖一两场。

用法：
    python find_sources.py                 # 只打印候选与覆盖度
    python find_sources.py --series 大悦城  # 只看某一批
    python find_sources.py --apply         # 覆盖 ≥3 场的写进 weibo_source
"""
from __future__ import annotations

import argparse
import datetime
import re
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB = BASE / "data" / "idol.db"

import weibo  # noqa: E402


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def strip_decor(s: str) -> str:
    return re.sub(r"[「」『』【】\[\]（）()◆☆♡!！~～·,，、]+", " ", s or "")


def series_key(title: str) -> str:
    """活动标题 → 系列关键词（去掉 Vol 号、日期、装饰之后的主体）。"""
    t = strip_decor(title)
    t = re.sub(r"(?i)\bvol\.?\s*\d+(\.\d+)?", " ", t)
    t = re.sub(r"\d{1,2}\s*月\s*\d{1,2}\s*日", " ", t)
    t = re.sub(r"(联合)?生日\s*sp|生日sp|公开排练|文化节|mini\s*fes\.?", " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


def vol_no(title: str) -> str:
    m = re.search(r"(?i)vol\.?\s*(\d+(?:\.\d+)?)", title or "")
    return m.group(1) if m else ""


def queries_for(title: str, venue: str) -> list[str]:
    vol, series = vol_no(title), series_key(title)
    out: list[str] = []
    if vol and series:
        out.append(f'"{series} {vol}"')
        out.append(f'"{series} Vol.{vol}"')
    if len(series) >= 3:
        out.append(f'"{series}"')
    if not out:
        out.append(f'"{norm(title)[:10]}"')
    return out[:3]


def window(date: str, back: int = 12, ahead: int = 3) -> tuple[str, str]:
    d = datetime.date.fromisoformat(date)
    return ((d - datetime.timedelta(days=back)).isoformat(),
            (d + datetime.timedelta(days=ahead)).isoformat())


def covers(post_text: str, ev: dict, key: str, vol: str) -> bool:
    """这条博文算不算「这场活动」的公告。"""
    t = norm(post_text)
    if not t:
        return False
    if vol and re.search(r"(?<!\d)%s(?!\d)" % re.escape(vol), t):
        return True
    k = norm(key)
    for w in (k[:5], k[-5:]):
        if len(w) >= 3 and w in t:
            return True
    return False


def load_events(conn, only: str, limit: int) -> list[dict]:
    rs = conn.execute("""
        SELECT e.id, e.date, e.title, COALESCE(v.name, '') AS venue
        FROM event e LEFT JOIN venue v ON v.id = e.venue_id
        WHERE e.date BETWEEN '2026-01-01' AND '2026-12-31'
        ORDER BY e.date""").fetchall()
    out = [dict(r) for r in rs]
    if only:
        out = [e for e in out if only in e["title"]]
    return out[:limit] if limit else out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--series", default="")
    ap.add_argument("--min-events", type=int, default=3, help="覆盖几场才算主办方")
    ap.add_argument("--max-cand", type=int, default=25, help="最多验身多少个候选号")
    args = ap.parse_args()

    if not DB.exists():
        sys.exit("找不到 data/idol.db")
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    events = load_events(conn, args.series, args.limit)
    if not events:
        sys.exit("没有匹配的活动")

    try:
        who = weibo.session()["name"]
    except weibo.WeiboError as e:
        sys.exit(f"没有能翻时间线的账号：{e}")
    print(f"用账号「{who}」，{len(events)} 场活动\n")

    # ---------- 1 搜索攒候选 ----------
    cand: dict[str, dict] = {}
    for i, ev in enumerate(events, 1):
        d1, d2 = window(ev["date"])
        for q in queries_for(ev["title"], ev["venue"]):
            try:
                hits = weibo.search_posts(q, d1, d2)
            except weibo.WeiboError as e:
                print(f"  ! {ev['date']} 搜索失败：{e}")
                break
            for h in hits[:10]:
                r = cand.setdefault(h["uid"], {"name": h["screen_name"], "seen": set()})
                r["seen"].add(ev["id"])
        if i % 10 == 0:
            print(f"  搜索进度 {i}/{len(events)}，候选 {len(cand)} 个")

    print(f"\n搜到 {len(cand)} 个候选号，开始验身（翻时间线数覆盖场次）")

    # ---------- 2 验身 ----------
    ranked: list[tuple[int, str, dict, list[dict]]] = []
    for n, (uid, rec) in enumerate(sorted(cand.items(), key=lambda kv: -len(kv[1]["seen"]))[:args.max_cand], 1):
        try:
            tl = weibo.timeline(uid, max_pages=15, stop_before="2025-12-20")
        except weibo.WeiboError as e:
            print(f"  {n:2d} {uid} {rec['name'][:14]:14s} 翻不动：{e}")
            continue
        hits: list[dict] = []
        for ev in events:
            key, vol = series_key(ev["title"]), vol_no(ev["title"])
            for p in tl["items"]:
                if not p["date"] or abs((datetime.date.fromisoformat(p["date"])
                                         - datetime.date.fromisoformat(ev["date"])).days) > 2:
                    continue
                if covers(p["text"], ev, key, vol):
                    hits.append({"event_id": ev["id"], "date": ev["date"], "title": ev["title"],
                                 "mblogid": p["mblogid"], "text": p["text"][:70]})
                    break
        ranked.append((len(hits), uid, rec, hits))
        print(f"  {n:2d} {uid} {rec['name'][:14]:14s} 帖子 {len(tl['items']):3d} 条 · 覆盖 {len(hits)} 场")

    ranked.sort(key=lambda x: -x[0])
    print("\n== 主办方候选（覆盖场次 ≥ %d 才算） ==" % args.min_events)
    for cnt, uid, rec, hits in ranked[:12]:
        flag = "★" if cnt >= args.min_events else " "
        print(f" {flag} {uid:12s} {rec['name'][:18]:18s} {cnt:2d} 场")
        for h in hits[:3]:
            print(f"      {h['date']} {h['title'][:24]:24s} {h['text'][:44]}")

    if not args.apply:
        print("\n（只打印，没改库；确认后加 --apply）")
        return

    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    picked = [(uid, rec, hits) for cnt, uid, rec, hits in ranked if cnt >= args.min_events]
    for uid, rec, hits in picked:
        series = "、".join(sorted({h["title"].split("Vol")[0].strip()[:14] for h in hits}))[:60]
        conn.execute("""INSERT INTO weibo_source (name, uid, screen_name, kind, series, note,
                                                 enabled, created_at)
                        VALUES (?,?,?,'organizer',?,?,1,?)
                        ON CONFLICT(uid) DO UPDATE SET
                            screen_name=excluded.screen_name,
                            series=COALESCE(weibo_source.series, excluded.series)""",
                     (rec["name"] or uid, uid, rec["name"], series,
                      f"覆盖 {len(hits)} 场官宣博（脚本推断，待核）", stamp))
    conn.commit()
    print(f"\n已写入 {len(picked)} 个主办方 -> weibo_source")


if __name__ == "__main__":
    main()
