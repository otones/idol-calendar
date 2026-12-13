"""2026 年偶活底表导入（来源：2025地偶 副本.xlsx 工作表「活动」）。

只做两件事：
  1. 归并 venue 表里重复的场地（echo 6 条、joiu 2 条、工联 2 条）
  2. 把 2026 年「是否参加 = 是」且有活动名的场次建成 event + event_ticket

不碰 appearance / attendance / setlist —— 环节与曲目另有来源。
幂等：按「日期 + 标题」比对已有 event，已存在的跳过；可重复运行。

用法：
  python import_2026.py            # dry-run，只打印计划
  python import_2026.py --apply    # 真正写库（先自动备份 data/idol.db）
  python import_2026.py --rollback # 按 data/import_2026_ids.json 删除本脚本插入的 event
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import sys
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB = BASE / "data" / "idol.db"
IDS_FILE = BASE / "data" / "import_2026_ids.json"

# ---------- 1. 场地归并 ----------
# 保留项：目标 id。名字统一成玩家日常叫法。
VENUE_MERGE = {
    # echo / EchoSpace / ECHO SPACE 六条 → 一条
    3: 10, 9: 10, 11: 10, 12: 10, 20: 10,
    # JOIU咖啡 / joiu咖啡 → 一条
    14: 1,
    # 工联CC 3F / 工联 City Center → 一条
    21: 18,
}
VENUE_RENAME = {10: "ECHO SPACE", 18: "工联CC"}

# xlsx 里的场地写法 → 归并后的场地名（None 表示新建）
VENUE_ALIAS = {
    "echo": "ECHO SPACE",
    "ECHO": "ECHO SPACE",
    "GDX": "GDX",
    "IN88": "IN88",
    "大悦城": "杭州市大悦城",
    "Beach No.11": "Beach No.11",
    "迷笛": "迷笛Live",
    "中南乐游城": "中南乐游城",
    "武林广场": "武林广场",
    "楚翘城1701": "1701",
    "工联CC": "工联CC",
    "瞬MATATAKI": "瞬MATATAKI",
    "E.T.A": "E.T.A演艺活动中心",
    "JOIU咖啡": "JOIU咖啡",
}

# ---------- 2. 场次数据 ----------
# (日期, 标题, 场地原文, 票价, 活动编码, 备注)
# 来源：xlsx 2026 年「是」的 56 行，去掉 2 行没有活动名的孤儿记录（09-27、10-02 西安）。
# 编码按源表原样保留（表里 3 处位数错误、1 处重复、5 处与日期不符，不擅自改）。
SHOWS = [
    ("2026-01-02", "偶像乌托邦 Air live Vol.41", "echo", 108, "0571260102-Air", ""),
    ("2026-01-10", "偶像乌托邦 Air live Vol.42", "echo", 88, "0571260110-Air", ""),
    ("2026-01-11", "偶像乌托邦 Air live Vol.43", "echo", 88, "0571260111-Air", ""),
    ("2026-01-11", "偶像心跳 Vol.01", "IN88", 0, "0571260111-XYZ", ""),
    ("2026-01-17", "偶像乌托邦 Air live Vol.44", "Beach No.11", 0, "0571260117-Air", ""),
    ("2026-01-24", "Idol♡Smile☆!!! FES. VOL.1", "GDX", 78, "0571260124-ISF", ""),
    ("2026-02-01", "偶像乌托邦 Air live Vol.45", "Beach No.11", 108, "0571260201-Air", ""),
    ("2026-02-07", "大悦城无料演出 Vol.05", "大悦城", 0, "0571260207-DYC", ""),
    ("2026-02-07", "LINK0571 ◆ 谷多星 Vol.22", "GDX", 58, "0571260207-LML", ""),
    ("2026-02-08", "偶像乌托邦 Air live Vol.46", "Beach No.11", 108, "0571260208-Air", ""),
    ("2026-02-23", "大悦城无料演出 Vol.06", "大悦城", 0, "0571260223-DYC", ""),
    ("2026-03-01", "LINK0571 ◆ 谷多星 Vol.23", "GDX", 78, "0571260301-LML", ""),
    ("2026-03-08", "LINK0571 ◆ 谷多星 Vol.24", "GDX", 68, "0571260308-LML", ""),
    ("2026-03-08", "大悦城无料演出 Vol.07", "大悦城", 0, "0571260308-DYC", ""),
    ("2026-03-14", "偶像乌托邦 Air live Vol.47", "echo", 88, "0571260314-Air", ""),
    ("2026-03-15", "偶像乌托邦 Air live Vol.48", "echo", 108, "0571260315-Air", ""),
    ("2026-03-22", "LINK0571 ◆ 谷多星 Vol.25", "GDX", 68, "0571260322-LML",
     "生日SP：CutieHoney!!!-小鱼"),
    ("2026-01-11", "偶像心跳☆文化节2.0", "IN88", 0, "0571260329-XYZ", "编码日期与日期列不符，按源表保留"),
    ("2026-04-05", "LINK0571 ◆ 谷多星 Vol.27", "GDX", 68, "0571260405-LML",
     "毕业SP：kki_ixx 木凉子/鱼干/栗子烧/小厘/草花 5 人毕业；团体 kki-ixx 终结"),
    ("2026-04-11", "桃夢心缬", "echo", 0, "0571260411-LML",
     "新披露团：恋星（7 人）；新体制：NEKOMIMI、玻璃纱星；生日SP：砂糖心跳-桃沢"),
    ("2026-04-12", "LINK0571 ◆ 谷多星 Vol.28", "GDX", 0, "0571260412-LML", ""),
    ("2026-04-18", "大悦城无料演出 Vol.08", "大悦城", 0, "0571260418-DYC", ""),
    ("2026-04-19", "LINK0571 Vol.29", "GDX", 0, "0571260419-LML", ""),
    ("2026-04-25", "LINK0571 Vol.30 ◆ 织织生日sp", "GDX", 90, "0571260425-LML", "生日SP：织织"),
    ("2026-04-26", "大悦城无料演出 Vol.09", "大悦城", 0, "0571260426-DYC", ""),
    ("2026-05-16", "大悦城无料演出 Vol.10", "大悦城", 0, "0571260516-DYC", ""),
    ("2026-05-23", "LINK0571xCallingFes Vol.31", "迷笛", 80, "0571260523-DYC", "编码后缀与系列不符，按源表保留"),
    ("2026-05-24", "LINK0571 Vol.32", "Beach No.11", 0, "0571260524-LML", ""),
    ("2026-05-30", "愛の言葉", "echo", 0, "0571260530-LML", ""),
    ("2026-05-31", "偶像心跳☆文化节3.0", "IN88", 0, "0571260531-XYZ", ""),
    ("2026-06-06", "LINK0571 Vol.33", "echo", 0, "0571260606-LML", ""),
    ("2026-06-14", "偶像乌托邦 Air live Vol.50", "Beach No.11", 88, "0571260614-Air",
     "新披露团：逆光告白 LumiLove（5 人）"),
    ("2026-06-19", "LINK0571 Vol.34.5 公开排练", "Beach No.11", 0, "0571260619-LML",
     "毕业SP：砂糖心跳-饭饭"),
    ("2026-06-20", "Starling椋鸟镜辉 OM Vol.2", "echo", 288, "0571260620-1M", ""),
    ("2026-06-21", "偶像乌托邦 Air live Vol.51", "中南乐游城", 0, "0571260621-Air", ""),
    ("2026-06-27", "夏日来信 | 知&然&lo联合生日SP", "Beach No.11", 0, "0571260627-LML",
     "生日SP：知 / 然 / lo"),
    ("2026-07-04", "桃味天际", "echo", 0, "0571260704-GQ", ""),
    ("2026-07-05", "桃味天际 minilive", "echo", 0, "0571260705-GQ", ""),
    ("2026-07-05", "怪奇大作戰 CODE", "Beach No.11", 0, "0571260705-LML", ""),
    ("2026-07-18", "CallingFes vol.3", "Beach No.11", 78, "0571260718-LML", ""),
    ("2026-07-19", "偶像乌托邦 Air live Vol.52", "Beach No.11", 88, "0571260719-Air", ""),
    ("2026-07-26", "杭州DU地隅次元音乐派对", "武林广场", 0, "0571260726-XYZ", ""),
    ("2026-08-01", "偶像乌托邦 Air live Vol.53", "echo", 0, "0571260801-Air", ""),
    ("2026-08-16", "LINK0571联合生日SP", "迷笛", 158, "0571260816-LML", "生日SP（联合）"),
    ("2026-08-30", "LINK0571 Vol.35", "迷笛", 158, "0571260830-LML", ""),
    ("2026-09-05", "LINK0571 Vol.36", "echo", 0, "0571260905-LML", ""),
    ("2026-09-06", "偶像乌托邦 Air live Vol.54", "迷笛", 148, "0571260906-Air", ""),
    ("2026-09-12", "「乌鸦的呓语」千纪子生日SP", "楚翘城1701", 108, "0571260912-BPM",
     "南京；生日SP：千纪子"),
    ("2026-09-25", "星耀偶像计划 Live次元派对", "工联CC", 0, "0571260925-CC", ""),
    ("2026-09-26", "LINK0571联合生日SP 星夜回响 Vol.37", "迷笛", 128, "0571260926-LML",
     "生日SP（联合）"),
    ("2026-10-11", "Idol♡Smile☆!!! FES. VOL.4", "echo", 0, "", ""),
    ("2026-10-17", "大悦城无料演出 Vol.16", "大悦城", 0, "", ""),
    ("2026-10-24", "偶像心跳☆闪耀日 Vol.1.0", "瞬MATATAKI", 0, "0571261024-XYZ", ""),
    ("2026-10-25", "Idol♡Smile☆!!! FES. VOL.5", "E.T.A", 78, "0571261025-LML", ""),
]

BATCH = "imp2026"

# 同场地同日期的不同标题，多半是同一场的两种叫法（大悦城商场活动 / Aniidol 拼盘）
SAME_PLACE_STOP = re.compile(r"无料|Aniidol|拼盘", re.I)


def norm(s: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]", "", str(s or "").lower())


def similar(a: str, b: str) -> bool:
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    return na == nb or SequenceMatcher(None, na, nb).ratio() >= 0.78


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def merge_venues(conn: sqlite3.Connection, apply: bool) -> list[str]:
    log: list[str] = []
    for src, dst in VENUE_MERGE.items():
        s = conn.execute("SELECT * FROM venue WHERE id=?", (src,)).fetchone()
        d = conn.execute("SELECT * FROM venue WHERE id=?", (dst,)).fetchone()
        if not s or not d:
            continue
        n = conn.execute("SELECT COUNT(*) FROM event WHERE venue_id=?", (src,)).fetchone()[0]
        log.append(f"  场地 #{src} {s['name']!r} → #{dst} {d['name']!r}（{n} 场引用）")
        if apply:
            conn.execute("UPDATE event SET venue_id=? WHERE venue_id=?", (dst, src))
            conn.execute("DELETE FROM venue WHERE id=?", (src,))
    for vid, name in VENUE_RENAME.items():
        v = conn.execute("SELECT name FROM venue WHERE id=?", (vid,)).fetchone()
        if v and v["name"] != name:
            log.append(f"  场地 #{vid} 改名 {v['name']!r} → {name!r}")
            if apply:
                conn.execute("UPDATE venue SET name=? WHERE id=?", (name, vid))
    if apply:
        conn.commit()          # 先把归并落盘，否则后续写入会撞 database is locked
    return log


def plan(conn: sqlite3.Connection) -> tuple[list[dict], list[dict]]:
    """返回 (要新建的, 判为重复而跳过的)。"""
    existing = conn.execute("""
        SELECT e.id, e.date, e.title, v.name AS venue
        FROM event e LEFT JOIN venue v ON v.id = e.venue_id""").fetchall()
    venues = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM venue")}

    new: list[dict] = []
    dup: list[dict] = []
    seen: dict[tuple[str, str], int] = {}      # 本批次内也去重（同日同标题只留一条）

    for date, title, vraw, price, code, extra in SHOWS:
        vname = VENUE_ALIAS.get(vraw, vraw)
        hit = None
        for e in existing:
            if e["date"] != date:
                continue
            if similar(e["title"], title):
                hit = {"id": e["id"], "title": e["title"], "why": "标题相似"}
                break
            # 同一天同场地，且至少一方是商场活动 / 拼盘这类泛称 → 大概率同一场
            if (e["venue"] and vname and norm(e["venue"]) == norm(vname)
                    and (SAME_PLACE_STOP.search(e["title"] or "") or SAME_PLACE_STOP.search(title))):
                hit = {"id": e["id"], "title": e["title"], "why": "同日同场地的同类活动"}
                break
        if hit:
            dup.append({"date": date, "title": title, **hit})
            continue
        key = (date, norm(title))
        if key in seen:
            dup.append({"date": date, "title": title, "id": seen[key], "why": "本次重复"})
            continue

        new.append({
            "date": date, "title": title, "venue": vname,
            "venue_exists": vname in venues, "price": price, "code": code, "extra": extra,
        })
    return new, dup


def run(apply: bool) -> None:
    if not DB.exists():
        sys.exit(f"找不到数据库：{DB}")
    if apply:
        stamp = datetime.now().strftime("%m%d-%H%M")
        bak = DB.with_name(f"{DB.name}.bak-{BATCH}-{stamp}")
        shutil.copy2(DB, bak)
        print(f"已备份 → {bak.name}\n")

    conn = connect()
    print("【1】场地归并")
    for line in merge_venues(conn, apply):
        print(line)

    new, dup = plan(conn)

    print(f"\n【2】新增场次：{len(new)} 场（跳过 {len(dup)} 场）")
    for d in dup:
        print(f"  跳过 {d['date']} {d['title'][:34]:<34} ← 已有 #{d['id']} {d['title'][:26]}（{d['why']}）")

    by_venue: dict[str, int] = {}
    for n in new:
        by_venue[n["venue"]] = by_venue.get(n["venue"], 0) + 1
    print("\n  按场地：" + "、".join(f"{k}×{v}" for k, v in sorted(by_venue.items(), key=lambda x: -x[1])))
    new_venues = sorted({n["venue"] for n in new if not n["venue_exists"]})
    print(f"  需新建场地：{('、'.join(new_venues)) or '无'}")

    if not apply:
        print("\n" + "-" * 68)
        for n in new:
            price = "无料" if n["price"] == 0 else f"¥{n['price']}"
            print(f"  {n['date']}  {n['title'][:38]:<38} {n['venue']:<14} {price:<6} {n['code']}")
        print("-" * 68)
        print("\n这是 dry-run，没有写库。加 --apply 才真正导入。")
        return

    made: list[int] = []
    for n in new:
        vid = conn.execute("SELECT id FROM venue WHERE name=?", (n["venue"],)).fetchone()
        if vid:
            venue_id = vid[0]
        else:
            venue_id = conn.execute("INSERT INTO venue (name) VALUES (?)", (n["venue"],)).lastrowid
        note = " · ".join(x for x in [n["code"], n["extra"]] if x)
        eid = conn.execute(
            "INSERT INTO event (date, title, venue_id, note) VALUES (?,?,?,?)",
            (n["date"], n["title"], venue_id, note or None)).lastrowid
        if n["price"] is not None:
            conn.execute("""INSERT INTO event_ticket (event_id, label, price, currency, order_no)
                            VALUES (?,?,?,'CNY',1)""",
                         (eid, "无料" if n["price"] == 0 else "票价", str(n["price"])))
        made.append(eid)
    conn.commit()

    prev = []
    if IDS_FILE.exists():
        try:
            prev = json.loads(IDS_FILE.read_text(encoding="utf-8")).get(BATCH, [])
        except Exception:  # noqa: BLE001
            prev = []
    IDS_FILE.write_text(json.dumps({BATCH: prev + made}, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"\n已写入 {len(made)} 场，event id：{made[0]}–{made[-1]}")
    print(f"回滚用：python import_2026.py --rollback")


def rollback() -> None:
    if not IDS_FILE.exists():
        sys.exit("没有 ids 记录，无法回滚")
    ids = json.loads(IDS_FILE.read_text(encoding="utf-8")).get(BATCH, [])
    if not ids:
        sys.exit("ids 为空")
    conn = connect()
    q = ",".join("?" * len(ids))
    n = conn.execute(f"DELETE FROM event WHERE id IN ({q})", ids).rowcount
    conn.commit()
    IDS_FILE.write_text(json.dumps({BATCH: []}, ensure_ascii=False), encoding="utf-8")
    print(f"已删除 {n} 场")


if __name__ == "__main__":
    if "--rollback" in sys.argv:
        rollback()
    else:
        run("--apply" in sys.argv)
