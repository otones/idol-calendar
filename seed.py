"""演示数据。python app.py --seed"""
import sqlite3
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB_PATH = BASE / "data" / "idol.db"
SCHEMA = BASE / "schema.sql"

GROUPS = [
    ("星屑クレヨン", "ほしくずくれよん", "星屑蜡笔", "#D4537E", "2024-03-10"),
    ("夜行バス停下", "やこうばすていか", "夜行巴士站", "#1D9E75", "2024-08-02"),
    ("薄荷ハイウェイ", "はっかはいうぇい", "薄荷高速", "#BA7517", "2025-01-18"),
]

MEMBERS = [
    ("星屑クレヨン", ["小日向 みな", "白石 ゆら", "早川 つむぎ", "藤宮 あおい"]),
    ("夜行バス停下", ["佐倉 ねむ", "桐生 はる", "神谷 ひかり"]),
    ("薄荷ハイウェイ", ["七瀬 そら", "水城 りん"]),
]

SONGS = {
    "星屑クレヨン": ["クレヨン・ダイアリー", "透明な週末", "スターダスト・マーチ"],
    "夜行バス停下": ["終電前 ", "バス停のうた", "ミッドナイト・ブルー"],
    "薄荷ハイウェイ": ["薄荷", "ハイウェイ・ロマンス"],
}

COSTUMES = {
    "星屑クレヨン": ("1st 衣装 星空", "2024-05-01"),
    "夜行バス停下": ("1st 衣装 夜行", "2024-10-12"),
    "薄荷ハイウェイ": ("1st 衣装 薄荷", "2025-03-20"),
}


def run() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    if conn.execute("SELECT COUNT(*) FROM event").fetchone()[0]:
        print("库中已有演出数据，跳过 seed")
        return

    gid, mid, sid, cid = {}, {}, {}, {}
    for name, kana, alias, color, formed in GROUPS:
        cur = conn.execute(
            "INSERT INTO idol_group (name, kana, aliases, color, formed_on) VALUES (?,?,?,?,?)",
            (name, kana, f'["{alias}"]', color, formed))
        gid[name] = cur.lastrowid

    for group_name, names in MEMBERS:
        for i, n in enumerate(names):
            cur = conn.execute("INSERT INTO member (name) VALUES (?)", (n,))
            mid[n] = cur.lastrowid
            conn.execute(
                "INSERT INTO membership (group_id, member_id, role, joined_on) VALUES (?,?,?,?)",
                (gid[group_name], mid[n], "リーダー" if i == 0 else "メンバー", "2025-02-01"))

    for group_name, titles in SONGS.items():
        for t in titles:
            cur = conn.execute("INSERT INTO song (group_id, title) VALUES (?,?)", (gid[group_name], t.strip()))
            sid[(group_name, t.strip())] = cur.lastrowid

    for group_name, (cname, debut) in COSTUMES.items():
        cur = conn.execute("INSERT INTO costume (group_id, name, debut_on) VALUES (?,?,?)",
                           (gid[group_name], cname, debut))
        cid[group_name] = cur.lastrowid

    venues = [("池袋サンシャインシティ 噴水広場", "東京都豊島区東池袋3-1"),
              ("新宿マルイ 屋上", "東京都新宿区新宿3-30-13")]
    vid = {}
    for n, a in venues:
        vid[n] = conn.execute("INSERT INTO venue (name, address) VALUES (?,?)", (n, a)).lastrowid

    def add_event(date, title, open_t, start_t, venue, acts):
        eid = conn.execute("INSERT INTO event (date, title, open_time, start_time, venue_id) VALUES (?,?,?,?,?)",
                           (date, title, open_t, start_t, vid[venue])).lastrowid
        for i, g in enumerate(acts, start=1):
            aid = conn.execute("INSERT INTO appearance (event_id, group_id, order_no, costume_id) VALUES (?,?,?,?)",
                               (eid, gid[g], i, cid[g])).lastrowid
            roster = [m for gn, ms in MEMBERS if gn == g for m in ms]
            for m in roster:
                status = "absent" if (g == "星屑クレヨン" and m == "藤宮 あおい" and date == "2026-11-22") else "present"
                conn.execute("INSERT INTO attendance (appearance_id, member_id, status, reason) VALUES (?,?,?,?)",
                             (aid, mid[m], status, "体調不良" if status == "absent" else None))
            for j, song in enumerate(SONGS[g], start=1):
                conn.execute("INSERT INTO setlist (appearance_id, order_no, song_id) VALUES (?,?,?)",
                             (aid, j, sid[(g, song.strip())]))
        return eid

    add_event("2026-11-08", "アイドル甲子園 11月公演", "11:30", "12:00",
              "池袋サンシャインシティ 噴水広場", ["星屑クレヨン", "夜行バス停下", "薄荷ハイウェイ"])
    add_event("2026-11-15", "星屑クレヨン 定期公演 vol.14", "17:30", "18:00",
              "新宿マルイ 屋上", ["星屑クレヨン"])
    add_event("2026-11-22", "MIX UP LIVE!! vol.6", "12:30", "13:00",
              "池袋サンシャインシティ 噴水広場", ["夜行バス停下", "星屑クレヨン"])
    conn.commit()
    conn.close()
    print("演示数据已写入")


if __name__ == "__main__":
    run()
