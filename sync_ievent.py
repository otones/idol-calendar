# -*- coding: utf-8 -*-
"""把 ievent.life 的数据抓下来 → 匹配到日历活动 → 落证据和事实 → 出清单。

分三步，每步可单独跑：

    python sync_ievent.py --crawl 2026      # 抓全年（分月翻页），存 event_evidence
    python sync_ievent.py --match           # 匹配活动、抽事实、同步 ievent_person
    python sync_ievent.py --report          # 出三张清单（待补场次 / 待建团 / 可导入环节）

设计要点：
- **先存原文再抽事实**。event_evidence 一行一份原始 JSON，event_fact 一行一件事，
  出错了删掉重跑就行，不会碰到正式表。
- **匹配日期是硬约束**。只跟同一天的活动比，再按场地前缀 + Vol 号 + 标题相似度打分，
  避免「偶像乌托邦 Vol.41」被 6 月那场同名活动抢走。
- **不自动建团**。ievent 的 pid 先记进 ievent_person，对不上库里的就挂在那，
  等人在清单里勾选后再建。
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sqlite3
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as A          # noqa: E402  复用 _match_group / guess_sp_tags / _norm_name
import ievent            # noqa: E402

SCHEMA = A.SCHEMA
DB = A.DB_PATH
SRC = "ievent"


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    return conn


# 团名简繁/异体归一。ievent 众包写法混着繁体（第XIII頁頌歌 / 謎夢），
# 库里录的是其中一种，不归一就永远对不上。
TC_MAP = str.maketrans({
    "頁": "页", "頌": "颂", "謎": "谜", "夢": "梦", "織": "织", "紗": "纱", "戀": "恋",
    "語": "语", "樂": "乐", "龍": "龙", "時": "时", "華": "华", "雲": "云", "愛": "爱",
    "貓": "猫", "團": "团", "點": "点", "線": "线", "響": "响", "藝": "艺", "體": "体",
    "聲": "声", "門": "门", "風": "风", "飛": "飞", "電": "电", "靈": "灵", "際": "际",
    "會": "会", "實": "实", "現": "现", "質": "质", "鏡": "镜", "輝": "辉", "銀": "银",
    "黃": "黄", "紅": "红", "綠": "绿", "藍": "蓝", "麗": "丽", "亞": "亚", "爾": "尔",
    "與": "与", "為": "为", "於": "于", "這": "这", "們": "们", "個": "个", "來": "来",
    "東": "东", "無": "无", "數": "数", "學": "学", "園": "园", "國": "国", "覺": "觉",
    "醒": "醒", "蟲": "虫", "號": "号", "訊": "讯", "庫": "库", "劃": "划", "創": "创",
    "動": "动", "勢": "势", "區": "区", "協": "协", "單": "单", "嚴": "严", "壽": "寿",
})


def core_name(s: str) -> str:
    """团体身份用的核心名：只留汉字，简繁归一。英文/假名/符号/数字一律不看。

    「呼叫转移AngelRing」和「呼叫转移」在这里是同一个 key —— 这正是用户的判断口径：
    中英文组合的团名，认团只看中文。
    """
    return re.sub(r"[^\u4e00-\u9fff]+", "", (s or "").translate(TC_MAP))


def _match_by_core(conn, name: str) -> int | None:
    """中英文混写的兜底匹配。`_match_group` 认不出时走这里。

    规则刻意保守：
    - 中文核心相同 → 认（呼叫转移AngelRing ≡ 呼叫转移）
    - 一方包含另一方且较短一方 ≥3 字 → 认（逆命交响 ⊂ 逆命交响Antifate）
    - 两边都没有中文（纯英文团）→ 用归一全名完全相同才认（Gara ≡ gara）
    - 核心只有 1~2 字的（「梦」「雲」）一律不认，太容易撞
    """
    tc = core_name(name)
    tn = A._norm_name(name)
    for g in A.rows(conn, "SELECT id, name, aliases FROM idol_group"):
        for c in [g["name"]] + (A._loads(g["aliases"], []) or []):
            cc = core_name(c)
            if tc and cc:
                if len(tc) < 2 or len(cc) < 2:
                    continue
                if cc == tc:
                    return g["id"]
                if len(cc) >= 3 and cc in tc:
                    return g["id"]
                if len(tc) >= 3 and tc in cc:
                    return g["id"]
            elif not tc and not cc and tn:
                if tn == A._norm_name(c):
                    return g["id"]
    return None


def _word_contains(long_s: str, short_s: str) -> bool:
    """`short_s` 是否作为**独立片段**出现在 `long_s` 里（不能切在英文字母中间）。

    「enai」在「爱酱renai」里是 renai 的后半截，不是独立词 —— 认了就会把
    爱酱Renai 并进 enai。而「呼叫转移」在「呼叫转移angelring」开头、「翼下之愿」
    在「翼下之愿yokukano」开头，都是干净边界，照旧认。
    """
    if not short_s:
        return False
    i = long_s.find(short_s)
    while i >= 0:
        before = long_s[i - 1] if i > 0 else ""
        after = long_s[i + len(short_s):i + len(short_s) + 1]
        glued = (before.isalpha() and short_s[0].isalpha()) or \
                (after.isalpha() and short_s[-1].isalpha())
        if not glued:
            return True
        i = long_s.find(short_s, i + 1)
    return False


def _exact_group(conn, name: str) -> int | None:
    """归一后完全同名（或命中别名）就认，不看中文核心长短。

    这是唯一能救「雾Ukimu」这类核心只有 1 个字的团的通道：
    核心比对要求 ≥2 字、相似度又被长度比卡住，于是同名同姓也认不出来，
    重跑一次就多建一个同名团（库里已经出现过 127/128 两个 `雾Ukimu`）。
    """
    n = A._norm_name(name)
    if not n:
        return None
    for g in A.rows(conn, "SELECT id, name, aliases FROM idol_group"):
        for c in [g["name"]] + (A._loads(g["aliases"], []) or []):
            if A._norm_name(c) == n:
                return g["id"]
    return None


def match_group(conn, name: str) -> int | None:
    """比 `app._match_group` 保守一档的团体匹配。

    `_match_group` 是为了啃海报 OCR 的错字才写得很松（等长差一字、中英分离都能认），
    代价是会把 `TerrorSickle` 认成 `ERROZ`（terrorsickle 里的 "error" 只差 ERROZ 一个字）。
    ievent 的名单是结构化文本、不存在 OCR 错字，所以这里加一道复核：

    - 归一后互相包含（且不切在英文单词中间）→ 认（翼下之愿 ⊂ 翼下之愿yokukano）
    - 中文部分完全相同 → 认（空号-Number404 ≈ 空号404）
    - 整体相似度 ≥ 0.7 → 认
    - 其余一律不认，留给「待建团」清单
    """
    name = (name or "").strip()
    if not name:
        return None
    # 0 一模一样（含别名）先认。中文核心只有一两个字的团（雾Ukimu、Gara、雲Kumo）
    #   后面的核心/相似度规则一律不敢认，不先判就会每次重跑都重新建一个同名团。
    exact = _exact_group(conn, name)
    if exact:
        return exact
    gid = A._match_group(conn, name)
    g = A.one(conn, "SELECT name, aliases FROM idol_group WHERE id=?", (gid,)) if gid else None
    if not g:
        return _match_by_core(conn, name)
    n = A._norm_name(name)
    for c in [g["name"]] + (A._loads(g["aliases"], []) or []):
        nc = A._norm_name(c)
        if not nc:
            continue
        if nc == n or _word_contains(n, nc) or _word_contains(nc, n):
            return gid
        h1 = core_name(c)
        h2 = core_name(name)
        if len(h1) >= 2 and h1 == h2:
            return gid
        # 相似度只在两边长度接近时才采信：否则「enai」和「爱酱renai」也有 0.73，
        # 会把爱酱Renai 并进 enai。长度差一倍的，属于包含关系，该由上面的边界规则管。
        if min(len(n), len(nc)) / max(len(n), len(nc)) >= 0.6:
            if difflib.SequenceMatcher(None, n, nc).ratio() >= 0.70:
                return gid
    # 复核没过（多半是 _match_group 认错，比如 TerrorSickle→ERROZ）也不是直接放弃，
    # 交给只看中文核心的保守匹配再试一次。
    return _match_by_core(conn, name)


_MEMBER_IDX: list[tuple] | None = None


def _member_index(conn) -> list[tuple]:
    """成员表展平成 (id, 写法, 归一全名, 中文核心)，只在进程内建一次。"""
    global _MEMBER_IDX
    if _MEMBER_IDX is None:
        idx = []
        for r in A.rows(conn, "SELECT id, name, aliases FROM member"):
            for c in [r["name"]] + (A._loads(r["aliases"], []) or []):
                if c:
                    idx.append((r["id"], c, A._norm_name(c), core_name(c)))
        _MEMBER_IDX = idx
    return _MEMBER_IDX


def match_member(conn, name: str) -> int | None:
    """这个环节是不是库里已有的个人偶像（member），返回 member.id。

    个人和团要分开：「Gara」「织织kaori」「神代奈奈子」是 solo，不该出现在待建团。
    规则跟团名一致——中英组合只看中文：
    - 归一全名相同 → 认（Gara ≡ gara、Koisa大蔻蔻 ≡ Koisa_大蔻蔻）
    - 中文核心相同且短方是长方的完整前缀 → 认（织织kaori → 织织）
    - 中文核心相同且 ≥3 字 → 认（黄黎蓉 / 黄黎蓉Liora）
    """
    name = (name or "").strip()
    if not name:
        return None
    tn, tc = A._norm_name(name), core_name(name)
    idx = _member_index(conn)
    for mid, _c, cn, _cc in idx:
        if cn and cn == tn:
            return mid
    if not tc:
        return None
    for mid, c, _cn, cc in idx:
        if not cc or cc != tc:
            continue
        if name.startswith(c) or c.startswith(name) or len(cc) >= 3:
            return mid
    return None


def vol_of(title: str) -> str:
    m = re.search(r"(?i)vol\.?\s*(\d+(?:\.\d+)?)", title or "")
    return m.group(1) if m else ""


def venue_key(s: str) -> str:
    return A._norm_name(s or "")


def venue_match(a: str, b: str) -> bool:
    """场地名比对：我们库里存的是简称（ECHO SPACE / GDX LIVE），
    ievent 写全称（ECHO SPACE 杭州吾角天街）。取前缀 2 字比对，太短的不用。"""
    x, y = venue_key(a), venue_key(b)
    if not x or not y:
        return False
    if x in y or y in x:
        return True
    for n in (4, 3, 2):
        if len(x) >= n and len(y) >= n and x[:n] == y[:n]:
            return True
    return False


def score(ev: dict, iev: dict) -> float:
    """同日打分：场地 0.45 + Vol 相同 0.20 + 标题相似度 0~1 + 同日基础 0.10。"""
    s = 0.10
    if venue_match(ev.get("vname") or "", ievent.venue_name(iev)):
        s += 0.45
    v1, v2 = vol_of(ev.get("title") or ""), vol_of(iev.get("title") or "")
    if v1 and v1 == v2:
        s += 0.20
    s += difflib.SequenceMatcher(None, A._norm_name(ev.get("title")),
                                 A._norm_name(iev.get("title"))).ratio()
    return round(s, 3)


# ---------- 1. 抓取 ----------

def crawl(year: int, area: str = ievent.HZ) -> int:
    conn = connect()
    evs = ievent.crawl_year(year, area)
    stamp = now()
    for e in evs:
        conn.execute("""INSERT INTO event_evidence
                          (event_id, source, ref, title, date, venue, payload, created_at)
                        VALUES (NULL, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(source, ref) DO UPDATE SET
                          title=excluded.title, date=excluded.date, venue=excluded.venue,
                          payload=excluded.payload, created_at=excluded.created_at""",
                     (SRC, f"/event/{e.get('event_id')}", (e.get("title") or "").strip(),
                      e.get("date") or "", ievent.venue_name(e),
                      json.dumps(e, ensure_ascii=False), stamp))
    conn.commit()
    n = len(evs)
    conn.close()
    print(f"抓取完成：{year} 年杭州 {n} 场，已写入 event_evidence")
    return n


# ---------- 2. 匹配 + 抽事实 ----------

def load_events(conn) -> list[dict]:
    return A.rows(conn, """
        SELECT e.id, e.date, e.title, COALESCE(v.name,'') AS vname
        FROM event e LEFT JOIN venue v ON v.id = e.venue_id
        ORDER BY e.date""")


def assign(conn) -> list[dict]:
    """一对一分配给证据。全局按分数降序贪心，避免一场被两条证据抢。"""
    evs = load_events(conn)
    by_date: dict[str, list[dict]] = {}
    for e in evs:
        by_date.setdefault(e["date"], []).append(e)

    evs_rows = A.rows(conn, "SELECT id, ref, date FROM event_evidence WHERE source=?", (SRC,))
    pairs: list[tuple[float, int, int]] = []
    for er in evs_rows:
        iev = {"title": "", "date": er["date"]}
        raw = A.one(conn, "SELECT payload, title, venue FROM event_evidence WHERE id=?", (er["id"],))
        if not raw:
            continue
        payload = json.loads(raw["payload"])
        iev = payload
        for cand in by_date.get(er["date"] or "", []):
            sc = score(cand, iev)
            if sc >= 0.50:
                pairs.append((sc, cand["id"], er["id"]))

    pairs.sort(reverse=True)
    used_ev: set[int] = set()
    used_row: set[int] = set()
    out: list[dict] = []
    for sc, eid, rowid in pairs:
        if eid in used_ev or rowid in used_row:
            continue
        used_ev.add(eid)
        used_row.add(rowid)
        conn.execute("UPDATE event_evidence SET event_id=?, match_score=? WHERE id=?",
                     (eid, sc, rowid))
        out.append({"event_id": eid, "evidence_id": rowid, "score": sc})

    # 没被认领的证据清空 event_id（重跑时可能换了分配）
    for er in evs_rows:
        if er["id"] not in used_row:
            conn.execute("UPDATE event_evidence SET event_id=NULL, match_score=NULL WHERE id=?",
                         (er["id"],))
    conn.commit()
    return out


def upsert_person(conn, pid: int, name: str, original: str, date: str, cache: dict) -> int | None:
    if pid in cache:
        gid, note = cache[pid]
    else:
        gid = match_group(conn, name)
        note = "exact" if gid else "?"
        cache[pid] = (gid, note)
    row = A.one(conn, "SELECT seen_count FROM ievent_person WHERE pid=?", (pid,))
    if row:
        conn.execute("""UPDATE ievent_person SET seen_count=seen_count+1,
                          last_seen=?, name=?, group_id=COALESCE(?, group_id),
                          match_note=COALESCE(?, match_note) WHERE pid=?""",
                     (date, name, gid, note if gid else None, pid))
    else:
        conn.execute("""INSERT INTO ievent_person
                          (pid, name, original_name, group_id, match_note, seen_count, first_seen, last_seen)
                        VALUES (?,?,?,?,?,1,?,?)""",
                     (pid, name, original, gid, note if gid else "?", date, date))
    return gid


def extract(conn) -> dict:
    """把已匹配的证据抽成事实。重跑安全：先删这批 event 的 ievent 事实再重建。"""
    matched = A.rows(conn, """SELECT id, event_id, payload, date FROM event_evidence
                              WHERE source=? AND event_id IS NOT NULL""", (SRC,))
    event_ids = [m["event_id"] for m in matched]
    if event_ids:
        q = ",".join("?" * len(event_ids))
        conn.execute(f"DELETE FROM event_fact WHERE source=? AND event_id IN ({q})",
                     [SRC] + event_ids)
    stamp = now()
    cache: dict[int, tuple] = {}
    stats = {"events": 0, "appearance": 0, "solo": 0, "sp": 0, "price": 0, "url": 0, "time": 0}

    for m in matched:
        ev = json.loads(m["payload"])
        eid, edid, date = m["event_id"], m["id"], m["date"]
        stats["events"] += 1

        def add(kind, subject, slot=None, pid=None, gid=None, order_no=None,
                detail=None, conf=0.85):
            conn.execute("""INSERT OR REPLACE INTO event_fact
                              (event_id, evidence_id, kind, subject, person_pid, group_id,
                               slot, order_no, detail, confidence, source, created_at)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (eid, edid, kind, subject, pid, gid, slot, order_no, detail,
                          conf, SRC, stamp))

        for it in ievent.classify(ev, resolve=lambda t: match_group(conn, t),
                                  resolve_person=lambda t: match_member(conn, t)):
            if it["kind"] == "appearance":
                pid = it["pid"]
                gid = None
                if pid:
                    gid = upsert_person(conn, pid, it["subject"], "", date, cache)
                else:
                    gid = match_group(conn, it["subject"])
                # 名字对不上库、又是众包随手写的：先记为待建团，置信度压低
                conf = 0.6 if it.get("unknown") and not gid else 0.85
                add("appearance", it["subject"], it["slot"], pid, gid, it["order_no"], conf=conf)
                stats["appearance"] += 1
            elif it["kind"] == "solo":
                # 个人偶像：事实照留（time 表、顺序都要），但不进待建团
                add("solo", it["subject"], it["slot"], it["pid"], None, it["order_no"],
                    detail=f"member:{it['member_id']}", conf=0.9)
                stats["solo"] += 1
            elif it["kind"] == "sp":
                add("sp", it["subject"], it["slot"], None, None, it["order_no"], conf=0.8)
                stats["sp"] += 1
            else:                                     # open / start
                add(it["kind"], it["subject"], it["slot"], detail=it["start"])
                stats["time"] += 1

        # 时间表为空 / 全是流程项时，用出场名单兜底：没有顺序和时段，但名单本身有用
        has_app = A.one(conn, """SELECT COUNT(*) n FROM event_fact
                                 WHERE event_id=? AND kind IN ('appearance','solo')""",
                        (eid,))["n"]
        if not has_app:
            for i, p in enumerate(ievent.persons(ev), 1):
                name = (p.get("name") or "").strip()
                if not name:
                    continue
                pid = p.get("pid")
                mid = match_member(conn, name)
                if mid:
                    add("solo", name, None, pid, None, i, detail=f"member:{mid}", conf=0.8)
                    stats["solo"] += 1
                    continue
                gid = upsert_person(conn, pid, name, p.get("original_name") or "", date, cache)
                add("appearance", name, None, pid, gid, i, conf=0.7)
                stats["appearance"] += 1
                stats["from_list"] = stats.get("from_list", 0) + 1

        # 时间表里没写开场/开演时，用 props 里的单值补
        for kind, val in (("open", ievent.open_time(ev)), ("start", ievent.start_time(ev))):
            if val and not A.one(conn, "SELECT id FROM event_fact WHERE event_id=? AND kind=?",
                                 (eid, kind)):
                add(kind, "开场" if kind == "open" else "开演", val, detail=val)

        for pi in ievent.price_items(ev):
            add("price", pi["label"], detail=pi["price"])
            stats["price"] += 1
        u = ievent.official_url(ev)
        if u:
            add("official_url", "官宣", detail=u, conf=0.9)
            stats["url"] += 1

    conn.commit()
    return stats


