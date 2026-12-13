"""偶活日历 —— 单进程 FastAPI + SQLite。

启动: python app.py --port 8770
演示数据: python app.py --seed
"""
from __future__ import annotations

import argparse
import datetime
import difflib
import hashlib
import io
import time
import json
import re
import shutil
import sqlite3
import urllib.request
import uuid
from pathlib import Path

import uvicorn
from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

import llm
import parse as wbparse
import vision
import weibo

BASE = Path(__file__).resolve().parent
DATA_DIR = BASE / "data"
PHOTO_DIR = DATA_DIR / "photos"
POSTER_DIR = DATA_DIR / "posters"
DB_PATH = DATA_DIR / "idol.db"
STATIC_DIR = BASE / "static"
SCHEMA = BASE / "schema.sql"

EVENT_FIELDS = ("date", "title", "open_time", "start_time", "venue_id", "ticket_url", "note", "announce_url")
GROUP_FIELDS = ("name", "kana", "aliases", "color", "status", "formed_on", "disbanded_on", "links", "note", "weibo_uid", "favorite")
MEMBER_FIELDS = ("name", "kana", "aliases", "color", "status", "note",
                 "weibo_uid", "weibo_name", "weibo_desc", "like_level")
SONG_FIELDS = ("group_id", "title", "aliases", "duration_sec", "is_cover",
               "romaji", "name_cn", "singer", "singer_romaji")
COSTUME_FIELDS = ("group_id", "name", "debut_on", "note")
# 团体图片：团徽（只有一张）/ 公式照（可关联成员）/ 其他图片
GROUP_IMAGE_KINDS = ("logo", "photocard", "photo")
APPEARANCE_FIELDS = ("costume_id", "order_no", "slot_time", "note", "collapsed")
# 参演类型：团体 / 个人 / 特别演出（生日 sp、周年、毕业）
APPEARANCE_KINDS = ("group", "solo", "special")

# 任期这一段的身份。只有 active / trainee 会上台；hiatus 暂休（任期没结束但不上台），
# graduated 毕业（通常 left_on 就是毕业那天）。一个人在同一团换身份 = 新开一段
MEMBERSHIP_PHASES = ("trainee", "active", "hiatus", "graduated")

# 特别演出的细分标签，可复选；other = 明确归不进上面几类
SP_TAGS = ("birthday", "graduate", "debut", "other")
# 里程碑：这个环节在团体 / 个人生命周期上卡在哪一步。和 SP 细分共用一个字段，
# 区别是它不限于特别演出 —— 团体首演、解散前最后一场都挂在普通团体环节上。
# 个人初披露 / 个人毕业要指名是谁，可能一次好几位，存在关联表 appearance_ms_member
MILESTONE_TAGS = ("group_debut", "group_final", "person_debut", "person_final")
PERSON_MS_TAGS = ("person_debut", "person_final")
TAG_NAMES = {
    "birthday": "生日SP", "graduate": "毕业SP", "debut": "披露SP", "other": "其他SP",
    "group_debut": "团体初披露场", "group_final": "团体毕业场",
    "person_debut": "个人初披露场", "person_final": "个人毕业场",
}
ALL_TAGS = SP_TAGS + MILESTONE_TAGS
SP_TAG_NAMES = {k: TAG_NAMES[k] for k in SP_TAGS}
SP_TAG_RE = (
    ("birthday", re.compile(r"生日|生誕|生诞|バースデー|バースデイ|birthday", re.I)),
    ("graduate", re.compile(r"毕业|卒業|卒业|ラストライブ|graduation", re.I)),
    ("debut", re.compile(r"披露|お披露目|出道|初登场|初登場|デビュー|debut", re.I)),
)


def norm_sp_tags(v) -> str | None:
    """把前端传来的列表 / 逗号串收敛成 'birthday,graduate'；other 与具体类同时存在时丢掉 other。"""
    if v is None:
        return None
    parts = re.split(r"[,，\s]+", v) if isinstance(v, str) else [str(x) for x in v]
    out: list[str] = []
    for p in parts:
        p = p.strip()
        if p in ALL_TAGS and p not in out:
            out.append(p)
    if len(out) > 1 and "other" in out:
        out.remove("other")
    return ",".join(out) or None


def act_tags(a: dict | None) -> list[str]:
    """库里的逗号串和前端传来的数组都吃。"""
    raw = (a or {}).get("sp_tags") or ""
    parts = raw if isinstance(raw, (list, tuple)) else re.split(r"[,，\s]+", raw)
    return [t for t in parts if t in ALL_TAGS]


def guess_sp_tags(label: str) -> str | None:
    """从「麒麟生日sp」「XX卒業公演」这类名称里猜细分标签。"""
    hit = [t for t, rx in SP_TAG_RE if rx.search(label or "")]
    return norm_sp_tags(hit)


def act_kind(a: dict | None) -> str:
    """读参演类型；老数据没有 kind 时用 is_special / group_id 反推。"""
    k = (a or {}).get("kind")
    if k in APPEARANCE_KINDS:
        return k
    if (a or {}).get("is_special"):
        return "special"
    return "group" if (a or {}).get("group_id") else "solo"


def init_db() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    PHOTO_DIR.mkdir(exist_ok=True)
    POSTER_DIR.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    _migrate(conn)
    conn.commit()
    conn.close()


