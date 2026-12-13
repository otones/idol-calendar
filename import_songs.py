"""把歌曲清单（JSON）导进歌曲库。

清单字段：title / romaji / name_cn / singer / singer_romaji。
原唱如果能在 idol_group 的 name / aliases 里对上，就顺手写上 group_id，
这样团体页的「曲目库」也能看到这首歌；对不上的（AKB48、わーすた 这类外团）
只留 singer 文本。

幂等：同 (歌名, 原唱, 团体) 已存在就跳过，可以反复跑。

用法：python import_songs.py songs_seed.json [data/idol.db]
"""

import json
import sqlite3
import sys


def main(src: str, db: str) -> None:
    songs = json.load(open(src, encoding="utf-8"))
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row

    name2gid: dict[str, int] = {}
    for g in conn.execute("SELECT id, name, aliases FROM idol_group"):
        try:
            al = json.loads(g["aliases"] or "[]")
        except Exception:
            al = []
        for n in [g["name"]] + list(al):
            if n and n.strip():
                name2gid[n.strip().lower()] = g["id"]

    added = skipped = bound = 0
    for s in songs:
        title = (s.get("title") or "").strip()
        if not title:
            continue
        singer = (s.get("singer") or "").strip()
        gid = name2gid.get(singer.lower())
        if gid:
            bound += 1
        hit = conn.execute(
            """SELECT id FROM song
               WHERE title = ?
                 AND COALESCE(TRIM(singer), '') = ?
                 AND COALESCE(group_id, 0) = COALESCE(?, 0)""",
            (title, singer, gid)).fetchone()
        if hit:
            skipped += 1
            continue
        conn.execute(
            """INSERT INTO song (group_id, title, aliases, romaji, name_cn, singer, singer_romaji)
               VALUES (?,?,?,?,?,?,?)""",
            (gid, title, "[]", s.get("romaji") or None, s.get("name_cn") or None,
             singer or None, s.get("singer_romaji") or None))
        added += 1
    conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM song").fetchone()[0]
    print(f"added={added} skipped={skipped} bound_to_local_group={bound} total={total}")


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else "songs_seed.json"
    db = sys.argv[2] if len(sys.argv) > 2 else "data/idol.db"
    main(src, db)