# ---------- 3. 清单 ----------

IDOL_HINTS = ("idol", "link0571", "乌托邦", "偶像", "fes", "vol", "共生体",
              "克珞星", "ani", "拼盘", "生日sp", "地下")


def looks_idol(ev: dict) -> bool:
    """区分偶活和 ievent 上同城收录的其他二次元活动。

    杭州 2026 那 68 场里混着石黑英雄/丰田裕大见面会、特摄 Only、京英一 Tour ——
    它们不是偶活，混在清单里要人一眼眼挑太费劲。
    判据：出场团体 ≥3 家（见面会通常 1 家），或标题/标签带偶活特征词。
    """
    if len(ievent.persons(ev)) >= 3:
        return True
    title = (ev.get("title") or "").lower()
    if any(k in title for k in IDOL_HINTS):
        return True
    tags = " ".join((t.get("name") or "") for t in (ev.get("tags") or []))
    return ("地下偶像" in tags) or ("拼盘" in tags)


def report(conn) -> dict:
    unmatched = A.rows(conn, """
        SELECT id, ref, title, date, venue, payload FROM event_evidence
        WHERE source=? AND event_id IS NULL ORDER BY date""", (SRC,))
    new_events = []
    for r in unmatched:
        p = json.loads(r["payload"])
        new_events.append({
            "evidence_id": r["id"], "ref": r["ref"], "title": r["title"],
            "date": r["date"], "venue": r["venue"],
            "n_person": len(ievent.persons(p)),
            "n_section": len(ievent.sections(p)),
            "persons": [x.get("name") for x in ievent.persons(p)][:12],
            "is_idol": looks_idol(p),
        })

    # 待建团要同时覆盖两种写法：有 pid 的（ievent 登记过的团）和没 pid 的
    # （众包随手写在 text 段里的名字），所以从 fact 反查而不是只看 ievent_person。
    new_groups = A.rows(conn, """
        SELECT f.subject AS name, COUNT(*) AS seen_count,
               (SELECT p.pid FROM ievent_person p WHERE p.name = f.subject LIMIT 1) AS pid,
               MIN(e.date) AS first_seen, MAX(e.date) AS last_seen
        FROM event_fact f JOIN event e ON e.id = f.event_id
        WHERE f.source=? AND f.kind='appearance' AND f.group_id IS NULL
          AND f.subject NOT IN (SELECT name FROM ievent_person WHERE decided=2)
        GROUP BY f.subject
        ORDER BY seen_count DESC, name""", (SRC,))

    # 同一个团在 ievent 上常有两种写法（呼叫转移AngelRing / 呼叫转移、
    # 第XIII页颂歌 / 第XIII頁頌歌），按中文核心并成一条，见数取和。
    # 显示名取最长的那一种（信息最全），其余写法记进 variants。
    agg: dict[str, dict] = {}
    for r in new_groups:
        key = core_name(r["name"]) or A._norm_name(r["name"]) or r["name"]
        if len(key) < 2:
            key = "exact:" + r["name"]          # 「梦」「雲」这种短核心不合并，容易误吞
        cur = agg.get(key)
        if not cur:
            agg[key] = {**r, "variants": [r["name"]]}
            continue
        cur["seen_count"] += r["seen_count"]
        cur["variants"].append(r["name"])
        if r["first_seen"] and (not cur["first_seen"] or r["first_seen"] < cur["first_seen"]):
            cur["first_seen"] = r["first_seen"]
        if r["last_seen"] and (not cur["last_seen"] or r["last_seen"] > cur["last_seen"]):
            cur["last_seen"] = r["last_seen"]
        if not cur.get("pid") and r.get("pid"):
            cur["pid"] = r["pid"]
        if len(r["name"]) > len(cur["name"]):
            cur["name"] = r["name"]
    new_groups = sorted(agg.values(), key=lambda x: (-x["seen_count"], x["name"]))

    # 只列「还没有任何环节」的场次：已经有环节的场次导入会和我们手录的打架，
    # 那些留给以后做「顺序校对」，不混在补录里。
    importable = A.rows(conn, """
        SELECT f.event_id, e.date, e.title, COUNT(*) AS n
        FROM event_fact f JOIN event e ON e.id=f.event_id
        WHERE f.source=? AND f.kind IN ('appearance','sp')
          AND (SELECT COUNT(*) FROM appearance a WHERE a.event_id=f.event_id) = 0
        GROUP BY f.event_id ORDER BY e.date""", (SRC,))
    detail = []
    for it in importable:
        acts = A.rows(conn, """SELECT kind, subject, group_id, slot, order_no
                               FROM event_fact WHERE event_id=? AND source=?
                                 AND kind IN ('appearance','sp')
                               ORDER BY COALESCE(order_no, 999)""", (it["event_id"], SRC))
        detail.append({**it, "items": acts})

    return {"new_events": new_events, "new_groups": new_groups,
            "importable": detail,
            "summary": {
                "evidence": A.one(conn, "SELECT COUNT(*) n FROM event_evidence WHERE source=?",
                                  (SRC,))["n"],
                "matched": A.one(conn, """SELECT COUNT(*) n FROM event_evidence
                                          WHERE source=? AND event_id IS NOT NULL""", (SRC,))["n"],
                "new_events": len(new_events),
                "new_groups": len(new_groups),
                "importable_events": len(detail),
                "importable_items": sum(d["n"] for d in detail),
            }}