def _migrate(conn) -> None:
    """给老库补新增列（executescript 的 CREATE IF NOT EXISTS 不会改已存在的表）。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(event)")}
    if "source_post_id" not in cols:
        conn.execute("ALTER TABLE event ADD COLUMN source_post_id INTEGER")
    if "announce_url" not in cols:
        conn.execute("ALTER TABLE event ADD COLUMN announce_url TEXT")
    gcols = {r[1] for r in conn.execute("PRAGMA table_info(idol_group)")}
    if gcols and "weibo_uid" not in gcols:
        conn.execute("ALTER TABLE idol_group ADD COLUMN weibo_uid TEXT")
    if gcols and "favorite" not in gcols:
        conn.execute("ALTER TABLE idol_group ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0")
    mcols = {r[1] for r in conn.execute("PRAGMA table_info(member)")}
    if mcols and "like_level" not in mcols:
        conn.execute("ALTER TABLE member ADD COLUMN like_level INTEGER NOT NULL DEFAULT 0")
    # 已经绑过官博的团体，把 uid 补上（之前只存在 source_account 里）
    # 先回填、再建唯一索引：万一历史数据里两个团绑了同一个 uid，先到先得，别让启动直接挂
    try:
        conn.execute("""UPDATE idol_group SET weibo_uid = (
                            SELECT uid FROM source_account s WHERE s.group_id = idol_group.id)
                        WHERE weibo_uid IS NULL
                          AND EXISTS (SELECT 1 FROM source_account s
                                      WHERE s.group_id = idol_group.id AND COALESCE(s.uid,'') <> '')
                          AND NOT EXISTS (SELECT 1 FROM idol_group g2
                                          WHERE g2.weibo_uid = (SELECT uid FROM source_account s
                                                                WHERE s.group_id = idol_group.id))""")
    except sqlite3.Error:
        pass
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_group_weibo "
                 "ON idol_group(weibo_uid) WHERE weibo_uid IS NOT NULL")
    conn.commit()

    vcols = {r[1] for r in conn.execute("PRAGMA table_info(vision_result)")}
    if vcols and "img_hash" not in vcols:
        conn.execute("ALTER TABLE vision_result ADD COLUMN img_hash TEXT")

    dcols = {r[1] for r in conn.execute("PRAGMA table_info(sync_draft)")}
    if dcols:
        if "origin" not in dcols:
            conn.execute("ALTER TABLE sync_draft ADD COLUMN origin TEXT")
        if "ref_id" not in dcols:
            conn.execute("ALTER TABLE sync_draft ADD COLUMN ref_id INTEGER")

    pcols = {r[1] for r in conn.execute("PRAGMA table_info(source_post)")}
    if pcols and "pics" not in pcols:
        conn.execute("ALTER TABLE source_post ADD COLUMN pics TEXT")

    # 偶像页：member 补个人微博字段
    mcols = {r[1] for r in conn.execute("PRAGMA table_info(member)")}
    if mcols:
        for col in ("weibo_uid", "weibo_name", "weibo_desc"):
            if col not in mcols:
                conn.execute(f"ALTER TABLE member ADD COLUMN {col} TEXT")

    # 团体图片：缩略图 + 原图尺寸（判定「是不是原图」用）
    gicols = {r[1] for r in conn.execute("PRAGMA table_info(group_image)")}
    if gicols:
        for col, typ in (("thumb", "TEXT"), ("width", "INTEGER"),
                         ("height", "INTEGER"), ("bytes", "INTEGER")):
            if col not in gicols:
                conn.execute(f"ALTER TABLE group_image ADD COLUMN {col} {typ}")

    # 出席名单记来源：曲目并集带进来的（setlist）/ 手加的（manual）。
    # 有曲目的老环节里，凡是能在曲目演唱者中找到的人，都算并集带出来的，
    # 其余（客串、临时支援）留作 manual，写曲目时不会被清掉。
    tcols = {r[1] for r in conn.execute("PRAGMA table_info(attendance)")}
    if tcols and "source" not in tcols:
        conn.execute("ALTER TABLE attendance ADD COLUMN source TEXT")
        conn.execute("""UPDATE attendance SET source='setlist'
                        WHERE member_id IN (
                          SELECT sm.member_id FROM setlist s
                          JOIN setlist_member sm ON sm.setlist_id = s.id
                          WHERE s.appearance_id = attendance.appearance_id)""")

    # 应援色挂在任期上（同一人在不同团颜色可不同）；老数据从 member.color 迁过来
    mbcols = {r[1] for r in conn.execute("PRAGMA table_info(membership)")}
    if mbcols and "color" not in mbcols:
        conn.execute("ALTER TABLE membership ADD COLUMN color TEXT")
        conn.execute("""UPDATE membership SET color = (
                            SELECT color FROM member WHERE member.id = membership.member_id)
                        WHERE color IS NULL""")

    # appearance 要能装「不属于任何团体」的特别演出：group_id 放开 NOT NULL
    acols = {r[1]: r for r in conn.execute("PRAGMA table_info(appearance)")}
    if acols and ("is_special" not in acols or acols["group_id"][3]):
        conn.executescript("""
            CREATE TABLE appearance_new (
              id         INTEGER PRIMARY KEY AUTOINCREMENT,
              event_id   INTEGER NOT NULL REFERENCES event(id) ON DELETE CASCADE,
              group_id   INTEGER REFERENCES idol_group(id) ON DELETE CASCADE,
              costume_id INTEGER REFERENCES costume(id) ON DELETE SET NULL,
              order_no   INTEGER,
              slot_time  TEXT,
              note       TEXT,
              label      TEXT,
              is_special INTEGER NOT NULL DEFAULT 0,
              UNIQUE (event_id, group_id)
            );
            INSERT INTO appearance_new (id, event_id, group_id, costume_id, order_no, slot_time, note)
              SELECT id, event_id, group_id, costume_id, order_no, slot_time, note FROM appearance;
            DROP TABLE appearance;
            ALTER TABLE appearance_new RENAME TO appearance;
            CREATE INDEX IF NOT EXISTS idx_appearance_group ON appearance(group_id);
        """)
        conn.commit()

    # 参演类型：团体 / 个人 / 特别演出。个人上拼盘（如单人偶像）以前会被当成团体
    acols2 = {r[1] for r in conn.execute("PRAGMA table_info(appearance)")}
    if acols2 and "kind" not in acols2:
        conn.execute("ALTER TABLE appearance ADD COLUMN kind TEXT NOT NULL DEFAULT 'group'")
        conn.execute("UPDATE appearance SET kind='special' WHERE is_special=1")
        conn.commit()

    # 特别演出细分：生日SP / 毕业SP / 披露SP / 其他SP，可复选，存逗号分隔
    if acols2 and "sp_tags" not in acols2:
        conn.execute("ALTER TABLE appearance ADD COLUMN sp_tags TEXT")
        # 只在补列的这一次按名称猜一遍；以后用户清空标签不会被重新填回来
        for aid, lab in conn.execute(
                "SELECT id, COALESCE(label,'') FROM appearance WHERE kind='special'").fetchall():
            tags = guess_sp_tags(lab)
            if tags:
                conn.execute("UPDATE appearance SET sp_tags=? WHERE id=?", (tags, aid))
        conn.commit()

    # 个人参演挂到偶像上：solo 以前只有一个名字，成员表里查不到这个人
    acols3 = {r[1] for r in conn.execute("PRAGMA table_info(appearance)")}
    if acols3 and "member_id" not in acols3:
        conn.execute("ALTER TABLE appearance ADD COLUMN member_id INTEGER "
                     "REFERENCES member(id) ON DELETE SET NULL")
        conn.commit()
        # 已有的 solo 参演按名字对号：对不上就建一个无团体成员（个人偶像本来就不属于任何团）
        for aid, lab in conn.execute(
                "SELECT id, COALESCE(label,'') FROM appearance WHERE kind='solo'").fetchall():
            lab = (lab or "").strip()
            if not lab:
                continue
            mid = _solo_member(conn, lab)
            if mid:
                conn.execute("UPDATE appearance SET member_id=? WHERE id=?", (mid, aid))
        conn.commit()

    # 里程碑涉及的人：个人初披露 / 个人毕业挂在团体环节上时，appearance.member_id
    # 已经被 solo 占着（谁在唱），不能再借来记「毕业的是谁」。
    # 一次可能涉及好几位（两人同时毕业、整团初披露），所以用关联表而不是单列；
    # 老库的 ms_member_id 单值迁进来之后清空，避免两处真相。
    conn.execute("""CREATE TABLE IF NOT EXISTS appearance_ms_member (
                      appearance_id INTEGER NOT NULL REFERENCES appearance(id) ON DELETE CASCADE,
                      member_id INTEGER NOT NULL REFERENCES member(id) ON DELETE CASCADE,
                      PRIMARY KEY (appearance_id, member_id))""")
    conn.commit()
    if "ms_member_id" in {r[1] for r in conn.execute("PRAGMA table_info(appearance)")}:
        for aid, mid in conn.execute(
                "SELECT id, ms_member_id FROM appearance WHERE ms_member_id IS NOT NULL").fetchall():
            conn.execute("INSERT OR IGNORE INTO appearance_ms_member (appearance_id, member_id) VALUES (?,?)",
                         (aid, mid))
        conn.execute("UPDATE appearance SET ms_member_id=NULL WHERE ms_member_id IS NOT NULL")
        conn.commit()

    # 人工调过顺序的场次：读接口就照库里的 order_no 显示，不再被时间排序覆盖
    if "order_locked" not in {r[1] for r in conn.execute("PRAGMA table_info(event)")}:
        conn.execute("ALTER TABLE event ADD COLUMN order_locked INTEGER NOT NULL DEFAULT 0")

    # 卡片展开 / 收起：NULL 按有没有内容自动判断，0 强制展开，1 强制收起
    if "collapsed" not in {r[1] for r in conn.execute("PRAGMA table_info(appearance)")}:
        conn.execute("ALTER TABLE appearance ADD COLUMN collapsed INTEGER")
        conn.commit()

    # 任期从「一行一个状态」改成轨迹：一行 = 一段身份。老库按 member.status 回填一次，
    # 之后 member.status 只作展示缓存，进出出席名单、场次归属都以 membership.phase 为准
    mbcols2 = {r[1] for r in conn.execute("PRAGMA table_info(membership)")}
    if mbcols2 and "phase" not in mbcols2:
        conn.execute("ALTER TABLE membership ADD COLUMN phase TEXT NOT NULL DEFAULT 'active'")
        conn.execute("""UPDATE membership SET phase = COALESCE((
                            SELECT CASE WHEN m.status IN ('trainee','hiatus','graduated') THEN m.status
                                        ELSE 'active' END
                            FROM member m WHERE m.id = membership.member_id), 'active')""")
        conn.commit()
    conn.execute("CREATE INDEX IF NOT EXISTS idx_membership_member ON membership(member_id)")

    # 歌曲库：曲名之外还要记罗马音 / 译名 / 原唱（本站团体用 group_id，外来团记文本）
    scols = {r[1] for r in conn.execute("PRAGMA table_info(song)")}
    for col in ("romaji", "name_cn", "singer", "singer_romaji"):
        if scols and col not in scols:
            conn.execute(f"ALTER TABLE song ADD COLUMN {col} TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_song_title ON song(title)")
    conn.commit()


def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
    finally:
        conn.close()


def rows(conn, sql: str, args=()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def one(conn, sql: str, args=()) -> dict | None:
    r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None


def insert(conn, table: str, data: dict, allowed: tuple) -> int:
    cols = [c for c in allowed if c in data and data[c] is not None]
    if not cols:
        raise HTTPException(400, "没有可写入的字段")
    sql = f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})"
    cur = conn.execute(sql, [data[c] for c in cols])
    conn.commit()
    return cur.lastrowid


def update(conn, table: str, rid: int, data: dict, allowed: tuple) -> None:
    cols = [c for c in allowed if c in data]
    if cols:
        sets = ",".join(f"{c}=?" for c in cols)
        conn.execute(f"UPDATE {table} SET {sets} WHERE id=?", [data[c] for c in cols] + [rid])
        conn.commit()


def require(conn, table: str, rid: int, label: str) -> dict:
    rec = one(conn, f"SELECT * FROM {table} WHERE id=?", (rid,))
    if not rec:
        raise HTTPException(404, f"{label}不存在")
    return rec


def ensure_venue(conn, venue_id, venue_name) -> int | None:
    if venue_id:
        return venue_id
    name = (venue_name or "").strip()
    if not name:
        return None
    hit = one(conn, "SELECT id FROM venue WHERE name=?", (name,))
    if hit:
        return hit["id"]
    cur = conn.execute("INSERT INTO venue (name) VALUES (?)", (name,))
    conn.commit()
    return cur.lastrowid


app = FastAPI(title="偶活日历")


@app.get("/api/bootstrap")
def bootstrap(conn=Depends(get_db)):
    groups = rows(conn, "SELECT * FROM idol_group ORDER BY status, name")
    members = rows(conn, "SELECT * FROM member ORDER BY status, name")
    memberships = rows(conn, "SELECT * FROM membership ORDER BY id")
    pend = {r["group_id"]: r["n"] for r in rows(conn, """SELECT group_id, COUNT(*) AS n
        FROM sync_draft WHERE status='pending' AND group_id IS NOT NULL GROUP BY group_id""")}
    for g in groups:
        g["members"] = [m for m in members if any(
            x["group_id"] == g["id"] and x["member_id"] == m["id"] for x in memberships)]
        g["pending"] = pend.get(g["id"], 0)
    return {
        "groups": groups,
        "members": members,
        "memberships": memberships,
        "venues": rows(conn, "SELECT * FROM venue ORDER BY name"),
        "songs": rows(conn, """SELECT s.*, (SELECT COUNT(*) FROM setlist x WHERE x.song_id = s.id) AS play_count
                               FROM song s ORDER BY s.title"""),
        "costumes": rows(conn, "SELECT * FROM costume ORDER BY group_id, debut_on"),
        "sources": rows(conn, "SELECT * FROM source_account"),
        "pending": one(conn, "SELECT COUNT(*) AS n FROM sync_draft WHERE status='pending'"),
    }


@app.get("/api/calendar")
def calendar(start: str, end: str, group_id: int | None = None, conn=Depends(get_db)):
    sql = """SELECT e.*, v.name AS venue FROM event e
             LEFT JOIN venue v ON v.id = e.venue_id
             WHERE e.date BETWEEN ? AND ?"""
    args: list = [start, end]
    if group_id:
        sql += " AND EXISTS (SELECT 1 FROM appearance a WHERE a.event_id=e.id AND a.group_id=?)"
        args.append(group_id)
    sql += " ORDER BY e.date, COALESCE(e.open_time,'99:99'), e.id"
    events = rows(conn, sql, args)
    if not events:
        return []
    marks = ",".join("?" * len(events))
    acts = rows(conn, f"""SELECT a.event_id, g.id, g.name, g.color FROM appearance a
                          JOIN idol_group g ON g.id = a.group_id
                          WHERE a.event_id IN ({marks})
                          ORDER BY COALESCE(a.order_no, 999), a.id""",
                [e["id"] for e in events])
    for e in events:
        e["groups"] = [{"id": a["id"], "name": a["name"], "color": a["color"]}
                       for a in acts if a["event_id"] == e["id"]]
    return events


@app.get("/api/events/{event_id}")
def event_detail(event_id: int, conn=Depends(get_db)):
    ev = require(conn, "event", event_id, "演出")
    ev["venue"] = one(conn, "SELECT * FROM venue WHERE id=?", (ev["venue_id"],)) if ev["venue_id"] else None
    acts = rows(conn, """SELECT a.*, COALESCE(g.name, a.label) AS group_name, g.color AS group_color,
                                c.name AS costume_name, mb.name AS idol_name
                         FROM appearance a
                         LEFT JOIN idol_group g ON g.id = a.group_id
                         LEFT JOIN costume c ON c.id = a.costume_id
                         LEFT JOIN member mb ON mb.id = a.member_id
                         WHERE a.event_id = ?
                         ORDER BY COALESCE(a.order_no, 999), a.id""", (event_id,))
    for a in acts:
        a["kind"] = act_kind(a)
        a["sp_tags"] = act_tags(a)
        a["ms_members"] = rows(conn, """SELECT m.id, m.name FROM appearance_ms_member x
                                        JOIN member m ON m.id = x.member_id
                                        WHERE x.appearance_id = ? ORDER BY m.name""", (a["id"],))
        a["ms_member_ids"] = [m["id"] for m in a["ms_members"]]
        # 行标题的悬停提示只用到拼好的名字，一个人时就是那个人
        a["ms_member_name"] = "、".join(m["name"] for m in a["ms_members"])
        a["attendance"] = rows(conn, """SELECT t.member_id, t.status, t.reason, m.name
                                        FROM attendance t JOIN member m ON m.id = t.member_id
                                        WHERE t.appearance_id = ? ORDER BY t.status, m.name""", (a["id"],))
        a["setlist"] = rows(conn, """SELECT s.id, s.order_no, s.song_id, s.note, so.title,
                                            so.name_cn, so.singer, so.group_id
                                     FROM setlist s JOIN song so ON so.id = s.song_id
                                     WHERE s.appearance_id = ? ORDER BY s.order_no""", (a["id"],))
        for it in a["setlist"]:
            # 演唱成员限本场出席名单：名单里没有的人不该出现在曲目上
            it["members"] = rows(conn, """SELECT sm.member_id, m.name
                                          FROM setlist_member sm JOIN member m ON m.id = sm.member_id
                                          WHERE sm.setlist_id = ? ORDER BY m.name""", (it["id"],))
        a["photos"] = rows(conn, """SELECT p.id, p.path, p.member_id, m.name AS member_name
                                    FROM costume_photo p LEFT JOIN member m ON m.id = p.member_id
                                    WHERE p.costume_id = ? ORDER BY p.id""", (a["costume_id"],)) if a["costume_id"] else []
    ev["appearances"] = _time_ordered(acts, bool(ev.get("order_locked")))
    ev["posters"] = [p for p in rows(conn, "SELECT id, path, kind FROM event_poster WHERE event_id=? ORDER BY id",
                                     (event_id,)) if (POSTER_DIR / p["path"]).exists()]
    ev["tickets"] = rows(conn, "SELECT label, price, currency FROM event_ticket WHERE event_id=? ORDER BY order_no, id",
                         (event_id,))
    ev["source"] = one(conn, "SELECT mblogid, mid, uid, screen_name, posted_at FROM source_post WHERE id=?",
                       (ev["source_post_id"],)) if ev.get("source_post_id") else None
    return ev


@app.post("/api/events")
def create_event(payload: dict = Body(...), conn=Depends(get_db)):
    if not payload.get("date") or not payload.get("title"):
        raise HTTPException(400, "日期与标题必填")
    data = {k: payload.get(k) for k in EVENT_FIELDS}
    data["venue_id"] = ensure_venue(conn, payload.get("venue_id"), payload.get("venue_name"))
    event_id = insert(conn, "event", data, EVENT_FIELDS)
    if "tickets" in payload:
        _set_tickets(conn, event_id, payload.get("tickets"))
    for order, gid in enumerate(payload.get("group_ids") or [], start=1):
        add_appearance(conn, event_id, int(gid), order)
    return event_detail(event_id, conn)


@app.put("/api/events/{event_id}")
def update_event(event_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    require(conn, "event", event_id, "演出")
    data = {k: payload.get(k) for k in EVENT_FIELDS if k in payload}
    if "venue_name" in payload or "venue_id" in payload:
        data["venue_id"] = ensure_venue(conn, payload.get("venue_id"), payload.get("venue_name"))
    update(conn, "event", event_id, data, EVENT_FIELDS)
    if "tickets" in payload:
        _set_tickets(conn, event_id, payload.get("tickets"))
    if "group_ids" in payload:
        wanted = [int(g) for g in payload["group_ids"]]
        current = rows(conn, "SELECT id, group_id FROM appearance WHERE event_id=?", (event_id,))
        for row in current:
            if row["group_id"] not in wanted:
                conn.execute("DELETE FROM appearance WHERE id=?", (row["id"],))
        keep = {r["group_id"] for r in current}
        for order, gid in enumerate(wanted, start=1):
            if gid not in keep:
                add_appearance(conn, event_id, gid, order)
        for order, gid in enumerate(wanted, start=1):
            conn.execute("UPDATE appearance SET order_no=? WHERE event_id=? AND group_id=?",
                         (order, event_id, gid))
        conn.commit()
    return event_detail(event_id, conn)


@app.delete("/api/events/{event_id}")
def delete_event(event_id: int, conn=Depends(get_db)):
    require(conn, "event", event_id, "演出")
    conn.execute("DELETE FROM event WHERE id=?", (event_id,))
    conn.commit()
    return {"ok": True}


def _set_tickets(conn, event_id: int, tickets) -> None:
    """整组替换票价。price=0 表示无料；没数字的票档按 0 记，避免空串乱排序。"""
    conn.execute("DELETE FROM event_ticket WHERE event_id=?", (event_id,))
    for i, t in enumerate(tickets or [], start=1):
        if not isinstance(t, dict):
            continue
        label = str(t.get("label") or "").strip()[:30]
        price = re.sub(r"[^\d.]", "", str(t.get("price") if t.get("price") is not None else ""))
        if not price:
            continue        # 没价格的档不记，避免落成 ¥0 被当成无料
        conn.execute("""INSERT INTO event_ticket (event_id, label, price, currency, order_no)
                        VALUES (?,?,?,?,?)""", (event_id, label, price, "CNY", i))
    conn.commit()


def add_appearance(conn, event_id: int, group_id: int, order_no: int) -> int:
    exists = one(conn, "SELECT id FROM appearance WHERE event_id=? AND group_id=?", (event_id, group_id))
    if exists:
        return exists["id"]
    cur = conn.execute("INSERT INTO appearance (event_id, group_id, order_no) VALUES (?,?,?)",
                       (event_id, group_id, order_no))
    aid = cur.lastrowid
    ev = one(conn, "SELECT date FROM event WHERE id=?", (event_id,))
    conn.commit()
    fill_attendance(conn, aid, group_id, ev["date"])
    return aid


def fill_attendance(conn, appearance_id: int, group_id: int, on_date: str, only_missing=True) -> dict:
    """按当天在任成员生成出席记录，默认 present。only_missing=False 时清空重建。
    返回 {"roster": 当天在职人数, "added": 本次补进名单的人数}。"""
    if not only_missing:
        conn.execute("DELETE FROM attendance WHERE appearance_id=?", (appearance_id,))
    # 暂休 / 已毕业的不自动算出席（暂休会回来，所以任期不结束，手动勾选即可）
    # 离团当天仍算在团：一般是最后一场演出结束后才毕业，那场得把人算进去
    # 判据看任期这一段的 phase，不看 member.status（那是全局单值，兼任两团时说不清）
    roster = rows(conn, """SELECT m.id FROM membership mb JOIN member m ON m.id = mb.member_id
                           WHERE mb.group_id = ?
                             AND (mb.joined_on IS NULL OR mb.joined_on <= ?)
                             AND (mb.left_on IS NULL OR mb.left_on >= ?)
                             AND COALESCE(mb.phase, 'active') IN ('active', 'trainee')
                           GROUP BY m.id""", (group_id, on_date, on_date))
    have = {r["member_id"] for r in rows(conn,
                                         "SELECT member_id FROM attendance WHERE appearance_id=?",
                                         (appearance_id,))}
    added = 0
    for r in roster:
        if r["id"] not in have:
            conn.execute("INSERT INTO attendance (appearance_id, member_id, status) VALUES (?,?,'present')",
                         (appearance_id, r["id"]))
            added += 1
    conn.commit()
    return {"roster": len(roster), "added": added}


@app.post("/api/events/{event_id}/appearances")
def create_appearance(event_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    ev = require(conn, "event", event_id, "演出")
    kind = (payload.get("kind") or "").strip()
    if payload.get("is_special"):
        kind = "special"
    if kind in ("solo", "special"):
        label = (payload.get("label") or "").strip()
        want_mid = int(payload.get("member_id") or 0) if kind == "solo" else 0
        # 直接指定偶像库里的成员时，名字用成员名兜底，不用让人再手打一遍
        if not label and want_mid:
            m = one(conn, "SELECT name FROM member WHERE id=?", (want_mid,))
            label = (m["name"] if m else "") or ""
        if not label:
            raise HTTPException(400, "个人 / 特别演出需要有名称")
        if want_mid and one(conn, "SELECT id FROM appearance WHERE event_id=? AND kind='solo' AND member_id=?",
                            (event_id, want_mid)):
            raise HTTPException(400, "这位已经是本场的个人演出了")
        order = payload.get("order_no") or (len(rows(conn, "SELECT id FROM appearance WHERE event_id=?", (event_id,))) + 1)
        # 标签不再只属于特别演出：建一条团体环节时也可以直接带上「团体初披露场」
        tags = norm_sp_tags(payload.get("sp_tags"))
        # 个人要挂到偶像上，否则偶像页看不到这个人；指定了 member_id 就不再按名字去猜
        mid = (want_mid if want_mid and one(conn, "SELECT id FROM member WHERE id=?", (want_mid,)) else None) \
            if kind == "solo" else None
        if kind == "solo" and not mid:
            mid = _solo_member(conn, label)
        conn.execute("""INSERT INTO appearance (event_id, group_id, member_id, label, kind, is_special, order_no, slot_time, sp_tags)
                        VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?)""",
                     (event_id, mid, label, kind, 1 if kind == "special" else 0, order,
                      (payload.get("slot_time") or "").strip() or None, tags))
        conn.commit()
        if (payload.get("slot_time") or "").strip():
            _sort_by_time(conn, event_id)
        return event_detail(event_id, conn)
    gid = int(payload.get("group_id") or 0)
    if not gid:
        raise HTTPException(400, "缺少团体")
    order = payload.get("order_no") or (len(rows(conn, "SELECT id FROM appearance WHERE event_id=?", (event_id,))) + 1)
    aid = add_appearance(conn, event_id, gid, order)
    return event_detail(event_id, conn)


@app.patch("/api/appearances/{appearance_id}")
def patch_appearance(appearance_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    a = require(conn, "appearance", appearance_id, "参演记录")
    if {"kind", "label", "group_id", "sp_tags", "ms_member_ids", "ms_member_id"} & set(payload):
        kind = (payload.get("kind") or act_kind(a)).strip()
        if kind not in APPEARANCE_KINDS:
            raise HTTPException(400, "参演类型只能是 团体 / 个人 / 特别演出")
        label = ((payload["label"] if "label" in payload else a.get("label")) or "").strip()
        gid = payload.get("group_id", a.get("group_id"))
        if kind == "group":
            gid = int(gid or 0)
            if not one(conn, "SELECT id FROM idol_group WHERE id=?", (gid,)):
                raise HTTPException(400, "改成团体参演前先选一个团体")
            dup = one(conn, "SELECT id FROM appearance WHERE event_id=? AND group_id=? AND id<>?",
                      (a["event_id"], gid, appearance_id))
            if dup:
                raise HTTPException(400, "这场里已经有这个团体了，不用再加一条")
        else:
            if not label:
                raise HTTPException(400, "个人 / 特别演出需要有名称")
            gid = None
        was_group = act_kind(a) == "group"
        # 标签对三种类型都成立：团体首演 / 解散前最后一场挂在普通团体环节上，
        # 个人初披露也可能是拼盘里的一段（不是 SP）。切类型时只丢掉不再适用的那一组。
        raw = payload["sp_tags"] if "sp_tags" in payload else a.get("sp_tags")
        kept = act_tags({"sp_tags": raw})
        if kind != "special":
            kept = [t for t in kept if t not in SP_TAGS]
        if kind != "group":
            kept = [t for t in kept if not t.startswith("group_")]
        tags = norm_sp_tags(kept)
        # 个人里程碑要指名是谁（可多选）；没勾个人类标签就把人一起清掉，不留悬空的关联
        ms_ids = []
        if any(t in PERSON_MS_TAGS for t in kept):
            raw = payload.get("ms_member_ids")
            if raw is None and "ms_member_id" in payload:
                raw = payload["ms_member_id"]        # 老调用方的单值也认
            if raw is None:
                # 这次没带人（比如只改了时段），沿用库里已有的
                raw = [r["member_id"] for r in rows(
                    conn, "SELECT member_id FROM appearance_ms_member WHERE appearance_id=?", (appearance_id,))]
            if isinstance(raw, (int, str)):
                raw = [raw]
            for x in raw or []:
                try:
                    row_mid = int(x)
                except (TypeError, ValueError):
                    continue
                if row_mid and row_mid not in ms_ids and one(conn, "SELECT id FROM member WHERE id=?", (row_mid,)):
                    ms_ids.append(row_mid)
        # 个人参演要挂到偶像上（名字没变就沿用原关联，改名后重新对号）
        mid = None
        if kind == "solo":
            mid = a.get("member_id")
            if not mid or (label and _norm_name(label) != _norm_name(a.get("label") or "")):
                mid = _solo_member(conn, label)
        conn.execute("""UPDATE appearance SET kind=?, group_id=?, member_id=?, label=?, is_special=?, sp_tags=? WHERE id=?""",
                     (kind, gid, mid, None if kind == "group" else label,
                      1 if kind == "special" else 0, tags, appearance_id))
        conn.execute("DELETE FROM appearance_ms_member WHERE appearance_id=?", (appearance_id,))
        for row_mid in ms_ids:
            conn.execute("INSERT OR IGNORE INTO appearance_ms_member (appearance_id, member_id) VALUES (?,?)",
                         (appearance_id, row_mid))
        if was_group and kind != "group":
            # 出席名单、曲目、服装都是按团体记的，换成个人 / SP 之后没有意义，一并清掉
            conn.execute("DELETE FROM attendance WHERE appearance_id=?", (appearance_id,))
            conn.execute("DELETE FROM setlist WHERE appearance_id=?", (appearance_id,))
            conn.execute("UPDATE appearance SET costume_id=NULL WHERE id=?", (appearance_id,))
        conn.commit()
    update(conn, "appearance", appearance_id, payload, APPEARANCE_FIELDS)
    if "slot_time" in payload:
        # 改了时段就以时间为准，否则手动填完时间顺序还是旧的
        _sort_by_time(conn, a["event_id"])
    return event_detail(a["event_id"], conn)


@app.delete("/api/appearances/{appearance_id}")
def delete_appearance(appearance_id: int, conn=Depends(get_db)):
    require(conn, "appearance", appearance_id, "参演记录")
    conn.execute("DELETE FROM appearance WHERE id=?", (appearance_id,))
    conn.commit()
    return {"ok": True}


@app.put("/api/appearances/{appearance_id}/attendance")
def put_attendance(appearance_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    require(conn, "appearance", appearance_id, "参演记录")
    items = payload.get("items") or []
    # 来源不归前端管：原来怎么来的就还是怎么来的（曲目并集 / 手加），
    # 否则前端每存一次名单，手加的人就会被下一次写曲目清掉
    old = {r["member_id"]: (r["source"] or "manual") for r in rows(
        conn, "SELECT member_id, source FROM attendance WHERE appearance_id=?", (appearance_id,))}
    conn.execute("DELETE FROM attendance WHERE appearance_id=?", (appearance_id,))
    for it in items:
        mid = int(it["member_id"])
        conn.execute("INSERT INTO attendance (appearance_id, member_id, status, reason, source) "
                     "VALUES (?,?,?,?,?)",
                     (appearance_id, mid, it.get("status") or "present", it.get("reason"),
                      it.get("source") or old.get(mid) or "manual"))
    conn.commit()
    return {"ok": True, "count": len(items)}


@app.post("/api/appearances/{appearance_id}/attendance/members")
def add_attendance_member(appearance_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    """从偶像库挑人加进本场出席名单（拼盘里的外团 / 客串成员靠这个补）。"""
    a = require(conn, "appearance", appearance_id, "参演记录")
    mid = int(payload.get("member_id") or 0)
    if not mid:
        raise HTTPException(400, "缺少成员")
    require(conn, "member", mid, "偶像")
    conn.execute("""INSERT OR IGNORE INTO attendance (appearance_id, member_id, status, reason, source)
                    VALUES (?, ?, 'present', NULL, 'manual')""", (appearance_id, mid))
    conn.commit()
    return event_detail(a["event_id"], conn)


@app.post("/api/appearances/{appearance_id}/attendance/sync")
def sync_attendance(appearance_id: int, conn=Depends(get_db)):
    a = require(conn, "appearance", appearance_id, "参演记录")
    ev = one(conn, "SELECT date FROM event WHERE id=?", (a["event_id"],))
    filled = fill_attendance(conn, appearance_id, a["group_id"], ev["date"])
    return {"ok": True, "roster": filled["roster"], "added": filled["added"]}


def sync_attendance_from_setlist(conn, appearance_id: int) -> int:
    """环节的演出人员 = 各首歌演唱成员的并集（手加的人保留）。

    - 团体 / 个人 / 特别演出一个口径：曲目上勾了谁，谁就进名单。
    - 手工加的人（source='manual'）不受影响，曲目里没有也不会被踢掉，
      这样「外团客串」「临时支援」这类没唱到歌的人也能留在名单上。
    - 一首歌都没填人时不动名单（刚加歌还没来得及选人，不该把整张名单抹掉）。
    - 已存在的行只改来源、不覆盖 present/absent（手动标过的缺席要留着）。
    - 返回值 = 重算后的并集人数，-1 表示本次没有重算。
    """
    if not one(conn, "SELECT COUNT(*) AS n FROM setlist WHERE appearance_id=?", (appearance_id,))["n"]:
        return -1
    want = {r["member_id"] for r in rows(conn, """
        SELECT DISTINCT sm.member_id FROM setlist s
        JOIN setlist_member sm ON sm.setlist_id = s.id
        WHERE s.appearance_id = ?""", (appearance_id,))}
    if not want:
        return -1
    have = {r["member_id"]: r for r in rows(conn,
            "SELECT member_id, status, source FROM attendance WHERE appearance_id=?", (appearance_id,))}
    for mid, r in have.items():
        if mid in want:
            continue
        # 曲目里已经没有他了：并集带出来的拿走，手加的留着
        if (r["source"] or "manual") == "setlist":
            conn.execute("DELETE FROM attendance WHERE appearance_id=? AND member_id=?",
                         (appearance_id, mid))
    for mid in want:
        if mid in have:
            conn.execute("UPDATE attendance SET source='setlist' "
                         "WHERE appearance_id=? AND member_id=?", (appearance_id, mid))
        else:
            conn.execute("INSERT OR IGNORE INTO attendance (appearance_id, member_id, status, source) "
                         "VALUES (?,?,'present','setlist')", (appearance_id, mid))
    conn.commit()
    return len(want)


@app.put("/api/appearances/{appearance_id}/setlist")
def put_setlist(appearance_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    require(conn, "appearance", appearance_id, "参演记录")
    items = payload.get("items") or []
    conn.execute("DELETE FROM setlist_member WHERE setlist_id IN "
                 "(SELECT id FROM setlist WHERE appearance_id=?)", (appearance_id,))
    conn.execute("DELETE FROM setlist WHERE appearance_id=?", (appearance_id,))
    for i, it in enumerate(items, start=1):
        cur = conn.execute("INSERT INTO setlist (appearance_id, order_no, song_id, note) VALUES (?,?,?,?)",
                           (appearance_id, i, int(it["song_id"]), it.get("note")))
        for mid in it.get("member_ids") or []:
            conn.execute("INSERT OR IGNORE INTO setlist_member (setlist_id, member_id) VALUES (?,?)",
                         (cur.lastrowid, int(mid)))
    conn.commit()
    roster = sync_attendance_from_setlist(conn, appearance_id)
    return {"ok": True, "count": len(items), "roster": roster}


@app.post("/api/songs")
def create_song(payload: dict = Body(...), conn=Depends(get_db)):
    if not payload.get("title"):
        raise HTTPException(400, "曲名必填")
    gid = payload.get("group_id")
    singer = (payload.get("singer") or "").strip()
    # 同一首歌别重复建：同团体按 group_id 比，外来团按原唱名比
    hit = one(conn, """SELECT * FROM song WHERE title = ?
                         AND COALESCE(group_id, 0) = COALESCE(?, 0)
                         AND COALESCE(TRIM(singer), '') = ?""",
              (payload["title"].strip(), gid, singer))
    if hit:
        return hit
    sid = insert(conn, "song", payload, SONG_FIELDS)
    return require(conn, "song", sid, "曲目")


@app.patch("/api/songs/{song_id}")
def patch_song(song_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    require(conn, "song", song_id, "曲目")
    update(conn, "song", song_id, payload, SONG_FIELDS)
    return {"ok": True}


@app.delete("/api/songs/{song_id}")
def delete_song(song_id: int, conn=Depends(get_db)):
    require(conn, "song", song_id, "曲目")
    conn.execute("DELETE FROM song WHERE id=?", (song_id,))
    conn.commit()
    return {"ok": True}


@app.post("/api/groups")
def create_group(payload: dict = Body(...), conn=Depends(get_db)):
    if not payload.get("name"):
        raise HTTPException(400, "团体名必填")
    gid = insert(conn, "idol_group", payload, GROUP_FIELDS)
    return require(conn, "idol_group", gid, "团体")


@app.patch("/api/groups/{group_id}")
def patch_group(group_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    require(conn, "idol_group", group_id, "团体")
    update(conn, "idol_group", group_id, payload, GROUP_FIELDS)
    return {"ok": True}


@app.delete("/api/groups/{group_id}")
def delete_group(group_id: int, conn=Depends(get_db)):
    """删团体。成员本身保留，只是解除任期；曲目、服装、参演记录跟着删。

    appearance / membership / song / costume 靠外键级联（连接时开了 foreign_keys），
    但照片文件不会自己消失，所以先把路径捞出来，删完再清盘。
    """
    require(conn, "idol_group", group_id, "团体")
    photos = [r["path"] for r in
              rows(conn, """SELECT p.path FROM costume_photo p JOIN costume c ON c.id = p.costume_id
                            WHERE c.group_id = ?""", (group_id,))]
    # 团体图片（团徽 / 公式照 / 其它）也要连文件一起清（原图 + 缩略图）
    gi = rows(conn, "SELECT path, thumb FROM group_image WHERE group_id=?", (group_id,))
    photos += [r["path"] for r in gi] + [r["thumb"] for r in gi if r["thumb"]]
    counts = one(conn, """SELECT
            (SELECT COUNT(*) FROM appearance WHERE group_id = ?) AS appearances,
            (SELECT COUNT(*) FROM membership WHERE group_id = ?) AS memberships,
            (SELECT COUNT(*) FROM song WHERE group_id = ?)       AS songs,
            (SELECT COUNT(*) FROM costume WHERE group_id = ?)    AS costumes,
            (SELECT COUNT(*) FROM costume_photo p JOIN costume c ON c.id = p.costume_id
              WHERE c.group_id = ?)                              AS photos""", (group_id,) * 5)

    # 这个团还没确认的同步草稿一并作废，否则队列里会留下指向空团的条目
    conn.execute("UPDATE sync_draft SET status='ignored' WHERE status='pending' AND group_id=?",
                 (group_id,))
    conn.execute("DELETE FROM idol_group WHERE id=?", (group_id,))
    conn.commit()

    removed = 0
    for name in photos:
        try:
            (PHOTO_DIR / name).unlink()
            removed += 1
        except OSError:
            pass
    return {"ok": True, "deleted": counts, "files_removed": removed}


@app.post("/api/members")
def create_member(payload: dict = Body(...), conn=Depends(get_db)):
    if not payload.get("name"):
        raise HTTPException(400, "成员名必填")
    mid = insert(conn, "member", payload, MEMBER_FIELDS)
    return require(conn, "member", mid, "成员")


@app.patch("/api/members/{member_id}")
def patch_member(member_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    require(conn, "member", member_id, "成员")
    if "like_level" in payload:
        # 0 = 取消标记，1–5 = 星数；超出范围直接夹紧，别让脏数据进库
        try:
            lv = int(payload["like_level"] or 0)
        except (TypeError, ValueError):
            raise HTTPException(400, "星级要填 0–5 的数字")
        payload["like_level"] = max(0, min(5, lv))
    update(conn, "member", member_id, payload, MEMBER_FIELDS)
    return {"ok": True}


@app.post("/api/memberships")
def create_membership(payload: dict = Body(...), conn=Depends(get_db)):
    gid, mid = int(payload.get("group_id") or 0), int(payload.get("member_id") or 0)
    if not gid or not mid:
        raise HTTPException(400, "团体与成员必填")
    # 只有「这段任期还没结束」才算重复；已结束的段允许再开一段（退团后回归、转正、暂休后恢复）
    hit = one(conn, "SELECT id FROM membership WHERE group_id=? AND member_id=? AND left_on IS NULL",
              (gid, mid))
    if hit:
        return {"id": hit["id"]}
    phase = payload.get("phase") or "active"
    if phase not in MEMBERSHIP_PHASES:
        raise HTTPException(400, "phase 只能是 " + " / ".join(MEMBERSHIP_PHASES))
    cur = conn.execute("INSERT INTO membership (group_id, member_id, role, joined_on, left_on, phase) "
                       "VALUES (?,?,?,?,?,?)",
                       (gid, mid, payload.get("role"), payload.get("joined_on"),
                        payload.get("left_on"), phase))
    conn.commit()
    return {"id": cur.lastrowid}


@app.patch("/api/memberships/{membership_id}")
def patch_membership(membership_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    require(conn, "membership", membership_id, "任期")
    if "phase" in payload and payload["phase"] not in MEMBERSHIP_PHASES:
        raise HTTPException(400, "phase 只能是 " + " / ".join(MEMBERSHIP_PHASES))
    update(conn, "membership", membership_id, payload,
           ("role", "joined_on", "left_on", "phase", "color"))
    return {"ok": True}


@app.delete("/api/memberships/{membership_id}")
def delete_membership(membership_id: int, conn=Depends(get_db)):
    conn.execute("DELETE FROM membership WHERE id=?", (membership_id,))
    conn.commit()
    return {"ok": True}


# ---------------- 偶像页 ----------------

def _idol_shows(conn, member_id: int, ships: list[dict]) -> list[dict]:
    """成员的演出场次：所属团体的参演（落在任期窗口内）+ 以个人身份上的拼盘。

    多团兼任时同一场只算一次；毕业 / 暂休的任期结束后的场次不记到个人头上。
    """
    got: list[dict] = rows(conn, """
        SELECT e.id, e.date, e.title, e.open_time, e.start_time,
               COALESCE(v.name,'') AS venue, NULL AS group_id,
               '个人' AS group_name, NULL AS group_color
        FROM appearance a
        JOIN event e ON e.id = a.event_id
        LEFT JOIN venue v ON v.id = e.venue_id
        WHERE a.member_id = ? AND a.kind = 'solo'
        ORDER BY e.date DESC, COALESCE(e.open_time,'99:99'), e.id""", (member_id,))
    windows = [(s["group_id"], s["joined_on"], s["left_on"]) for s in ships
               # 暂休那一段的窗口不算：任期没结束，但人不在台上
               if (s.get("phase") or "active") != "hiatus"]
    if windows:
        marks = ",".join("?" * len(windows))
        got += rows(conn, f"""
            SELECT e.id, e.date, e.title, e.open_time, e.start_time,
                   COALESCE(v.name,'') AS venue, a.group_id,
                   g.name AS group_name, g.color AS group_color
            FROM appearance a
            JOIN event e ON e.id = a.event_id
            JOIN idol_group g ON g.id = a.group_id
            LEFT JOIN venue v ON v.id = e.venue_id
            WHERE a.group_id IN ({marks})
            ORDER BY e.date DESC, COALESCE(e.open_time,'99:99'), e.id""",
            [w[0] for w in windows])
    seen: set[int] = set()
    kept: list[dict] = []
    for e in got:
        if e["id"] in seen:
            continue
        if e["group_id"] is None:      # 个人参演
            seen.add(e["id"])
            kept.append(e)
            continue
        for gid, joined, left in windows:
            if e["group_id"] != gid:
                continue
            if joined and e["date"] < joined:
                continue
            if left and e["date"] > left:
                continue
            seen.add(e["id"])
            kept.append(e)
            break
    kept.sort(key=lambda e: (e["date"], e["open_time"] or e["start_time"] or "99:99"), reverse=True)
    return kept


@app.get("/api/idols/{member_id}")
def idol_detail(member_id: int, conn=Depends(get_db)):
    m = require(conn, "member", member_id, "偶像")
    ships = rows(conn, """SELECT mb.*, g.name AS group_name, g.color AS group_color,
                                 g.status AS group_status
                          FROM membership mb JOIN idol_group g ON g.id = mb.group_id
                          WHERE mb.member_id = ?
                          ORDER BY COALESCE(mb.joined_on,'9999'), mb.id""", (member_id,))
    m["memberships"] = ships
    m["shows"] = _idol_shows(conn, member_id, ships)
    m["posts"] = []
    if m["weibo_uid"]:
        m["posts"] = rows(conn, """SELECT id, mblogid, posted_at, text_raw, pics
                                   FROM source_post
                                   WHERE kind='idol' AND uid=?
                                   ORDER BY posted_at DESC, id DESC LIMIT 30""",
                          (m["weibo_uid"],))
    return m


def _profile_into(conn, member_id: int, uid: str) -> dict:
    """抓主页资料并把 uid / 昵称 / 简介写回 member。"""
    p = weibo.fetch_profile(uid)
    conn.execute("UPDATE member SET weibo_uid=?, weibo_name=?, weibo_desc=? WHERE id=?",
                 (p["uid"], p["screen_name"], p["description"] or None, member_id))
    conn.commit()
    return p


@app.post("/api/idols/{member_id}/weibo")
def idol_weibo_sync(member_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    """绑定主页（uid / 主页链接）或抓单条微博（贴链接）。

    个人时间线匿名读不了（403，不做对抗），所以动态按条抓。
    """
    m = require(conn, "member", member_id, "偶像")
    inp = (payload.get("input") or "").strip()

    # 已绑定的：只重拉主页资料（昵称 / 简介自动更新）
    if payload.get("refresh"):
        if not m["weibo_uid"]:
            raise HTTPException(400, "还没绑定微博，先贴主页或单条链接")
        try:
            p = _profile_into(conn, member_id, m["weibo_uid"])
        except weibo.WeiboError as e:
            raise HTTPException(502, str(e))
        return {"bound": True, "profile": p, "refresh": True}

    if not inp:
        raise HTTPException(400, "填微博主页或单条微博链接")

    # 主页链接 / 纯 uid：绑定点
    mu = re.search(r"weibo\.com/u/(\d{6,})", inp) or re.search(r"^(\d{6,})$", inp)
    if not mu:
        mu = re.search(r"weibo\.com/(\d{6,})/?$", inp)
    if mu:
        try:
            p = _profile_into(conn, member_id, mu.group(1))
        except weibo.WeiboError as e:
            raise HTTPException(502, str(e))
        return {"bound": True, "profile": p}

    # 纯昵称（没带链接）：反查 uid 再绑定
    if not (inp.startswith("http") or "weibo.com" in inp
            or re.fullmatch(r"[A-Za-z0-9]{8,12}", inp)):
        u = weibo.resolve_user(inp.lstrip("@"))
        if not u:
            raise HTTPException(400, f"查不到「{inp}」，试试直接贴微博主页链接")
        try:
            p = _profile_into(conn, member_id, u["uid"])
        except weibo.WeiboError as e:
            raise HTTPException(502, str(e))
        return {"bound": True, "profile": p}

    # 其余当单条微博链接抓
    mblogid = weibo.normalize_id(inp)
    if not mblogid or not re.fullmatch(r"[A-Za-z0-9]{8,12}", mblogid):
        raise HTTPException(400, "识别不了这个链接：要微博主页（weibo.com/u/数字）或单条微博链接")
    try:
        post = weibo.fetch_post(mblogid)
    except weibo.WeiboError as e:
        raise HTTPException(502, str(e))
    pid = _post_row(conn, post, "idol", {})
    # 顺手把 uid 绑上（第一次抓个人博时）
    if not m["weibo_uid"] and post.get("uid"):
        try:
            _profile_into(conn, member_id, post["uid"])
        except weibo.WeiboError:
            pass          # 绑不上不影响本条入库
    return {"bound": False, "post": {"id": pid, "mblogid": post["mblogid"],
                                     "posted_at": _wb_time(post["created_at"]),
                                     "text": post["text"]}}


@app.delete("/api/idols/{member_id}/weibo")
def idol_weibo_unbind(member_id: int, conn=Depends(get_db)):
    require(conn, "member", member_id, "偶像")
    conn.execute("UPDATE member SET weibo_uid=NULL, weibo_name=NULL, weibo_desc=NULL WHERE id=?",
                 (member_id,))
    conn.commit()
    return {"ok": True}


@app.post("/api/idols")
def create_idol(payload: dict = Body(...), conn=Depends(get_db)):
    """偶像页直接新建成员，可顺手挂进一个团体。"""
    if not payload.get("name"):
        raise HTTPException(400, "名字必填")
    gid = int(payload.get("group_id") or 0)
    mid = insert(conn, "member", payload, MEMBER_FIELDS)
    if gid:
        conn.execute("INSERT INTO membership (group_id, member_id, role, joined_on) VALUES (?,?,?,?)",
                     (gid, mid, payload.get("role"), payload.get("joined_on")))
        conn.commit()
    return require(conn, "member", mid, "成员")


@app.get("/api/groups/{group_id}")
def group_detail(group_id: int, conn=Depends(get_db)):
    g = require(conn, "idol_group", group_id, "团体")
    g["memberships"] = rows(conn, """SELECT mb.id, mb.member_id, mb.role, mb.joined_on, mb.left_on,
                                            mb.phase, mb.color AS member_color,
                                            m.name, m.status, m.note
                                     FROM membership mb JOIN member m ON m.id = mb.member_id
                                     WHERE mb.group_id = ? ORDER BY mb.left_on IS NULL DESC, mb.joined_on""", (group_id,))
    g["songs"] = rows(conn, "SELECT * FROM song WHERE group_id=? ORDER BY title", (group_id,))
    g["costumes"] = rows(conn, "SELECT * FROM costume WHERE group_id=? ORDER BY COALESCE(debut_on,''), id", (group_id,))
    # 团徽 / 公式照 / 其它图片，界面按这个顺序排
    g["images"] = rows(conn, """SELECT gi.id, gi.kind, gi.path, gi.thumb, gi.width, gi.height,
                                       gi.bytes, gi.member_id, gi.caption, gi.source, gi.created_at,
                                       m.name AS member_name
                                FROM group_image gi LEFT JOIN member m ON m.id = gi.member_id
                                WHERE gi.group_id = ?
                                ORDER BY CASE gi.kind WHEN 'logo' THEN 0 WHEN 'photocard' THEN 1 ELSE 2 END,
                                         gi.id""", (group_id,))
    g["stats"] = one(conn, """SELECT COUNT(*) AS shows,
                                     MIN(e.date) AS first_on, MAX(e.date) AS last_on
                              FROM appearance a JOIN event e ON e.id = a.event_id
                              WHERE a.group_id = ?""", (group_id,))
    g["recent"] = rows(conn, """SELECT e.id, e.date, e.title FROM appearance a
                                JOIN event e ON e.id = a.event_id
                                WHERE a.group_id = ? ORDER BY e.date DESC LIMIT 20""", (group_id,))
    g["counts"] = one(conn, """SELECT
            (SELECT COUNT(*) FROM appearance WHERE group_id = ?) AS appearances,
            (SELECT COUNT(*) FROM membership WHERE group_id = ?) AS memberships,
            (SELECT COUNT(*) FROM song WHERE group_id = ?)       AS songs,
            (SELECT COUNT(*) FROM costume WHERE group_id = ?)    AS costumes,
            (SELECT COUNT(*) FROM costume_photo p JOIN costume c ON c.id = p.costume_id
              WHERE c.group_id = ?)                              AS photos""",
        (group_id,) * 5)
    g["pending"] = one(conn, """SELECT COUNT(*) AS n FROM sync_draft
                                WHERE status='pending' AND group_id=?""", (group_id,))["n"]
    return g


@app.post("/api/costumes")
def create_costume(payload: dict = Body(...), conn=Depends(get_db)):
    if not payload.get("group_id") or not payload.get("name"):
        raise HTTPException(400, "团体与服装名必填")
    cid = insert(conn, "costume", payload, COSTUME_FIELDS)
    return require(conn, "costume", cid, "服装")


@app.patch("/api/costumes/{costume_id}")
def patch_costume(costume_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    require(conn, "costume", costume_id, "服装")
    update(conn, "costume", costume_id, payload, COSTUME_FIELDS)
    return {"ok": True}


@app.delete("/api/costumes/{costume_id}")
def delete_costume(costume_id: int, conn=Depends(get_db)):
    for p in rows(conn, "SELECT path FROM costume_photo WHERE costume_id=?", (costume_id,)):
        (PHOTO_DIR / p["path"]).unlink(missing_ok=True)
    conn.execute("DELETE FROM costume WHERE id=?", (costume_id,))
    conn.commit()
    return {"ok": True}


@app.post("/api/costumes/{costume_id}/photos")
async def upload_photo(costume_id: int, file: UploadFile = File(...),
                       member_id: str = Form(""), taken_on: str = Form(""), conn=Depends(get_db)):
    require(conn, "costume", costume_id, "服装")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        raise HTTPException(400, "仅支持 jpg / png / webp / gif")
    name = f"{costume_id}_{uuid.uuid4().hex[:10]}{ext}"
    with (PHOTO_DIR / name).open("wb") as f:
        shutil.copyfileobj(file.file, f)
    mid = int(member_id) if member_id.strip() else None
    cur = conn.execute("INSERT INTO costume_photo (costume_id, member_id, path, taken_on) VALUES (?,?,?,?)",
                       (costume_id, mid, name, taken_on or None))
    conn.commit()
    return {"id": cur.lastrowid, "path": name}


@app.delete("/api/photos/{photo_id}")
def delete_photo(photo_id: int, conn=Depends(get_db)):
    p = one(conn, "SELECT path FROM costume_photo WHERE id=?", (photo_id,))
    if not p:
        raise HTTPException(404, "照片不存在")
    (PHOTO_DIR / p["path"]).unlink(missing_ok=True)
    conn.execute("DELETE FROM costume_photo WHERE id=?", (photo_id,))
    conn.commit()
    return {"ok": True}


# ---------------- 团体图片（团徽 / 公式照 / 其他） ----------------

# 新浪图床的尺寸段：orj960 / orj1080 / mw690 / mw2000 / bmiddle / thumbnail …
# 统一换成 large —— 实测同一张图 orj960 是 1440×960 / 306KB，large 是 3240×2160 / 5.4MB，
# 也就是 large 才是上传原图，orj960 是压过的。导入必须拿 large，不然存下来就是糊的。
_IMG_SIZED = re.compile(r"/(?:orj\d+|wap\d+|mw\d+|bmiddle|thumbnail|thumb\d+|small|square)/")
# 挑图用的中间尺寸：连 /large/ 也要换成 mw690，否则等于把 5MB 原图塞进 86px 的格子
_IMG_ANY_SIZED = re.compile(r"/(?:orj\d+|large|wap\d+|mw\d+|bmiddle|thumbnail|thumb\d+|small|square)/")
THUMB_EDGE = 640          # 列表缩略图长边
IMG_MIN_EDGE = 200        # 小于这个多半是占位图 / 头像图标，不收
IMG_MAX_BYTES = 40 * 1024 * 1024


def _orig_url(url: str) -> str:
    """把任意尺寸的微博图地址换成原图地址。"""
    return _IMG_SIZED.sub("/large/", url)


def _thumb_url(url: str) -> str:
    """挑图用的 690 宽中间尺寸（原图 5MB 塞进 86px 格子没有意义）。"""
    return _IMG_ANY_SIZED.sub("/mw690/", url)


def _img_ext(data: bytes, fallback: str = ".jpg") -> str:
    """按文件头判类型：微博图多半没后缀，别信 URL。"""
    if data[:8].startswith(b"\x89PNG"):
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    return fallback


def _img_probe(data: bytes) -> tuple[int, int] | None:
    """读宽高。顺便挡掉不是图片的内容。"""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except Exception:  # noqa: BLE001
        return None


def _make_thumb(data: bytes, name: str) -> str | None:
    """长边缩到 640 的 JPEG。列表 / 卡片用它，查看原图才读大文件。

    透明 PNG（团徽常见）转 JPEG 会变黑底，先铺白再转。
    """
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
            im.thumbnail((THUMB_EDGE, THUMB_EDGE), Image.LANCZOS)
            out = PHOTO_DIR / f"{Path(name).stem}_t.jpg"
            im.save(out, "JPEG", quality=82, optimize=True)
            return out.name
    except Exception:  # noqa: BLE001
        return None


def _save_group_image(data: bytes, group_id: int, kind: str,
                      fallback_ext: str = ".jpg") -> dict | None:
    """原样存盘（不重编码），另存一张缩略图。返回入库需要的字段。"""
    if len(data) < 512 or len(data) > IMG_MAX_BYTES:
        return None
    size = _img_probe(data)
    if not size or min(size) < IMG_MIN_EDGE:
        return None
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    name = f"g{group_id}_{kind}_{uuid.uuid4().hex[:10]}{_img_ext(data, fallback_ext)}"
    (PHOTO_DIR / name).write_bytes(data)
    return {"path": name, "thumb": _make_thumb(data, name),
            "width": size[0], "height": size[1], "bytes": len(data)}


def _fetch_image(url: str) -> tuple[bytes, str] | tuple[None, None]:
    """sinaimg 有防盗链，必须服务端带 Referer 取。

    图失效时新浪会 302 到一张 default_s_* 占位图（9KB 的灰底图标），
    这种要当失败处理，否则库里会存一堆占位图。
    """
    try:
        req = urllib.request.Request(url, headers={"User-Agent": weibo.UA,
                                                  "Referer": "https://weibo.com/"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
            if "default_s_" in (r.geturl() or ""):
                return None, None
            return data, r.geturl()
    except Exception:  # noqa: BLE001
        return None, None


def _fetch_orig_image(url: str) -> tuple[bytes, str] | tuple[None, None]:
    """先按原图地址取，取不到再退回原链接（有的图没有 large 尺寸）。"""
    orig = _orig_url(url)
    data, final = _fetch_image(orig)
    if data:
        return data, orig
    if orig != url:
        return _fetch_image(url)
    return None, None


def _norm_img_kind(kind: str | None) -> str:
    return kind if kind in GROUP_IMAGE_KINDS else "photo"


def _drop_group_images(conn, group_id: int, ids: list[int]) -> None:
    """删记录 + 删盘上的文件（原图与缩略图都清）。"""
    for i in ids:
        r = one(conn, "SELECT path, thumb FROM group_image WHERE id=? AND group_id=?",
                (i, group_id))
        if r:
            (PHOTO_DIR / r["path"]).unlink(missing_ok=True)
            if r["thumb"]:
                (PHOTO_DIR / r["thumb"]).unlink(missing_ok=True)
    if ids:
        conn.execute(f"DELETE FROM group_image WHERE id IN ({','.join('?' * len(ids))})", ids)


@app.post("/api/groups/{group_id}/images")
async def upload_group_image(group_id: int, file: UploadFile = File(...),
                             kind: str = Form("photo"), member_id: str = Form(""),
                             caption: str = Form(""), conn=Depends(get_db)):
    require(conn, "idol_group", group_id, "团体")
    k = _norm_img_kind(kind)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        raise HTTPException(400, "仅支持 jpg / png / webp / gif")
    info = _save_group_image(await file.read(), group_id, k, ext)
    if not info:
        raise HTTPException(400, "图片打不开或分辨率太低，换一张试试")
    mid = int(member_id) if member_id.strip().isdigit() else None
    cur = conn.execute("""INSERT INTO group_image
                          (group_id, kind, path, thumb, width, height, bytes,
                           member_id, caption, source, created_at)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                       (group_id, k, info["path"], info["thumb"], info["width"],
                        info["height"], info["bytes"],
                        mid if k == "photocard" else None,
                        caption.strip() or None, "upload", _now()))
    conn.commit()
    return {"id": cur.lastrowid, **info}