# ---------- 4. 应用勾选 ----------

def slot_norm(rng: str) -> str | None:
    """'14:30~14:50' → '14:30–14:50'。库里统一用 en dash，前端按时段排序靠它。"""
    a, b = ievent.split_slot(rng or "")
    if a and b:
        return f"{a}–{b}"
    return a or None


def items_of(conn, ev: dict) -> list[dict]:
    """一场活动要导入的环节。时间表优先，时间表为空就用出场名单兜底。

    注意不要合并 `xxx生日SP part1 / part2`：实测有「饭饭 part1 → 纯 part1 →
    饭饭 part2 → 纯 part2」这种两人交替的排法，合并会让时段重叠、顺序失真。
    分成两条反而准确，保留原写法。
    """
    items = ievent.classify(ev, resolve=lambda t: match_group(conn, t),
                            resolve_person=lambda t: match_member(conn, t))
    if any(it["kind"] in ("appearance", "sp", "solo") for it in items):
        return items
    return [{"kind": "appearance", "subject": (p.get("name") or "").strip(),
             "pid": p.get("pid"), "slot": "", "order_no": i}
            for i, p in enumerate(ievent.persons(ev), 1)]


def _venue_id(conn, name: str) -> int | None:
    if not name:
        return None
    hit = A.one(conn, "SELECT id FROM venue WHERE name=?", (name,))
    if hit:
        return hit["id"]
    for v in A.rows(conn, "SELECT id, name FROM venue"):
        if venue_match(v["name"], name):
            return v["id"]
    return A.insert(conn, "venue", {"name": name},
                    ("name", "address", "lat", "lng", "url"))


def _write_tickets(conn, eid: int, ev: dict) -> int:
    """已有票价就不动；没票价的才写，避免覆盖手录。"""
    if A.one(conn, "SELECT id FROM event_ticket WHERE event_id=? LIMIT 1", (eid,)):
        return 0
    n = 0
    for i, pi in enumerate(ievent.price_items(ev), 1):
        conn.execute("""INSERT INTO event_ticket (event_id,label,price,currency,order_no)
                        VALUES (?,?,?,?,?)""", (eid, pi["label"], pi["price"], "CNY", i))
        n += 1
    conn.commit()
    return n


def _make_room(conn, eid: int, pos: int) -> None:
    """把第 pos 位及之后的行整体后移一位，给新插入的环节腾位置。

    `_apply_appearance` 的 INSERT 已经写了 order_no=pos，随后的 `_place` 会看到
    「当前就是 pos」直接 return，不会替别人挪位 —— 所以腾位必须在这之前做。
    """
    conn.execute("""UPDATE appearance SET order_no = COALESCE(order_no,0) + 1
                    WHERE event_id=? AND COALESCE(order_no,0) >= ?""", (eid, pos))
    conn.commit()


def _insert_pos(conn, eid: int, start: str, fallback: int) -> int:
    """按时段找插入位置：第一个开始时间比它晚的环节前面。

    追补场景（先导名单、后补建团）如果直接追加到末尾，会出现
    「第 6 位 13:15」排在「第 5 位 15:00」后面这种明显不对劲的顺序。
    """
    if not start:
        return fallback
    for r in A.rows(conn, """SELECT order_no, slot_time FROM appearance
                             WHERE event_id=? ORDER BY order_no, id""", (eid,)):
        s0 = A._slot_key(r["slot_time"])
        if s0 and s0 > start:
            return int(r["order_no"] or 1)
    return fallback