@app.post("/api/groups/{group_id}/images/link")
def link_group_image(group_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    """从网上直接抓一张（导航博里的图、别处的链接都走这条）。存的是原图。"""
    require(conn, "idol_group", group_id, "团体")
    url = (payload.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "图片地址不对")
    k = _norm_img_kind(payload.get("kind"))
    # 判重按原图地址比：老数据里存的可能是 orj960 版本
    want = _orig_url(url)
    for r in rows(conn, "SELECT id, source_url FROM group_image WHERE group_id=?",
                  (group_id,)):
        if (r["source_url"] or "") and _orig_url(r["source_url"]) == want:
            return {"id": r["id"], "skipped": True}
    data, _final = _fetch_orig_image(url)
    if not data:
        raise HTTPException(400, "图片下载失败（链接失效或没有访问权限）")
    info = _save_group_image(data, group_id, k)
    if not info:
        raise HTTPException(400, "图片太小或不是图片")
    mid = payload.get("member_id")
    try:
        mid = int(mid) if mid else None
    except (TypeError, ValueError):
        mid = None
    cur = conn.execute("""INSERT INTO group_image
                          (group_id, kind, path, thumb, width, height, bytes,
                           member_id, caption, source, source_url, created_at)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (group_id, k, info["path"], info["thumb"], info["width"],
                        info["height"], info["bytes"],
                        mid if k == "photocard" else None,
                        (payload.get("caption") or "").strip() or None, "url", want, _now()))
    conn.commit()
    return {"id": cur.lastrowid, **info}


@app.get("/api/img")
def img_proxy(url: str, t: int = 0):
    """把外站图片转一手（sinaimg 防盗链）。t=1 用 690 宽的中间尺寸，导航博里挑图时用。"""
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "图片地址不对")
    if t:
        url = _thumb_url(url)
    data, _final = _fetch_image(url)
    if not data and t:
        data, _final = _fetch_image(_orig_url(url))
    if not data:
        raise HTTPException(404, "取不到图片")
    mime = {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(_img_ext(data), "image/jpeg")
    return Response(content=data, media_type=mime)


@app.get("/api/groups/{group_id}/nav-images")
def group_nav_images(group_id: int, conn=Depends(get_db)):
    """导航博里带的图：优先取绑定的那条置顶博，没绑就退回最近一条导航博。

    返回的 urls 已经换成原图地址（large）—— 挑图时的缩略图由 /api/img?t=1 现压。
    """
    src = one(conn, "SELECT uid, nav_mblogid FROM source_account WHERE group_id=?", (group_id,))
    post = None
    if src and (src["nav_mblogid"] or "").strip():
        post = one(conn, """SELECT mblogid, posted_at, pics FROM source_post
                            WHERE mblogid=? AND kind='nav'""", (src["nav_mblogid"].strip(),))
    if not post and src:
        post = one(conn, """SELECT mblogid, posted_at, pics FROM source_post
                            WHERE kind='nav' AND uid=? ORDER BY COALESCE(posted_at,'') DESC LIMIT 1""",
                  (src["uid"],))
    if not post:
        return {"post": None, "urls": [], "imported": []}
    urls = [u for u in (_orig_url(x) for x in (_loads(post["pics"], []) or []) if x) if u]
    imported = [r["source_url"] for r in
                rows(conn, """SELECT source_url FROM group_image
                              WHERE group_id=? AND COALESCE(source_url,'')<>''""", (group_id,))]
    return {"post": {"mblogid": post["mblogid"], "posted_at": post["posted_at"]},
            "urls": urls, "imported": [_orig_url(u) for u in imported]}


@app.patch("/api/groups/{group_id}/images/{image_id}")
def patch_group_image(group_id: int, image_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    hit = one(conn, "SELECT id FROM group_image WHERE id=? AND group_id=?", (image_id, group_id))
    if not hit:
        raise HTTPException(404, "图片不存在")
    if "kind" in payload:
        k = _norm_img_kind(payload.get("kind"))
        conn.execute("UPDATE group_image SET kind=? WHERE id=?", (k, image_id))
    if "member_id" in payload:
        try:
            mid = int(payload["member_id"]) if payload["member_id"] else None
        except (TypeError, ValueError):
            mid = None
        conn.execute("UPDATE group_image SET member_id=? WHERE id=?", (mid, image_id))
    if "caption" in payload:
        conn.execute("UPDATE group_image SET caption=? WHERE id=?",
                     ((payload.get("caption") or "").strip() or None, image_id))
    conn.commit()
    return {"ok": True}


@app.delete("/api/groups/{group_id}/images/{image_id}")
def delete_group_image(group_id: int, image_id: int, conn=Depends(get_db)):
    hit = one(conn, "SELECT id FROM group_image WHERE id=? AND group_id=?", (image_id, group_id))
    if not hit:
        raise HTTPException(404, "图片不存在")
    _drop_group_images(conn, group_id, [image_id])
    conn.commit()
    return {"ok": True}



# ---------------- 官博同步 ----------------

def _now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _loads(s, default=None):
    try:
        return json.loads(s) if s else default
    except Exception:  # noqa: BLE001
        return default


def _wb_time(s: str) -> str:
    """'Mon Nov 02 19:30:00 +0800 2026' → '2026-11-02 19:30'"""
    try:
        return datetime.datetime.strptime(s, "%a %b %d %H:%M:%S %z %Y").strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        return s or ""


def _parse_post(text: str, kind: str) -> tuple[dict, str]:
    """优先用模型解析，失败或解析不出东西就退回正则。返回 (parsed, engine)。"""
    if llm.available():
        try:
            r = llm.parse_nav(text) if kind == "nav" else llm.parse_event(text)
            got = r.get("members") if kind == "nav" else r.get("groups")
            if got:
                return r, "llm"
        except Exception:  # noqa: BLE001
            pass          # 模型挂了/超时/返回不是 JSON，都退回正则
    r = wbparse.parse_nav(text) if kind == "nav" else wbparse.parse_event(text)
    r.setdefault("engine", "regex")
    return r, r["engine"]


def _post_row(conn, post: dict, kind: str, parsed: dict) -> int:
    # kind 保留第一次的分类：同一篇博既是团体导航博又被当个人博抓时，别互相覆盖
    conn.execute(
        """INSERT INTO source_post (mblogid,mid,uid,screen_name,kind,posted_at,text_raw,parsed,fetched_at,pics)
           VALUES (?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(mblogid) DO UPDATE SET kind=COALESCE(NULLIF(source_post.kind,''),excluded.kind),
             parsed=excluded.parsed, text_raw=excluded.text_raw,
             fetched_at=excluded.fetched_at, pics=excluded.pics""",
        (post["mblogid"], post["mid"], post["uid"], post["screen_name"], kind,
         _wb_time(post["created_at"]), post["text"], json.dumps(parsed, ensure_ascii=False), _now(),
         json.dumps(post.get("pics") or [], ensure_ascii=False)))
    conn.commit()
    r = one(conn, "SELECT id FROM source_post WHERE mblogid=?", (post["mblogid"],))
    return r["id"]


def _draft(conn, batch, kind, group_id, payload, conf, post_id, note=None,
           origin=None, ref_id=None) -> None:
    # 同一批连点两次「同步」会排出两条同名成员，先看队列里有没有同名的
    if kind == "member" and group_id:
        nm = (payload.get("name") or "").strip()
        if nm:
            for r in conn.execute("""SELECT payload FROM sync_draft
                                     WHERE status='pending' AND kind='member' AND group_id=?""",
                                  (group_id,)):
                if (_loads(r["payload"], {}) or {}).get("name") == nm:
                    return
    conn.execute(
        """INSERT INTO sync_draft (batch,kind,group_id,payload,confidence,source_post_id,status,note,
                                   origin,ref_id,created_at)
           VALUES (?,?,?,?,?,?,'pending',?,?,?,?)""",
        (batch, kind, group_id, json.dumps(payload, ensure_ascii=False),
         round(float(conf), 2), post_id, note, origin, ref_id, _now()))
    conn.commit()


def _event_note(p: dict) -> str | None:
    bits = []
    if p.get("ticket"):
        bits.append(f"票务：{p['ticket']}")
    if p.get("groups"):
        names = "、".join(p["groups"][:8]) + ("…" if len(p["groups"]) > 8 else "")
        bits.append(f"同台：{names}")
    if p.get("hint"):
        bits.append(p["hint"])
    return " · ".join(bits) or None


def _draft_view(r) -> dict:
    return {
        "id": r["id"], "batch": r["batch"], "kind": r["kind"], "group_id": r["group_id"],
        "payload": _loads(r["payload"], {}), "confidence": r["confidence"],
        "note": r["note"], "source_post_id": r["source_post_id"], "created_at": r["created_at"],
    }


def _resolve_member_uids(conn, gid: int, members: list[dict]) -> None:
    """导航博里的成员只有 @句柄，反查 uid 直接带上（匿名接口，缓存 30 天）。

    只查库里还没有 uid 的成员；查不到就留着昵称，偶像页还能手动绑。
    """
    todo = [m for m in members if m.get("weibo") and not m.get("weibo_uid")]
    if not todo:
        return
    for m in todo:
        hit = one(conn, "SELECT weibo_uid FROM member WHERE name=?", (m["name"],))
        if hit and hit["weibo_uid"]:          # 库里已经有了，抄过来就行，不发请求
            m["weibo_uid"] = hit["weibo_uid"]
            continue
        u = weibo.resolve_user(m["weibo"])
        if u and u.get("uid"):
            m["weibo_uid"] = u["uid"]
            if u.get("screen_name"):
                m.setdefault("weibo_name", u["screen_name"])


def _collect_nav(conn, gid: int, nav: dict, post_id: int, batch: str) -> int:
    made = 0
    _resolve_member_uids(conn, gid, nav["members"])
    for m in nav["members"]:
        dup = one(conn, """SELECT mb.id FROM membership mb JOIN member m ON m.id = mb.member_id
                           WHERE mb.group_id = ? AND m.name = ?""", (gid, m["name"]))
        if dup:
            continue
        _draft(conn, batch, "member", gid, m, nav["confidence"], post_id)
        made += 1
    for row in nav["schedule"]:
        dup = one(conn, "SELECT id FROM event WHERE date=? AND title=?", (row["date"], row["title"]))
        if dup:
            continue
        payload = dict(row)
        payload["venue_name"] = row.get("venue") or ""
        payload["hint"] = "来自导航博行程表，时间/票务待补"
        # 导航博只是行程表，不是这场活动的博，别把「来源微博」指过去
        _draft(conn, batch, "event", gid, payload, 0.8, None,
               note="行程表只有城市与场地")
        made += 1
    return made


def _collect_event(conn, gid: int, ev: dict, post_id: int, batch: str, screen_name: str) -> int:
    others = [g for g in ev["groups"] if g and g != screen_name]
    payload = {
        "date": ev["date"], "title": ev["title"],
        "open_time": ev["open_time"] or None, "start_time": ev["start_time"] or None,
        "venue_name": ev["venue_name"], "address": ev["address"], "city": ev["city"],
        "ticket": ev["ticket"], "groups": others[:10], "group_count": len(ev["groups"]),
        "post_id": post_id,
    }
    same = one(conn, """SELECT e.id FROM event e JOIN appearance a ON a.event_id = e.id
                        WHERE e.date = ? AND a.group_id = ? ORDER BY e.id LIMIT 1""",
               (ev["date"], gid))
    if same:
        payload["event_id"] = same["id"]
        _draft(conn, batch, "event_fill", gid, payload, ev["confidence"], post_id,
               note="已有同一天的演出，将补全时间/场地/票务")
    else:
        _draft(conn, batch, "event", gid, payload, ev["confidence"], post_id)
    return 1



GROUP_PALETTE = ["#D4537E", "#1D9E75", "#BA7517", "#4A6FA5", "#8B5FBF", "#C4622D", "#2F8F9D"]


# 海报爱用西里尔字母冒充拉丁字母（YAIX → ЯИХ），这些字符不在 [a-z] 里，
# 直接被正则当装饰符删掉，名字就剩空串、永远匹配不上。先按字形/读音换成拉丁。
CYR_MAP = str.maketrans({
    "а": "a", "б": "b", "в": "b", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m",
    "н": "h", "о": "o", "п": "p", "р": "p", "с": "c", "т": "t", "у": "y",
    "ф": "f", "х": "x", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "",
    "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
})


def _norm_name(s: str) -> str:
    """只保留字母/数字/汉字，干掉 ♡ !!! 空格 下划线 之类，便于跨写法匹配。"""
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (s or "").lower().translate(CYR_MAP))


SUFFIX_RE = re.compile(r"(official|offcial|偶像事务所|事务所)+$")


def _name_variants(nc: str) -> set[str]:
    """一个名字的可能写法：原样 + 去掉官方后缀（official / 偶像事务所）。

    库里常把 @账号 整串存成团名（neokoro_official），海报上只印核心名（Ne♡koro）。
    """
    out = {nc}
    core = SUFFIX_RE.sub("", nc)
    if len(core) >= 3:
        out.add(core)
    return out


def _one_char_diff(a: str, b: str) -> bool:
    return len(a) == len(b) and sum(1 for x, y in zip(a, b) if x != y) == 1


def _ocr_near(target: str, nc: str) -> bool:
    """target 里有一整段和 nc 只差一个字 —— 海报常印「英文 + 中文名」，还可能错字。

    例：图上「Starling惊鸟镜辉」对库里「椋鸟镜辉」。短名（<4 字）要求整体等长，
    否则滑窗太容易撞。
    """
    if _one_char_diff(target, nc):
        return True
    n = len(nc)
    if n < 4 or len(target) <= n:
        return False
    return any(_one_char_diff(target[i:i + n], nc) for i in range(len(target) - n + 1))


def _match_group(conn, roster_name: str, uid: str | None = None):
    """把官宣/海报上的名字对到已有团体上，对不上返回 None。

    有 uid 就先按 uid 精确对——昵称带 official、改名、加后缀都不影响，这是最可靠的一层。
    没有 uid 才退回名字匹配：包含 → 编辑距离 → 子序列 → 中文核心，
    专门用来吃图片 OCR 的错字（椋→惊、棕 这类只差一个字的写法）。
    """
    if uid:
        hit = one(conn, "SELECT id FROM idol_group WHERE weibo_uid=?", (str(uid),))
        if hit:
            return hit["id"]
    target = _norm_name(roster_name)
    if not target:
        return None
    groups = rows(conn, "SELECT id, name, aliases FROM idol_group")
    for g in groups:
        cands = [g["name"]] + (_loads(g["aliases"], []) or [])
        for c in cands:
            nc = _norm_name(c)
            if nc and (nc == target or nc in target or target in nc):
                return g["id"]

    # OCR 错字（椋→惊、棕→棕）：等长只差一个字，或者长名字里嵌着这么一段，直接认。
    # 但候选必须唯一——「星屿镜辉 / 椋鸟镜辉」这种同后缀的团不能互相抢。
    near: dict[int, str] = {}
    for g in groups:
        for c in [g["name"]] + (_loads(g["aliases"], []) or []):
            for nc in _name_variants(_norm_name(c)):
                if len(nc) < 3 or nc == target:
                    continue
                if _ocr_near(target, nc):
                    near.setdefault(g["id"], nc)
    if len(near) == 1:
        return next(iter(near))

    scored = []
    for g in groups:
        for c in [g["name"]] + (_loads(g["aliases"], []) or []):
            for nc in _name_variants(_norm_name(c)):
                if not nc:
                    continue
                scored.append((difflib.SequenceMatcher(None, target, nc).ratio(), g["id"]))
    if not scored:
        return None
    scored.sort(reverse=True)
    best, gid = scored[0]
    second = scored[1][0] if len(scored) > 1 else 0
    if best >= 0.82 and (best - second) >= 0.06:
        return gid

    # 兜底：库里写「空号-Number404」、图上写「空号404」这类补全式命名。
    # 要求短的一边整体是长的一边按序的子序列，且首字相同、长度够，避免乱绑。
    hits = []
    for g in groups:
        for c in [g["name"]] + (_loads(g["aliases"], []) or []):
            nc = _norm_name(c)
            if not nc or min(len(nc), len(target)) < 4 or nc[0] != target[0]:
                continue
            small, big = (target, nc) if len(target) <= len(nc) else (nc, target)
            it = iter(big)
            if all(ch in it for ch in small):
                hits.append((len(small) / len(big), g["id"]))
    if not hits:
        return None
    hits.sort(reverse=True)
    top, tgid = hits[0]
    runner = hits[1][0] if len(hits) > 1 else 0
    if top >= 0.45 and (top - runner) >= 0.08:
        return tgid

    # 最后兜底：海报上「Starling惊鸟镜辉」对库里的「椋鸟镜辉」——
    # 拉丁部分只是装饰，中文部分差一个字。分开比，中文要像，拉丁互不冲突即可。
    def split_ns(x: str):
        hz = "".join(ch for ch in x if "\u4e00" <= ch <= "\u9fff")
        la = "".join(ch for ch in x if ch.isascii() and ch.isalnum())
        return hz, la

    t_hz, t_la = split_ns(target)
    if not t_hz:
        return None
    scored2 = []
    for g in groups:
        for c in [g["name"]] + (_loads(g["aliases"], []) or []):
            for nc in _name_variants(_norm_name(c)):
                c_hz, c_la = split_ns(nc)
                if not c_hz:
                    continue
                r = difflib.SequenceMatcher(None, t_hz, c_hz).ratio()
                if r < 0.7:
                    continue
                if t_la and c_la and not (t_la in c_la or c_la in t_la
                                          or difflib.SequenceMatcher(None, t_la, c_la).ratio() >= 0.5):
                    continue
                scored2.append((r + (0.05 if (t_la and c_la) else 0), g["id"]))
    if not scored2:
        return None
    scored2.sort(reverse=True)
    top2, gid2 = scored2[0]
    run2 = scored2[1][0] if len(scored2) > 1 else 0
    if top2 - run2 >= 0.06:
        return gid2
    return None


def _match_member(conn, name: str):
    """把个人参演的名字对到已有成员上，对不上返回 None。

    成员名普遍很短（2–4 字），所以比团体匹配更保守：先精确（含别名），
    再做「唯一包含」和「唯一单字差」，多候选一律不猜。
    """
    target = _norm_name(name)
    if not target:
        return None
    cands: list[tuple[int, str]] = []
    for m in rows(conn, "SELECT id, name, aliases FROM member"):
        for c in [m["name"]] + (_loads(m["aliases"], []) or []):
            nc = _norm_name(c)
            if nc:
                cands.append((m["id"], nc))
    for mid, nc in cands:
        if nc == target:
            return mid
    # 「织织Kaori」这种把昵称写在开头的写法；三字以上再允许互相包含
    near = {mid for mid, nc in cands
            if (len(nc) >= 2 and target.startswith(nc))
            or (min(len(nc), len(target)) >= 3 and (nc in target or target in nc))}
    if len(near) == 1:
        return next(iter(near))
    # OCR 错字：名字都很短，只认「等长、四字以上、只差一个字」，不做滑窗
    # （「Gara」和「辣辣karai」滑窗会撞成「kara/gara」，那是误配）
    near = {mid for mid, nc in cands
            if len(nc) == len(target) >= 4 and _one_char_diff(target, nc)}
    return next(iter(near)) if len(near) == 1 else None


def _solo_member(conn, label: str):
    """个人参演的 label → member.id：先对号，对不上就建一个没有团体的成员。"""
    label = (label or "").strip()
    if not label:
        return None
    mid = _match_member(conn, label)
    if mid:
        return mid
    cur = conn.execute("INSERT INTO member (name, status) VALUES (?, 'active')", (label,))
    conn.commit()
    return cur.lastrowid


SPECIAL_RE = re.compile(r"(生日|生誕|生诞|バースデー|birthday|特典|物販|物贩|休憩|\bsp\b|special)", re.I)


def _is_special(name: str) -> bool:
    return bool(SPECIAL_RE.search(name or ""))


ROSTER_UID_LIMIT = 15     # 一次同步最多反查多少个昵称（每个约 3 秒，走的是微博限速）


def _roster_uid(conn, name: str, gid, exact: bool, lookups: int) -> tuple[str, bool]:
    """拿到这条 @名字 对应的微博 uid。

    只有「名字完全一致」时才敢直接用库里存的 uid——名字只是模糊对上时，
    库里的 uid 属于那个被模糊匹配到的团体，不一定是这条 @ 的真实账号。
    返回 (uid, 是否走了网络)。
    """
    if exact and gid:
        row = one(conn, "SELECT weibo_uid FROM idol_group WHERE id=?", (gid,))
        if row and row["weibo_uid"]:
            return row["weibo_uid"], False
    if lookups >= ROSTER_UID_LIMIT:
        return "", False
    u = weibo.resolve_user(name)
    if not u or not u.get("uid"):
        return "", True
    return u["uid"], True


def _group_name(conn, gid: int) -> str:
    r = one(conn, "SELECT name FROM idol_group WHERE id=?", (gid,))
    return (r or {}).get("name", "")



def _img_hash(path: Path) -> str:
    try:
        return hashlib.sha1(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def _download_posters(conn, event_id: int, urls: list, kind: str = "announce") -> int:
    """把微博图存到本地（sinaimg 有防盗链，必须在服务端带 Referer 取）。"""
    if not urls:
        return 0
    POSTER_DIR.mkdir(parents=True, exist_ok=True)
    added = 0
    for u in urls[:12]:
        if not u:
            continue
        hit = one(conn, "SELECT id, path FROM event_poster WHERE event_id=? AND source_url=?",
                  (event_id, u))
        if hit and (POSTER_DIR / hit["path"]).exists():
            continue                      # 已经存过且文件还在
        try:
            req = urllib.request.Request(u, headers={
                "User-Agent": weibo.UA, "Referer": "https://weibo.com/",
            })
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read()
        except Exception:  # noqa: BLE001
            continue
        if len(data) < 1024:
            continue
        name = hit["path"] if hit else f"{event_id}_{uuid.uuid4().hex[:10]}.jpg"
        (POSTER_DIR / name).write_bytes(data)
        if hit:
            conn.execute("UPDATE event_poster SET kind=? WHERE id=?", (kind, hit["id"]))
        else:
            conn.execute("""INSERT INTO event_poster (event_id, path, source_url, kind, created_at)
                            VALUES (?,?,?,?,?)""", (event_id, name, u, kind, _now()))
        added += 1
    conn.commit()
    return added


def _attach_posters(conn, event_id: int, post_id: int | None, kind: str = "source") -> int:
    if not post_id or not event_id:
        return 0
    row = one(conn, "SELECT pics FROM source_post WHERE id=?", (post_id,))
    return _download_posters(conn, event_id, _loads((row or {}).get("pics"), []) or [], kind)


@app.put("/api/events/{event_id}/appearance-order")
def reorder_appearances(event_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    """按演出顺序重排参演团体。"""
    ids = [int(i) for i in (payload.get("ids") or [])]
    if not ids:
        return {"ok": True, "count": 0}
    cur = {r["id"] for r in rows(conn, "SELECT id FROM appearance WHERE event_id=?", (event_id,))}
    n = 0
    for i, aid in enumerate(ids, start=1):
        if aid in cur:
            conn.execute("UPDATE appearance SET order_no=? WHERE id=?", (i, aid))
            n += 1
    # 人工调过顺序，这场以后就按人定的来；改了时段会被 _sort_by_time 解锁
    conn.execute("UPDATE event SET order_locked=1 WHERE id=?", (event_id,))
    conn.commit()
    return {"ok": True, "count": n}


@app.post("/api/events/{event_id}/sort-by-time")
def sort_event_by_time(event_id: int, conn=Depends(get_db)):
    """手工触发一次「按演出时间重排」，顺带解掉人工调序（顺序回到时间优先）。"""
    require(conn, "event", event_id, "演出")
    n = _sort_by_time(conn, event_id)
    detail = event_detail(event_id, conn)
    detail["sorted"] = n
    return detail


@app.post("/api/events/{event_id}/vision")
def vision_read(event_id: int, payload: dict = Body(default={}), conn=Depends(get_db)):
    """用视觉模型读官宣图：出场顺序、时间区间、开场/开演、场地地址、票价。

    只产出草稿，不写正式表。图上的团体名常有 OCR 错字，所以名字一律先往库里
    已有团体上对；对不上的一律默认不勾选，避免凭空建出重复团体。
    """
    ev = require(conn, "event", event_id, "演出")
    if not vision.available():
        raise HTTPException(400, "还没有配置视觉模型密钥（VISION_API_KEY）")

    posters = [p for p in rows(conn, "SELECT id, path FROM event_poster WHERE event_id=? ORDER BY id", (event_id,))
               if (POSTER_DIR / p["path"]).exists()]
    if not posters:
        raise HTTPException(400, "这场还没有官宣图。先点「官宣补齐团体」把图抓下来。")

    warnings: list[str] = []
    reads: list[dict] = []

    results = []
    for post in posters:
        path = POSTER_DIR / post["path"]
        digest = _img_hash(path)
        cached = one(conn, """SELECT raw FROM vision_result
                              WHERE event_id=? AND poster_id=? AND img_hash=?
                              ORDER BY id DESC LIMIT 1""", (event_id, post["id"], digest))
        if cached:
            # 同一张图读过就不再花钱读一遍
            results.append((post, _loads(cached["raw"], None), ""))
            continue
        r, err = None, ""
        for attempt in range(2):
            try:
                r, err = vision.read_poster(path), ""
                break
            except vision.VisionError as e:
                err = str(e)
                if attempt == 0:
                    time.sleep(2)      # 网关偶发 503，等一下再试一次
        results.append((post, r, err))

    for idx, (post, r, err) in enumerate(results, start=1):
        if err or not r:
            warnings.append(f"第 {idx} 张图没读出来：{err or '未知错误'}")
            continue
        conn.execute("""INSERT INTO vision_result (event_id, poster_id, model, raw, img_hash, created_at)
                        VALUES (?,?,?,?,?,?)""",
                     (event_id, post["id"], r.get("_model"), json.dumps(r, ensure_ascii=False),
                      _img_hash(POSTER_DIR / post["path"]), _now()))
        reads.append(r)
    conn.commit()

    if not reads:
        raise HTTPException(502, "官宣图都没读出来：" + "；".join(warnings[:2]) if warnings else "官宣图都没读出来")

    # 同一场既有时间表又有阵容图时，优先用「带时间的条目最多」的那张：
    # 阵容图现在也会抄名单（无时间），不能让它顶掉真正的时间表。
    with_slots = max(reads, key=lambda r: (
        sum(1 for s in r["slots"] if s["start"]), len(r["slots"])))
    with_tickets = max(reads, key=lambda r: len(r["tickets"]))

    def pick(key: str) -> str:
        for r in [with_slots, with_tickets] + reads:
            if r.get(key):
                return str(r[key])
        return ""

    cur_venue = one(conn, "SELECT * FROM venue WHERE id=?", (ev["venue_id"],)) if ev.get("venue_id") else None
    cur_venue_name = (cur_venue or {}).get("name", "") or ""
    cur_addr = (cur_venue or {}).get("address", "") or ""

    patch: dict = {}
    overrides: list[str] = []
    for key, label in (("open_time", "开场"), ("start_time", "开演")):
        v = pick(key)
        if not v:
            continue
        old = ev.get(key) or ""
        if v == old:
            continue
        patch[key] = v
        if old:
            overrides.append(f"{label} {old} → {v}")

    vname = pick("venue")
    if vname and _norm_name(vname) != _norm_name(cur_venue_name):
        a, b = _norm_name(vname), _norm_name(cur_venue_name)
        same_place = bool(cur_venue_name) and (
            a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= 0.6)
        if same_place:
            # 「迷笛」→「迷笛Live」这类只是写得更全：改现有场地的名字，
            # 别新建一个，否则地址和以后的场次都跟着跑偏
            patch["venue_rename"] = {"id": ev["venue_id"], "name": vname}
            overrides.append(f"场地 {cur_venue_name} → {vname}")
        else:
            patch["venue_name"] = vname
            if cur_venue_name:
                overrides.append(f"场地 {cur_venue_name} → {vname}")
    addr = pick("address")
    if addr and (patch.get("venue_name") or addr != cur_addr):
        patch["address"] = addr
        if cur_addr and addr != cur_addr:
            overrides.append(f"地址 {cur_addr} → {addr}")

    tickets = with_tickets["tickets"]
    cur_tickets = rows(conn, "SELECT label, price FROM event_ticket WHERE event_id=? ORDER BY order_no, id", (event_id,))
    if tickets and [(t["label"], t["price"]) for t in tickets] != [(t["label"], t["price"]) for t in cur_tickets]:
        patch["tickets"] = tickets
        if cur_tickets:
            overrides.append(f"票价 {len(cur_tickets)} 档 → {len(tickets)} 档")

    batch = uuid.uuid4().hex[:12]
    # 重读同一场时，作废上一次没确认的识图草稿，避免越点越多
    conn.execute(
        "UPDATE sync_draft SET status='ignored' WHERE status='pending' AND origin='vision' AND ref_id=?",
        (event_id,))
    conn.commit()

    if patch:
        note = "；".join(overrides) if overrides else None
        _draft(conn, batch, "event_patch", None, {"event_id": event_id, **patch}, 0.85, None,
               note=note, origin="vision", ref_id=event_id)

    slots = with_slots["slots"]
    existing = {r["group_id"]: r for r in
                rows(conn, "SELECT a.id, a.group_id, a.order_no FROM appearance a WHERE event_id=?", (event_id,))}
    palette = len(rows(conn, "SELECT id FROM idol_group"))
    seen: set[int] = set()
    rank = 0
    for i, sl in enumerate(slots):
        gid = _match_group(conn, sl["name"])
        special = sl["type"] == "special" or _is_special(sl["name"])
        # 团体先认，认不出来再看是不是某位成员单独上台（Gara 这类个人参演）
        mid = None if gid or special else _match_member(conn, sl["name"])
        if special:
            # 生日 sp / 周年 / 毕业：活动里有这一档，但不属于任何团体
            rank += 1
            _draft(conn, batch, "appearance", None, {
                "event_id": event_id, "is_special": True, "label": sl["name"],
                "group_name": sl["name"], "pos": rank,
                "sp_tags": guess_sp_tags(sl["name"]) or "",
                "slot_time": vision.slot_label(sl["start"], sl["end"]),
            }, 0.85, None, note="特别演出，不关联团体", origin="vision", ref_id=event_id)
            continue
        slot_txt = vision.slot_label(sl["start"], sl["end"])
        if mid:
            rank += 1
            mname = one(conn, "SELECT name FROM member WHERE id=?", (mid,))["name"]
            here = bool(one(conn, """SELECT id FROM appearance
                                     WHERE event_id=? AND kind='solo' AND member_id=?""", (event_id, mid)))
            _draft(conn, batch, "appearance", None, {
                "event_id": event_id, "kind": "solo", "label": mname, "member_id": mid,
                "group_name": mname,
                "ocr_name": sl["name"] if _norm_name(mname) != _norm_name(sl["name"]) else "",
                "pos": rank, "slot_time": slot_txt, "here": here,
            }, 0.9, None, note="图上是个人演出，对到成员「%s」" % mname,
                origin="vision", ref_id=event_id)
            continue
        if gid in seen:            # 同一团在榜上出现两次，后一条不再建参演
            continue
        rank += 1
        label = slot_txt
        matched_name = _group_name(conn, gid) if gid else ""
        if gid:
            seen.add(gid)
        ocr_diff = bool(gid) and _norm_name(matched_name) != _norm_name(sl["name"])
        here = bool(gid) and gid in existing
        _draft(conn, batch, "appearance", None, {
            "event_id": event_id, "group_id": gid,
            "group_name": matched_name or sl["name"],
            "ocr_name": sl["name"] if ocr_diff or not gid else "",
            "pos": rank, "slot_time": label,
            "here": here, "create": gid is None,
            "default_off": gid is None,
            "color": "" if gid else GROUP_PALETTE[(palette + i) % len(GROUP_PALETTE)],
        }, 0.9 if gid else 0.5, None,
            note=None if gid else "库里没有这个名字：先核验是新团体，还是某个已有团体的错字",
            origin="vision", ref_id=event_id)

    missing = [r["name"] for r in
               rows(conn, """SELECT g.name FROM appearance a JOIN idol_group g ON g.id = a.group_id
                             WHERE a.event_id = ?""", (event_id,))
               if _norm_name(r["name"]) not in {_norm_name(x) for x in
                                                [_group_name(conn, g) for g in seen] + [s["name"] for s in slots]}]
    if missing:
        warnings.append("不在时间表里的参演：" + "、".join(missing[:6])
                        + ("…" if len(missing) > 6 else "") + "（不会被删，位置保持）")

    drafts = [_draft_view(r) for r in
              rows(conn, "SELECT * FROM sync_draft WHERE batch=? ORDER BY id", (batch,))]
    return {
        "batch": batch, "kind": "vision", "created": len(drafts),
        "vision": {"posters": len(reads), "model": with_slots.get("_model"),
                   "slots": len(slots), "tickets": len(tickets)},
        "warnings": warnings,
        "drafts": drafts,
    }


@app.post("/api/events/{event_id}/roster")
def fill_roster(event_id: int, payload: dict = Body(default={}), conn=Depends(get_db)):
    """从主办方官宣微博补齐同台团体（生成参演草稿，不直接写库）。"""
    ev = require(conn, "event", event_id, "演出")
    link = (payload.get("url") or ev.get("announce_url") or "").strip()
    if not link:
        raise HTTPException(400, "还没有官宣链接")
    mblogid = weibo.normalize_id(link)
    if not mblogid:
        raise HTTPException(400, "无法识别微博链接")
    try:
        post = weibo.fetch_post(mblogid)
    except weibo.WeiboError as e:
        raise HTTPException(502, f"抓取失败：{e}")

    parsed = wbparse.parse_event(post["text"])
    roster = parsed.get("groups") or []

    # 博文和官宣图先落库：认不认得出 @ 团体跟有没有图无关，图一定要存下来。
    # 老逻辑把下载放在判空之后，正文没有 @ 列表的官宣博（只发活动信息 + 图）
    # 会直接 400 返回，图一张都存不到；而「AI 识图」按钮又只在该场已有官宣图时
    # 才显示，于是整条链路死锁——图没采到就永远没法读图，只能手填。
    url = f"https://weibo.com/{post['uid']}/{post['mblogid']}"
    conn.execute("UPDATE event SET announce_url=? WHERE id=?", (url, event_id))
    conn.commit()
    post_id = _post_row(conn, post, "announce", parsed)
    posters = _download_posters(conn, event_id, post.get("pics") or [], "announce")

    post_view = {"mblogid": post["mblogid"], "screen_name": post["screen_name"],
                 "posted_at": _wb_time(post["created_at"]), "words": len(post["text"])}

    if not roster:
        warnings = list(parsed.get("warnings", []))
        if posters:
            warnings.insert(0, f"正文没有 @ 参演团体，已采集官宣图 {posters} 张；"
                               "点「AI 识图」从图里读参演顺序和时间表")
        else:
            warnings.insert(0, "正文没有 @ 参演团体，这条博也没有官宣图；参演团体请手动添加")
        return {
            "batch": None, "kind": "roster", "created": 0,
            "announce_url": url, "post": post_view, "warnings": warnings,
            "posters": posters, "drafts": [],
        }

    batch = uuid.uuid4().hex[:12]
    existing = {r["group_id"] for r in
                rows(conn, "SELECT group_id FROM appearance WHERE event_id=?", (event_id,))}
    palette = len(rows(conn, "SELECT id FROM idol_group"))
    lookups, limited = 0, False
    for i, name in enumerate(roster):
        # 先按名字对，再反查 uid 用 uid 复核：昵称带 official / 改过名都能认出来
        gid = _match_group(conn, name)
        exact = bool(gid) and _norm_name(_group_name(conn, gid)) == _norm_name(name)
        uid, queried = _roster_uid(conn, name, gid, exact, lookups)
        if queried:
            lookups += 1
        matched_by_uid = False
        if uid:
            hit = one(conn, "SELECT id FROM idol_group WHERE weibo_uid=?", (uid,))
            if hit and hit["id"] != gid:
                # uid 才是真相：名字只是碰巧长得像（CutieHoney / CutieHoney_official）
                gid = hit["id"]
                matched_by_uid = True
        elif queried and lookups >= ROSTER_UID_LIMIT:
            limited = True
        here = bool(gid) and gid in existing
        canonical = _group_name(conn, gid) if gid else ""
        _draft(conn, batch, "appearance", None, {
            "event_id": event_id, "group_id": gid, "group_name": canonical or name,
            "weibo_name": name if (canonical and _norm_name(canonical) != _norm_name(name)) else "",
            "pos": i + 1, "create": gid is None, "here": here,
            "weibo_uid": uid or "", "by_uid": matched_by_uid,
            "color": "" if gid else GROUP_PALETTE[(palette + i) % len(GROUP_PALETTE)],
        }, 0.9 if gid else 0.6, post_id,
            note="已在场，只调整顺序" if here else (None if gid else "库里没有这个名字：先核验是新团体还是已有团体的错字"))

    warnings = list(parsed.get("warnings", []))
    if limited:
        warnings.append(f"这次只反查了前 {ROSTER_UID_LIMIT} 个团体的微博 uid，剩下的下次同步再补")

    return {
        "batch": batch, "kind": "roster", "created": len(roster),
        "announce_url": url,
        "post": post_view,
        "warnings": warnings,
        "posters": posters,
        "drafts": [_draft_view(r) for r in
                   rows(conn, "SELECT * FROM sync_draft WHERE batch=? ORDER BY id", (batch,))],
    }


def _apply_appearance(conn, p: dict) -> None:
    eid = int(p.get("event_id") or 0)
    if not eid or not one(conn, "SELECT id FROM event WHERE id=?", (eid,)):
        return
    pos = int(p.get("pos") or 0)
    slot0 = (p.get("slot_time") or "").strip() or None
    if (p.get("kind") or "").strip() == "solo":
        label = (p.get("label") or p.get("group_name") or "").strip()
        if not label:
            return
        mid = p.get("member_id") or _solo_member(conn, label)
        hit = one(conn, "SELECT id FROM appearance WHERE event_id=? AND kind='solo' AND COALESCE(label,'')=?",
                  (eid, label))
        if hit:
            if pos:
                _place(conn, eid, hit["id"], pos)
            if slot0:
                conn.execute("UPDATE appearance SET slot_time=? WHERE id=?", (slot0, hit["id"]))
            conn.execute("UPDATE appearance SET member_id=? WHERE id=?", (mid, hit["id"]))
            conn.commit()
            return
        cur = conn.execute("""INSERT INTO appearance (event_id, group_id, member_id, label, kind, is_special, order_no, slot_time)
                              VALUES (?, NULL, ?, ?, 'solo', 0, ?, ?)""",
                           (eid, mid, label,
                            pos or (len(rows(conn, "SELECT id FROM appearance WHERE event_id=?", (eid,))) + 1),
                            slot0))
        conn.commit()
        if pos:
            _place(conn, eid, cur.lastrowid, pos)
        return
    if p.get("is_special"):
        label = (p.get("label") or p.get("group_name") or "").strip()
        if not label:
            return
        tags = norm_sp_tags(p.get("sp_tags")) or guess_sp_tags(label)
        hit = one(conn, "SELECT id, sp_tags FROM appearance WHERE event_id=? AND kind='special' AND COALESCE(label,'')=?",
                  (eid, label))
        if hit:
            if pos:
                _place(conn, eid, hit["id"], pos)
            if slot0:
                conn.execute("UPDATE appearance SET slot_time=? WHERE id=?", (slot0, hit["id"]))
            if tags and not hit.get("sp_tags"):
                conn.execute("UPDATE appearance SET sp_tags=? WHERE id=?", (tags, hit["id"]))
            conn.commit()
            return
        cur = conn.execute("""INSERT INTO appearance (event_id, group_id, label, kind, is_special, order_no, slot_time, sp_tags)
                              VALUES (?, NULL, ?, 'special', 1, ?, ?, ?)""",
                           (eid, label, pos or (len(rows(conn, "SELECT id FROM appearance WHERE event_id=?", (eid,))) + 1),
                            slot0, tags))
        conn.commit()
        if pos:
            _place(conn, eid, cur.lastrowid, pos)
        return
    gid = p.get("group_id")
    uid = str(p.get("weibo_uid") or "").strip()
    if not gid and uid:
        hit = one(conn, "SELECT id FROM idol_group WHERE weibo_uid=?", (uid,))
        if hit:
            gid = hit["id"]
    if not gid:
        name = (p.get("group_name") or "").strip()
        if not name:
            return
        hit = one(conn, "SELECT id FROM idol_group WHERE name=?", (name,))
        gid = hit["id"] if hit else insert(conn, "idol_group", {
            "name": name, "color": p.get("color") or GROUP_PALETTE[0],
            "weibo_uid": uid or None,
        }, GROUP_FIELDS)
    if uid:
        # 名字能对上但之前不知道 uid：补上，下次改名也能认出来
        conn.execute("UPDATE idol_group SET weibo_uid=? WHERE id=? AND COALESCE(weibo_uid,'')=''",
                     (uid, gid))
        free = one(conn, "SELECT id FROM idol_group WHERE weibo_uid=? AND id<>?", (uid, gid))
        if free:
            conn.execute("UPDATE idol_group SET weibo_uid=NULL WHERE id=?", (free["id"],))
        conn.commit()
    slot = (p.get("slot_time") or "").strip() or None
    hit_a = one(conn, "SELECT id, order_no FROM appearance WHERE event_id=? AND group_id=?", (eid, gid))
    if hit_a:
        if pos:
            _place(conn, eid, hit_a["id"], pos)
        if slot:
            conn.execute("UPDATE appearance SET slot_time=? WHERE id=?", (slot, hit_a["id"]))
            conn.commit()
        return
    order = pos or (len(rows(conn, "SELECT id FROM appearance WHERE event_id=?", (eid,))) + 1)
    aid = add_appearance(conn, eid, gid, order)
    if slot:
        conn.execute("UPDATE appearance SET slot_time=? WHERE id=?", (slot, aid))
        conn.commit()


def _place(conn, eid: int, aid: int, pos: int) -> None:
    """把某条参演插到第 pos 位：后面的人整体后移一位，保持 1..n 连续。"""
    cur = one(conn, "SELECT order_no FROM appearance WHERE id=?", (aid,))
    if cur and cur["order_no"] == pos:
        return
    conn.execute("""UPDATE appearance SET order_no = COALESCE(order_no, 0) + 1
                    WHERE event_id = ? AND id != ? AND COALESCE(order_no, 0) >= ?""",
                 (eid, aid, pos))
    conn.execute("UPDATE appearance SET order_no=? WHERE id=?", (pos, aid))
    conn.commit()


def _slot_key(s) -> str:
    """从 '17:20–17:40' 里取出开始时间，认不出来返回空。"""
    m = re.search(r"(\d{1,2})\s*[:：]\s*(\d{2})", str(s or ""))
    if not m:
        return ""
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return ""
    return f"{h:02d}:{mi:02d}"


def _time_ordered(acts: list, locked: bool = False) -> list:
    """详情页的显示顺序：带时段的按开演时间排，没时段的保持原相对次序排在最后。

    库里 order_no 有可能来自早期版本、或某条写入路径没走 _sort_by_time，
    这里在读取时再兜一层，保证一场演出只要有两段以上时段，看起来就一定按时间。
    人工拖过顺序的场次（order_locked）例外，照库里顺序显示。
    """
    if locked or sum(1 for a in acts if _slot_key(a.get("slot_time"))) < 2:
        return acts
    return sorted(acts, key=lambda a: (_slot_key(a.get("slot_time")) or "99:99",
                                       a.get("order_no") if a.get("order_no") is not None else 999,
                                       a.get("id") or 0))


def _sort_by_time(conn, eid: int) -> int:
    """识图 / 名单同步写完后，只要够两条带时段，就按开演时间重排顺序。
    没时段的排到最后，彼此保持原顺序。手动拖拽不走这里，不会被覆盖。
    返回重排的条数，0 表示这场没有足够的时段可排。"""
    rs = rows(conn, "SELECT id, order_no, slot_time FROM appearance WHERE event_id=?", (eid,))
    if len(rs) < 2:
        return 0
    items = [(r["id"], _slot_key(r["slot_time"]), r["order_no"] or 999) for r in rs]
    if sum(1 for it in items if it[1]) < 2:
        return 0
    items.sort(key=lambda it: (it[1] or "99:99", it[2], it[0]))
    for i, it in enumerate(items, start=1):
        conn.execute("UPDATE appearance SET order_no=? WHERE id=?", (i, it[0]))
    # 时段变了就是时间说了算，解掉之前的人工排序
    conn.execute("UPDATE event SET order_locked=0 WHERE id=?", (eid,))

    conn.commit()
    return len(items)


def _renumber(conn, eid: int) -> None:
    for i, r in enumerate(rows(conn, """SELECT id FROM appearance WHERE event_id=?
                                    ORDER BY COALESCE(order_no, 999), id""", (eid,)), start=1):
        conn.execute("UPDATE appearance SET order_no=? WHERE id=?", (i, r["id"]))
    conn.commit()


def _apply_event_patch(conn, p: dict) -> None:
    eid = int(p.get("event_id") or 0)
    ev = one(conn, "SELECT * FROM event WHERE id=?", (eid,)) if eid else None
    if not ev:
        return
    patch: dict = {}
    for k in ("open_time", "start_time"):
        if p.get(k):
            patch[k] = p[k]
    if p.get("venue_rename") and p["venue_rename"].get("id"):
        conn.execute("UPDATE venue SET name=? WHERE id=?",
                     (p["venue_rename"]["name"], int(p["venue_rename"]["id"])))
        conn.commit()
    if p.get("venue_name"):
        vid = ensure_venue(conn, None, p["venue_name"])
        if vid:
            patch["venue_id"] = vid
    if patch:
        update(conn, "event", eid, patch, EVENT_FIELDS)
    if p.get("address"):
        vid = patch.get("venue_id") or ev.get("venue_id")
        if vid:
            conn.execute("UPDATE venue SET address=? WHERE id=?", (p["address"], vid))
            conn.commit()
    if p.get("tickets"):
        conn.execute("DELETE FROM event_ticket WHERE event_id=?", (eid,))
        for i, t in enumerate(p["tickets"], start=1):
            conn.execute("""INSERT INTO event_ticket (event_id, label, price, currency, order_no)
                            VALUES (?,?,?,?,?)""",
                         (eid, t.get("label") or "", str(t.get("price") or ""), "CNY", i))
        conn.commit()


def _apply_note(conn, p: dict) -> None:
    eid = int(p.get("event_id") or 0)
    text = (p.get("text") or "").strip()
    ev = one(conn, "SELECT note FROM event WHERE id=?", (eid,)) if eid else None
    if not ev or not text or text in (ev.get("note") or ""):
        return
    base = (ev.get("note") or "").strip()
    conn.execute("UPDATE event SET note=? WHERE id=?",
                 (f"{base} · {text}" if base else text, eid))
    conn.commit()


@app.post("/api/sync/pull")
def sync_pull(payload: dict = Body(...), conn=Depends(get_db)):
    gid = int(payload.get("group_id") or 0)
    link = (payload.get("input") or "").strip()
    src = one(conn, "SELECT * FROM source_account WHERE group_id=?", (gid,)) if gid else None
    if not link and src:
        link = src["nav_mblogid"] or ""
    if not link:
        raise HTTPException(400, "缺少微博链接")
    mblogid = weibo.normalize_id(link)
    if not mblogid:
        raise HTTPException(400, "无法识别微博链接")
    try:
        post = weibo.fetch_post(mblogid)
    except weibo.WeiboError as e:
        raise HTTPException(502, f"抓取失败：{e}")

    text = post["text"]
    kind = payload.get("kind") or (
        "nav" if weibo.looks_like_nav(text) else "event" if weibo.looks_like_event(text) else "")
    if not kind:
        # 正则没认出来，让模型判断一次（写法太野的导航博基本都在这条路径上）
        kind = llm.classify(text) if llm.available() else ""
    if kind not in ("nav", "event"):
        raise HTTPException(400, "这条微博里没认出成员名单或活动信息")
    if not gid:
        raise HTTPException(400, "先选择要同步到哪个团体")

    parsed, engine = _parse_post(text, kind)
    post_id = _post_row(conn, post, kind, parsed)
    batch = uuid.uuid4().hex[:12]

    if kind == "nav":
        made = _collect_nav(conn, gid, parsed, post_id, batch)
        conn.execute("""UPDATE source_account SET last_sync_at=?,
                          screen_name=COALESCE(NULLIF(?,''), screen_name),
                          uid=COALESCE(NULLIF(?,''), uid)
                        WHERE group_id=?""", (_now(), post["screen_name"], post["uid"], gid))
        conn.commit()
    else:
        made = _collect_event(conn, gid, parsed, post_id, batch, post["screen_name"])

    drafts = [_draft_view(r) for r in
              rows(conn, "SELECT * FROM sync_draft WHERE batch=? ORDER BY id", (batch,))]
    return {
        "batch": batch, "kind": kind, "created": made,
        "post": {"mblogid": post["mblogid"], "screen_name": post["screen_name"],
                 "posted_at": _wb_time(post["created_at"]), "url": post["url"],
                 "words": len(post["text"])},
        "warnings": parsed.get("warnings", []),
        "engine": engine,
        "drafts": drafts,
    }


@app.get("/api/sync/pending")
def sync_pending(group_id: int | None = None, conn=Depends(get_db)):
    """待确认草稿。带 group_id 时只返回该团体的（团体页看别人的成员是错的）。"""
    if group_id:
        rs = rows(conn, """SELECT * FROM sync_draft
                           WHERE status='pending' AND group_id=?
                           ORDER BY id DESC LIMIT 200""", (group_id,))
    else:
        rs = rows(conn, "SELECT * FROM sync_draft WHERE status='pending' ORDER BY id DESC LIMIT 200")
    return [_draft_view(r) for r in rs]


@app.post("/api/sync/drop")
def sync_drop(payload: dict = Body(...), conn=Depends(get_db)):
    ids = [int(i) for i in (payload.get("ids") or [])]
    if not ids:
        return {"ok": True, "dropped": 0}
    q = ",".join("?" * len(ids))
    conn.execute(f"UPDATE sync_draft SET status='ignored' WHERE id IN ({q})", ids)
    conn.commit()
    return {"ok": True, "dropped": len(ids)}


def _apply_member(conn, gid: int, p: dict) -> None:
    name = (p.get("name") or "").strip()
    if not name or not gid:
        return
    bits = []
    if p.get("weibo"):
        bits.append(f'微博 @{p["weibo"]}')
    if p.get("note"):
        bits.append(str(p["note"]))
    note = " · ".join(bits) or None
    status = (p.get("status") or "").strip()

    hit = one(conn, "SELECT id FROM member WHERE name=?", (name,))
    if hit:
        mid = hit["id"]
        # 抓导航博时反查好的 uid / 微博号，成员缺哪样补哪样（已有的不覆盖）
        if p.get("weibo") or p.get("weibo_uid"):
            conn.execute("""UPDATE member SET
                              weibo_name = COALESCE(weibo_name, ?),
                              weibo_uid  = COALESCE(weibo_uid, ?)
                            WHERE id=?""", (p.get("weibo"), p.get("weibo_uid"), mid))
    else:
        data = {"name": name, "note": note}
        if status:
            data["status"] = status
        if p.get("weibo"):
            data["weibo_name"] = p["weibo"]
        if p.get("weibo_uid"):
            data["weibo_uid"] = p["weibo_uid"]
        mid = insert(conn, "member", data, MEMBER_FIELDS)

    if not one(conn, "SELECT id FROM membership WHERE group_id=? AND member_id=?", (gid, mid)):
        conn.execute("INSERT INTO membership (group_id, member_id, role) VALUES (?,?,?)",
                     (gid, mid, p.get("role") or None))
        conn.commit()


def _apply_event(conn, gid: int, p: dict, post_id: int | None) -> None:
    vid = ensure_venue(conn, None, p.get("venue_name") or p.get("venue"))
    if vid and p.get("address"):
        conn.execute("UPDATE venue SET address=COALESCE(NULLIF(address,''),?) WHERE id=?",
                     (p["address"], vid))
        conn.commit()
    eid = insert(conn, "event", {
        "date": p.get("date"), "title": p.get("title") or "未命名演出",
        "open_time": p.get("open_time"), "start_time": p.get("start_time"),
        "venue_id": vid, "note": _event_note(p),
    }, EVENT_FIELDS)
    conn.execute("UPDATE event SET source_post_id=? WHERE id=?", (post_id, eid))
    conn.commit()
    _attach_posters(conn, eid, post_id, "source")
    if gid:
        add_appearance(conn, eid, gid, 1)


def _apply_fill(conn, p: dict) -> None:
    eid = int(p.get("event_id") or 0)
    ev = one(conn, "SELECT * FROM event WHERE id=?", (eid,)) if eid else None
    if not ev:
        return
    patch: dict = {}
    for k in ("open_time", "start_time"):
        if not ev.get(k) and p.get(k):
            patch[k] = p[k]
    if p.get("address"):
        if ev.get("venue_id"):
            # 导航博先建的场地没有地址/坐标，详情博来了补上
            conn.execute("UPDATE venue SET address=COALESCE(NULLIF(address,''),?) WHERE id=?",
                         (p["address"], ev["venue_id"]))
            conn.commit()
        elif p.get("venue_name"):
            vid = ensure_venue(conn, None, p["venue_name"])
            if vid:
                patch["venue_id"] = vid
                conn.execute("UPDATE venue SET address=COALESCE(NULLIF(address,''),?) WHERE id=?",
                             (p["address"], vid))
                conn.commit()
    elif not ev.get("venue_id") and p.get("venue_name"):
        vid = ensure_venue(conn, None, p["venue_name"])
        if vid:
            patch["venue_id"] = vid
    # 导航博留下的是「城市 场地」占位名，详情博来了就换成正式标题
    vname = ""
    if ev.get("venue_id"):
        v = one(conn, "SELECT name FROM venue WHERE id=?", (ev["venue_id"],))
        vname = (v or {}).get("name", "") or ""
    city = p.get("city", "") or ""
    placeholders = {
        p.get("venue_name", ""), vname,
        f"{city} {p.get('venue_name', '')}".strip(), f"{city} {vname}".strip(),
    } - {""}
    cur_title = (ev.get("title") or "").strip()
    if p.get("title") and cur_title in placeholders and p["title"] != cur_title:
        patch["title"] = p["title"]

    extra = _event_note(p)
    base = (ev.get("note") or "").replace("来自导航博行程表，时间/票务待补", "").strip(" ·")
    if extra and extra not in base:      # 重复同步不叠加同一段备注
        patch["note"] = f"{base} · {extra}" if base else extra
    elif base != (ev.get("note") or ""):
        patch["note"] = base or None
    if not ev.get("source_post_id") and p.get("post_id"):
        patch["source_post_id"] = p["post_id"]
    if patch:
        update(conn, "event", eid, patch, EVENT_FIELDS + ("source_post_id",))
    _attach_posters(conn, eid, p.get("post_id") or None, "source")


@app.post("/api/sync/drafts/{draft_id}/verify")
def sync_verify(draft_id: int, payload: dict = Body(default={}), conn=Depends(get_db)):
    """识图里对不上库的名字，由人来定：新团体 / 已有团体的错字别名 / 某个已有个人 / 一段特别演出。

    不核验就不许写库（apply 会跳过 create=True 且没 verified 的草稿），
    避免把「Gara」「织织kaori」这种个人或错字再建出一堆重复团体。
    """
    d = one(conn, "SELECT * FROM sync_draft WHERE id=?", (draft_id,))
    if not d:
        raise HTTPException(404, "草稿不存在")
    if d["kind"] != "appearance":
        raise HTTPException(400, "只有参演草稿需要核验")
    p = _loads(d["payload"], {}) or {}
    gid = payload.get("group_id")
    mid = payload.get("member_id")
    if payload.get("special"):
        # 图上那一段根本不是团体 / 个人，而是一段特别的演出环节（生日 SP / 毕业 SP 之类）
        label = (payload.get("name") or p.get("group_name") or "").strip()
        if not label:
            raise HTTPException(400, "特别演出要有名称")
        tags = payload.get("sp_tags") or []
        p["is_special"] = True
        p["group_id"] = None
        p["group_name"] = label
        p["label"] = label
        p["create"] = False
        p["verified"] = True
        p.pop("color", None)
        if tags:
            p["sp_tags"] = ",".join(tags)
        note = "人工确认为特别演出「%s」" % label
    elif mid:
        # 图上是个人，且库里已经有这个人：直接关联成 solo，不再问建团
        m = one(conn, "SELECT id, name FROM member WHERE id=?", (int(mid),))
        if not m:
            raise HTTPException(400, "成员不存在")
        p["kind"] = "solo"
        p["member_id"] = m["id"]
        p["group_id"] = None
        p["group_name"] = m["name"]
        p["label"] = m["name"]
        p["create"] = False
        p["verified"] = True
        p.pop("color", None)
        note = "人工关联到个人「%s」" % m["name"]
    elif gid:
        g = one(conn, "SELECT id, name FROM idol_group WHERE id=?", (int(gid),))
        if not g:
            raise HTTPException(400, "团体不存在")
        p["group_id"] = g["id"]
        p["group_name"] = g["name"]
        p["create"] = False
        p["verified"] = True
        p.pop("color", None)
        note = "人工关联到「%s」" % g["name"]
    else:
        name = (payload.get("name") or p.get("group_name") or "").strip()
        if not name:
            raise HTTPException(400, "新团体要有名字")
        dup = one(conn, "SELECT id FROM idol_group WHERE name=?", (name,))
        p["group_id"] = None
        p["group_name"] = name
        p["create"] = True
        p["verified"] = True
        note = ("人工确认新团体「%s」" % name) if not dup else \
            ("库里已有同名团体「%s」，写入会直接用它" % name)
    conn.execute("UPDATE sync_draft SET payload=?, note=? WHERE id=?",
                 (json.dumps(p, ensure_ascii=False), note, draft_id))
    conn.commit()
    drafts = [_draft_view(r) for r in
              rows(conn, "SELECT * FROM sync_draft WHERE batch=? ORDER BY id", (d["batch"],))]
    return {"ok": True, "drafts": drafts}


@app.post("/api/sync/apply")
def sync_apply(payload: dict = Body(...), conn=Depends(get_db)):
    ids = [int(i) for i in (payload.get("ids") or [])]
    if not ids:
        return {"ok": True, "applied": 0}
    q = ",".join("?" * len(ids))
    done = 0
    skipped = 0
    touched: set[int] = set()
    for d in rows(conn, f"SELECT * FROM sync_draft WHERE id IN ({q}) AND status='pending'", ids):
        p = _loads(d["payload"], {}) or {}
        if d["kind"] == "appearance" and p.get("create") and not p.get("verified"):
            skipped += 1        # 库里没有的团体/个人，先人工核验再写
            continue
        try:
            if d["kind"] == "member":
                _apply_member(conn, d["group_id"], p)
            elif d["kind"] == "event":
                _apply_event(conn, d["group_id"], p, d["source_post_id"])
            elif d["kind"] == "event_fill":
                _apply_fill(conn, p)
            elif d["kind"] == "appearance":
                _apply_appearance(conn, p)
                if p.get("event_id"):
                    touched.add(int(p["event_id"]))
            elif d["kind"] == "event_patch":
                _apply_event_patch(conn, p)
            elif d["kind"] == "event_note":
                _apply_note(conn, p)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"第 {d['id']} 条写入失败：{e}")
        conn.execute("UPDATE sync_draft SET status='applied' WHERE id=?", (d["id"],))
        conn.commit()
        done += 1
    for eid in touched:
        _sort_by_time(conn, eid)
        _renumber(conn, eid)
    return {"ok": True, "applied": done, "skipped": skipped}


@app.post("/api/sources")
def bind_source(payload: dict = Body(...), conn=Depends(get_db)):
    gid = int(payload.get("group_id") or 0)
    require(conn, "idol_group", gid, "团体")
    uid = str(payload.get("uid") or "").strip()
    nav = weibo.normalize_id(payload.get("nav") or "") or None
    if uid:
        conn.execute("UPDATE idol_group SET weibo_uid=NULL WHERE weibo_uid=? AND id<>?", (uid, gid))
        conn.execute("UPDATE idol_group SET weibo_uid=? WHERE id=?", (uid, gid))
    conn.execute("""INSERT INTO source_account (group_id,uid,screen_name,nav_mblogid)
                    VALUES (?,?,?,?)
                    ON CONFLICT(group_id) DO UPDATE SET
                      uid=excluded.uid,
                      screen_name=COALESCE(NULLIF(excluded.screen_name,''), source_account.screen_name),
                      nav_mblogid=COALESCE(NULLIF(excluded.nav_mblogid,''), source_account.nav_mblogid)""",
                 (gid, uid, payload.get("screen_name") or "", nav))
    conn.commit()
    return one(conn, "SELECT * FROM source_account WHERE group_id=?", (gid,))


@app.delete("/api/sources/{group_id}")
def unbind_source(group_id: int, conn=Depends(get_db)):
    conn.execute("DELETE FROM source_account WHERE group_id=?", (group_id,))
    conn.commit()
    return {"ok": True}


# ---------------- 微博账号池（设置页） ----------------
# 一个账号一行 Cookie；抓取时按池里顺序轮着用，失败换下一个（见 weibo._with_account）。
# Cookie 只存服务端，接口一律脱敏返回 —— 前端只看得到字段名和 SUB 末四位。

def _clean_cookie(raw) -> str:
    """把浏览器里复制来的一整串收拾干净：去 Cookie: 前缀、换行变空格、分号后补空格。"""
    s = str(raw or "").strip()
    s = re.sub(r"^(?:cookie|set-cookie)\s*[:：]\s*", "", s, flags=re.I)
    s = re.sub(r"\s*\n+\s*", " ", s)
    s = re.sub(r";\s*", "; ", s)
    return s.strip()


def _mask_cookie(cookie: str) -> dict:
    cookie = (cookie or "").strip()
    pairs = [kv.strip() for kv in cookie.split(";") if "=" in kv]
    names = [kv.split("=", 1)[0].strip() for kv in pairs]
    sub = next((kv.split("=", 1)[1] for kv in pairs
                if kv.split("=", 1)[0].strip() == "SUB"), "")
    return {"len": len(cookie), "fields": names[:8], "has_sub": bool(sub),
            "tail": sub[-4:] if len(sub) >= 4 else ""}


def _acc_view(rec: dict) -> dict:
    return {"id": rec["id"], "name": rec.get("name") or f"账号 {rec['id']}",
            "enabled": bool(rec.get("enabled")), "status": rec.get("status") or "unknown",
            "ok_at": rec.get("ok_at"), "fail_at": rec.get("fail_at"),
            "reason": rec.get("fail_reason"),
            "ok_count": rec.get("ok_count") or 0, "fail_count": rec.get("fail_count") or 0,
            "last_used_at": rec.get("last_used_at"),
            "cookie": _mask_cookie(rec.get("cookie") or "")}


def _probe_account(conn, acc_id: int, scope: str = "full") -> dict:
    """实测这个账号，并按结果更新状态（可用 / 失败 + 原因）。"""
    rec = one(conn, "SELECT * FROM weibo_account WHERE id=?", (acc_id,))
    if not rec:
        raise HTTPException(404, "账号不存在")
    res = weibo.probe_cookie(rec["cookie"], scope=scope)
    stamp = res.get("at") or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if res.get("login"):
        conn.execute("UPDATE weibo_account SET status='ok', ok_at=?, fail_reason=NULL "
                     "WHERE id=?", (stamp, acc_id))
    else:
        bad = next((c for c in res.get("checks") or [] if not c.get("ok")), {})
        reason = f"{bad.get('label', '检测失败')}：{bad.get('detail', '')}".strip("：")[:200]
        conn.execute("UPDATE weibo_account SET status='fail', fail_at=?, fail_reason=? "
                     "WHERE id=?", (stamp, reason, acc_id))
    conn.commit()
    weibo.load_accounts(force=True)
    return res


def _weibo_summary(conn) -> dict:
    """账号池概览 + 现在会先用到谁；前端设置页顶部那行字就靠它。"""
    accs = rows(conn, "SELECT * FROM weibo_account ORDER BY id")
    enabled = [a for a in accs if a["enabled"]]
    pool = weibo.load_accounts(force=True)
    # 只有「可用 / 未验证」的头号账号才算下一个；全是失败的话实际会直接退回匿名
    nxt = None
    if pool and pool[0].get("status") in ("ok", "unknown"):
        nxt = {"id": pool[0]["id"], "name": pool[0].get("name") or f"账号 {pool[0]['id']}"}
    try:
        cache = json.loads(weibo.COOKIE_CACHE.read_text(encoding="utf-8"))
        visitor_age = round((time.time() - float(cache.get("ts") or 0)) / 3600, 1)
    except Exception:  # noqa: BLE001
        visitor_age = None
    return {"total": len(accs), "enabled": len(enabled),
            "ok": sum(1 for a in enabled if a["status"] == "ok"),
            "fail": sum(1 for a in enabled if a["status"] == "fail"),
            "next": nxt,
            "manual_file": weibo.MANUAL_COOKIE.exists(),
            "visitor_age_h": visitor_age,
            "visitor_ttl_h": round(weibo.COOKIE_TTL / 3600, 1)}


@app.get("/api/weibo/accounts")
def weibo_account_list(conn=Depends(get_db)):
    return {"items": [_acc_view(r) for r in rows(conn, "SELECT * FROM weibo_account ORDER BY id")],
            "summary": _weibo_summary(conn)}


@app.post("/api/weibo/accounts")
def weibo_account_add(payload: dict = Body(...), conn=Depends(get_db)):
    cookie = _clean_cookie(payload.get("cookie"))
    if not cookie:
        raise HTTPException(400, "请粘贴微博 Cookie")
    if "SUB=" not in cookie:
        raise HTTPException(400, "这不像微博 Cookie：至少要包含 SUB=，且是浏览器里整串复制")
    name = (payload.get("name") or "").strip() or None
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cur = conn.execute("""INSERT INTO weibo_account (name, cookie, enabled, status, created_at)
                          VALUES (?,?,?,'unknown',?)""",
                       (name, cookie, 0 if payload.get("enabled") is False else 1, stamp))
    conn.commit()
    acc_id = cur.lastrowid
    weibo.load_accounts(force=True)
    probe = _probe_account(conn, acc_id) if payload.get("test", True) else None
    return {"ok": True, "id": acc_id, "probe": probe}


@app.patch("/api/weibo/accounts/{acc_id}")
def weibo_account_patch(acc_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    require(conn, "weibo_account", acc_id, "微博账号")
    sets: list[str] = []
    vals: list = []
    if "name" in payload:
        sets.append("name=?")
        vals.append((payload.get("name") or "").strip() or None)
    if "enabled" in payload:
        sets.append("enabled=?")
        vals.append(1 if payload.get("enabled") else 0)
    cookie_changed = False
    raw_cookie = _clean_cookie(payload.get("cookie"))
    if raw_cookie:
        if "SUB=" not in raw_cookie:
            raise HTTPException(400, "这不像微博 Cookie：至少要包含 SUB=")
        sets.append("cookie=?")
        vals.append(raw_cookie)
        sets.append("status='unknown'")
        cookie_changed = True
    if sets:
        conn.execute(f"UPDATE weibo_account SET {','.join(sets)} WHERE id=?", vals + [acc_id])
        conn.commit()
        weibo.load_accounts(force=True)
    probe = _probe_account(conn, acc_id) if (cookie_changed and payload.get("test", True)) else None
    return {"ok": True, "probe": probe}


@app.delete("/api/weibo/accounts/{acc_id}")
def weibo_account_delete(acc_id: int, conn=Depends(get_db)):
    require(conn, "weibo_account", acc_id, "微博账号")
    conn.execute("DELETE FROM weibo_account WHERE id=?", (acc_id,))
    conn.commit()
    weibo.load_accounts(force=True)
    return {"ok": True}


@app.post("/api/weibo/accounts/{acc_id}/test")
def weibo_account_test(acc_id: int, conn=Depends(get_db)):
    return {"ok": True, "probe": _probe_account(conn, acc_id)}


@app.get("/api/weibo/health")
def weibo_health(conn=Depends(get_db)):
    """不联网的概览：账号池状态 + 匿名 visitor 缓存多旧了。"""
    return _weibo_summary(conn)


@app.post("/api/weibo/health/probe")
def weibo_health_probe(conn=Depends(get_db)):
    """逐个账号真打一次微博，再给一份总体结论。

    以前只测池里第一个号：实测「能读资料 / 能搜索、但翻不了时间线」的号很常见
    （mymblog 回 ok=-100），只测一个会得出「全是绿的」的假象。现在每个号都测，
    并且把「能不能翻时间线」写回账号状态，抓取时自然就跳过不通的号。
    """
    pool = rows(conn, "SELECT * FROM weibo_account WHERE enabled=1 ORDER BY id")
    accounts: list[dict] = []
    best = None
    for rec in pool:
        res = _probe_account(conn, rec["id"], scope="login")
        tl = next((c for c in res.get("checks") or [] if c.get("key") == "timeline"), {})
        accounts.append({"id": rec["id"], "name": rec.get("name") or f"账号 {rec['id']}",
                         "login": bool(res.get("login")),
                         "detail": tl.get("detail") or "", "at": res.get("at") or ""})
        if res.get("login") and best is None:
            best = (rec, res)

    if best:
        rec, res = best
        src = f"账号池 · {rec.get('name') or ('账号 %s' % rec['id'])}"
        cookie = rec["cookie"]
    else:
        rec, res = None, None
        if weibo.MANUAL_COOKIE.exists():
            src = "手工 Cookie 文件"
            try:
                cookie = weibo.MANUAL_COOKIE.read_text(encoding="utf-8").strip()
            except OSError:
                cookie = ""
        else:
            src = "匿名 visitor"
            try:
                cookie = weibo.visitor_cookie()
            except weibo.WeiboError as e:
                return {"login": False, "source": src, "accounts": accounts,
                        "checks": [{"key": "cookie", "label": "领 visitor Cookie", "ok": False,
                                    "detail": str(e)}], "at": "", "summary": _weibo_summary(conn)}

    # 选中的号再完整跑一遍四项，设置页那张「抓取能力体检」四行都靠它
    out = weibo.probe_cookie(cookie, scope="full")
    out["source"] = src
    out["accounts"] = accounts
    out["can_crawl"] = sum(1 for a in accounts if a["login"])
    out["summary"] = _weibo_summary(conn)
    return out


# ---------- 主办方账号池 ----------
# 一场拼盘/系列活动的官宣只由主办方发。锁定几个主办号，比逐场搜关键词可靠：
# 关键词搜索实测 6 场里只有 1 场能直接搜到官宣博，而按主办号翻时间线是 100% 覆盖。

def _src_view(r) -> dict:
    return {"id": r["id"], "name": r["name"], "uid": r["uid"],
            "screen_name": r["screen_name"], "kind": r["kind"], "series": r["series"],
            "note": r["note"], "enabled": bool(r["enabled"]),
            "last_crawl_at": r["last_crawl_at"], "created_at": r["created_at"]}


@app.get("/api/weibo/sources")
def weibo_source_list(conn=Depends(get_db)):
    return {"items": [_src_view(r) for r in
                      rows(conn, "SELECT * FROM weibo_source ORDER BY kind, id")]}


@app.post("/api/weibo/sources")
def weibo_source_add(payload: dict = Body(...), conn=Depends(get_db)):
    """加一个抓取源。只给 uid 也行：昵称、简介去微博现查一次补上。"""
    uid = str(payload.get("uid") or "").strip()
    if not uid.isdigit():
        raise HTTPException(400, "uid 要是纯数字（从 https://weibo.com/u/xxxx 里取）")
    hit = one(conn, "SELECT * FROM weibo_source WHERE uid=?", (uid,))
    if hit and not payload.get("overwrite"):
        raise HTTPException(409, f"这个 uid 已经在池里：{hit['name']}")

    name = (payload.get("name") or "").strip()
    screen_name, desc = "", ""
    if not name or payload.get("fetch"):
        try:
            p = weibo.fetch_profile(uid)
            screen_name = p.get("screen_name") or ""
            desc = p.get("description") or ""
            name = name or screen_name or uid
        except weibo.WeiboError as e:
            if not name:
                raise HTTPException(502, f"查不到这个 uid 的昵称：{e}")
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    vals = (name, uid, screen_name, (payload.get("kind") or "organizer").strip(),
            (payload.get("series") or "").strip() or None,
            (payload.get("note") or desc or "").strip() or None,
            0 if payload.get("enabled") is False else 1, stamp)
    if hit:
        conn.execute("""UPDATE weibo_source SET name=?, uid=?, screen_name=?, kind=?, series=?,
                        note=?, enabled=?, created_at=COALESCE(created_at, ?) WHERE id=?""",
                     vals + (hit["id"],))
    else:
        conn.execute("""INSERT INTO weibo_source
                        (name, uid, screen_name, kind, series, note, enabled, created_at)
                        VALUES (?,?,?,?,?,?,?,?)""", vals)
    conn.commit()
    return {"ok": True, "item": _src_view(one(conn, "SELECT * FROM weibo_source WHERE uid=?", (uid,)))}


@app.patch("/api/weibo/sources/{src_id}")
def weibo_source_patch(src_id: int, payload: dict = Body(...), conn=Depends(get_db)):
    require(conn, "weibo_source", src_id, "抓取源")
    sets, vals = [], []
    for key, col in (("name", "name"), ("series", "series"), ("note", "note")):
        if key in payload:
            sets.append(f"{col}=?")
            vals.append((payload.get(key) or "").strip() or None)
    if "enabled" in payload:
        sets.append("enabled=?")
        vals.append(1 if payload.get("enabled") else 0)
    if sets:
        conn.execute(f"UPDATE weibo_source SET {','.join(sets)} WHERE id=?", vals + [src_id])
        conn.commit()
    return {"ok": True, "item": _src_view(one(conn, "SELECT * FROM weibo_source WHERE id=?", (src_id,)))}


@app.delete("/api/weibo/sources/{src_id}")
def weibo_source_delete(src_id: int, conn=Depends(get_db)):
    require(conn, "weibo_source", src_id, "抓取源")
    conn.execute("DELETE FROM weibo_source WHERE id=?", (src_id,))
    conn.commit()
    return {"ok": True}


# 静态目录要在 import 时就存在（mount 在模块级执行，早于 init_db）
for _d in (DATA_DIR, PHOTO_DIR, POSTER_DIR):
    _d.mkdir(parents=True, exist_ok=True)

app.mount("/photos", StaticFiles(directory=PHOTO_DIR), name="photos")
app.mount("/posters", StaticFiles(directory=POSTER_DIR), name="posters")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _asset_version() -> str:
    """按静态文件的最新修改时间生成版本号，改了前端浏览器就会重新拉。"""
    stamp = 0
    for name in ("app.js", "style.css", "index.html"):
        try:
            stamp = max(stamp, int((STATIC_DIR / name).stat().st_mtime))
        except OSError:
            pass
    return str(stamp)


@app.get("/")
def index():
    # 页面本身不缓存，脚本 / 样式带上 __V__ 版本号（见 index.html）
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8").replace("__V__", _asset_version())
    return HTMLResponse(html, headers={"Cache-Control": "no-store, must-revalidate"})


# ---------- ievent 批量补录 ----------
# 三张清单（待补场次 / 待建团 / 可导入环节）+ 一个「应用勾选」的入口。
# 具体逻辑在 sync_ievent.py，这里只做转发，保持 app.py 不继续膨胀。

@app.get("/api/ievent/report")
def ievent_report(conn=Depends(get_db)):
    import sync_ievent
    return sync_ievent.report(conn)


@app.post("/api/ievent/apply")
def ievent_apply(payload: dict = Body(...), conn=Depends(get_db)):
    import sync_ievent
    try:
        return sync_ievent.apply_selection(
            conn,
            groups=[str(x) for x in (payload.get("groups") or [])],
            events=[int(x) for x in (payload.get("events") or [])],
            imports=[int(x) for x in (payload.get("imports") or [])],
        )
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"应用失败：{e}") from e


# `/import` 页面已于 2026-11-25 关闭：2026 年的偶活已补齐，日常不再需要这个入口。
# 接口和 sync_ievent.py 都留着，以后要补别的年份直接跑 CLI（--crawl/--match/--report）。


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--seed", action="store_true", help="写入演示数据后退出")
    args = ap.parse_args()
    init_db()
    if args.seed:
        import seed
        seed.run()
        return
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