def _write_items(conn, eid: int, ev: dict) -> tuple[int, int]:
    """写环节。认不出团体的不写——宁可漏，也不让 _apply_appearance 自动造团。

    两条规则：
    - 顺序号在**过滤之后**重新编号，_place 是按位插入的，pos 有空洞前端会跳着显示；
    - 逐条判重而不是整场跳过：这样先导入、之后再把漏掉的团补建回来时，
      重跑还能把新增的那几家追到末尾，同时不会把已有的插一遍。
    """
    existing_g = {r["group_id"] for r in A.rows(conn, """SELECT group_id FROM appearance
                     WHERE event_id=? AND group_id IS NOT NULL""", (eid,))}
    existing_sp = {A._norm_name(r["label"]) for r in A.rows(conn,
                   """SELECT label FROM appearance WHERE event_id=? AND kind='special'""", (eid,))}
    pos = A.one(conn, "SELECT COALESCE(MAX(order_no),0) n FROM appearance WHERE event_id=?",
                (eid,))["n"]

    prepared: list[tuple[str, dict, int | None]] = []
    for it in items_of(conn, ev):
        if it["kind"] in ("open", "start"):
            continue
        if it["kind"] == "sp":
            if A._norm_name(it["subject"]) in existing_sp:
                continue
            prepared.append(("sp", it, None))
            continue
        gid = match_group(conn, it["subject"])
        if gid and gid not in existing_g:
            prepared.append(("group", it, gid))

    n_app = n_sp = 0
    for kind, it, gid in prepared:
        slot = slot_norm(it.get("slot"))
        start = ievent.split_slot(it.get("slot") or "")[0] if it.get("slot") else ""
        cur_max = A.one(conn, "SELECT COALESCE(MAX(order_no),0) n FROM appearance "
                              "WHERE event_id=?", (eid,))["n"]
        # 有时段就插到正确位置，没时段（纯名单）就追加到末尾
        pos = _insert_pos(conn, eid, start, cur_max + 1) if start else cur_max + 1
        _make_room(conn, eid, pos)
        if kind == "sp":
            A._apply_appearance(conn, {
                "event_id": eid, "kind": "special", "is_special": 1,
                "label": it["subject"], "pos": pos, "slot_time": slot,
                "sp_tags": A.guess_sp_tags(it["subject"]),
            })
            n_sp += 1
            continue
        A._apply_appearance(conn, {
            "event_id": eid, "kind": "group", "group_id": gid,
            "pos": pos, "slot_time": slot,
        })
        n_app += 1
    return n_app, n_sp


def _fill_event_fields(conn, eid: int, ev: dict) -> None:
    """只补空字段，不覆盖已有值。"""
    for field, val in (("open_time", ievent.open_time(ev)),
                       ("start_time", ievent.start_time(ev)),
                       ("announce_url", ievent.official_url(ev))):
        if val:
            conn.execute(f"UPDATE event SET {field}=? WHERE id=? AND COALESCE({field},'')=''",
                         (val, eid))
    conn.commit()


def _relink_group(conn, gid: int, name: str) -> int:
    """把某个团在事实表里的环节挂上 group_id，返回挂上的条数。

    除了 subject 完全相同的写法，同核心的其他写法（呼叫转移AngelRing / 呼叫转移）也一起挂：
    否则建完「呼叫转移AngelRing」，那 9 场写「呼叫转移」的环节仍然是 group_id 空，
    待建团清单里又冒出一条「呼叫转移」—— 用户会以为没建成功。
    """
    n = conn.execute("""UPDATE event_fact SET group_id=?
                        WHERE kind='appearance' AND subject=? AND group_id IS NULL""",
                     (gid, name)).rowcount
    k = core_name(name)
    if len(k) >= 2:
        for r in A.rows(conn, """SELECT DISTINCT subject FROM event_fact
                                 WHERE kind='appearance' AND group_id IS NULL
                                   AND subject IS NOT NULL"""):
            if r["subject"] != name and core_name(r["subject"]) == k:
                n += conn.execute("""UPDATE event_fact SET group_id=?
                                     WHERE kind='appearance' AND subject=?
                                       AND group_id IS NULL""",
                                  (gid, r["subject"])).rowcount
    return n


def apply_selection(conn, groups=None, events=None, imports=None) -> dict:
    groups, events, imports = groups or [], events or [], imports or []
    out = {"groups": [], "events": [], "appearances": 0, "sp": 0,
           "tickets": 0, "skipped": []}

    # 1 先建团：环节要挂上去，顺序不能反
    for name in groups:
        name = (name or "").strip()
        if not name:
            continue
        # 勾选的团可能已经存在（只是 ievent 写了另一种写法），先认再建，避免重复建团
        exist = match_group(conn, name)
        if exist:
            conn.execute("UPDATE ievent_person SET group_id=?, decided=1 WHERE name=?", (exist, name))
            _relink_group(conn, exist, name)
            conn.commit()
            continue
        # 个人偶像被误勾成团时兜一手：库里已有这个人就不再建团
        if match_member(conn, name):
            conn.execute("UPDATE ievent_person SET decided=2 WHERE name=?", (name,))
            conn.commit()
            out["skipped"].append(f"{name} 是个人偶像，不建团")
            continue
        # 同核心的其他写法（呼叫转移AngelRing / 呼叫转移）一并记成别名，
        # 以后 ievent 再写另一种写法也能靠中文核心认回来。
        k = core_name(name)
        sibs = []
        if len(k) >= 2:
            sibs = sorted({r["subject"] for r in A.rows(conn,
                            "SELECT DISTINCT subject FROM event_fact "
                            "WHERE kind='appearance' AND subject IS NOT NULL")
                           if r["subject"] != name and core_name(r["subject"]) == k})
        gid = A.insert(conn, "idol_group", {
            "name": name,
            "aliases": json.dumps(sibs, ensure_ascii=False) if sibs else None,
            "color": A.GROUP_PALETTE[len(out["groups"]) % len(A.GROUP_PALETTE)],
            "note": "ievent 补录",
        }, A.GROUP_FIELDS)
        conn.execute("UPDATE ievent_person SET group_id=?, decided=1 WHERE name=?", (gid, name))
        _relink_group(conn, gid, name)
        conn.commit()
        out["groups"].append({"id": gid, "name": name})

    # 2 建活动（ievent 独有、我们还没有的那些）
    for evid in events:
        ed = A.one(conn, "SELECT * FROM event_evidence WHERE id=? AND source=?", (evid, SRC))
        if not ed:
            out["skipped"].append(f"证据 {evid} 不存在")
            continue
        if ed["event_id"]:
            out["skipped"].append(f"{ed['title']} 已经对上活动了")
            continue
        ev = json.loads(ed["payload"])
        title = (ev.get("title") or ed["title"] or "").strip()
        if not title or not (ev.get("date") or ed["date"]):
            out["skipped"].append(f"证据 {evid} 缺日期或标题")
            continue
        eid = A.insert(conn, "event", {
            "date": ev.get("date") or ed["date"],
            "title": title,
            "open_time": ievent.open_time(ev) or None,
            "start_time": ievent.start_time(ev) or None,
            "venue_id": _venue_id(conn, ievent.venue_name(ev) or ed["venue"] or ""),
            "announce_url": ievent.official_url(ev) or None,
            "note": f"ievent {ed['ref']}",
        }, A.EVENT_FIELDS)
        conn.execute("UPDATE event_evidence SET event_id=? WHERE id=?", (eid, evid))
        conn.commit()
        out["tickets"] += _write_tickets(conn, eid, ev)
        a, s = _write_items(conn, eid, ev)
        out["appearances"] += a
        out["sp"] += s
        out["events"].append({"id": eid, "title": title, "date": ev.get("date")})

    # 3 补已有活动的环节
    for eid in imports:
        ed = A.one(conn, "SELECT * FROM event_evidence WHERE source=? AND event_id=?",
                   (SRC, eid))
        if not ed:
            out["skipped"].append(f"活动 {eid} 没有 ievent 证据")
            continue
        ev = json.loads(ed["payload"])
        a, s = _write_items(conn, eid, ev)
        out["appearances"] += a
        out["sp"] += s
        out["tickets"] += _write_tickets(conn, eid, ev)
        _fill_event_fields(conn, eid, ev)

    conn.commit()
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--crawl", type=int, default=0, help="抓某一年（如 2026）")
    ap.add_argument("--area", default=ievent.HZ)
    ap.add_argument("--match", action="store_true", help="匹配活动并抽事实")
    ap.add_argument("--report", action="store_true", help="输出三张清单")
    ap.add_argument("--json", default="", help="清单写到这个路径")
    args = ap.parse_args()

    if args.crawl:
        crawl(args.crawl, args.area)
    if args.match:
        conn = connect()
        got = assign(conn)
        st = extract(conn)
        print(f"匹配 {len(got)} 场；抽出 团体 {st['appearance']} / 个人 {st['solo']} / "
              f"特别 {st['sp']} / 时间 {st['time']} / 票价 {st['price']} / 链接 {st['url']}")
        conn.close()
    if args.report:
        conn = connect()
        rep = report(conn)
        conn.close()
        s = rep["summary"]
        print(f"\n证据 {s['evidence']} 份，匹配上 {s['matched']} 场")
        print(f"待补场次 {s['new_events']} 场 / 待建团 {s['new_groups']} 个 / "
              f"可导入环节 {s['importable_items']} 条（{s['importable_events']} 场）")
        if args.json:
            with open(args.json, "w", encoding="utf-8") as f:
                json.dump(rep, f, ensure_ascii=False, indent=1)
            print(f"清单已写入 {args.json}")


if __name__ == "__main__":
    main()
