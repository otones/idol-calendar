"""清空偶活日历的业务数据，保留表结构。用法：python clear_data.py <db路径> <照片目录>"""
import glob
import os
import sqlite3
import sys

TABLES = [
    "event_poster", "sync_draft", "source_post", "source_account",
    "attendance", "setlist", "costume_photo", "appearance",
    "event", "membership", "song", "costume",
    "member", "idol_group", "venue",
]


def main() -> None:
    db = sys.argv[1]
    photos = sys.argv[2] if len(sys.argv) > 2 else None

    conn = sqlite3.connect(db)
    before = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    for t in TABLES:
        conn.execute(f"DELETE FROM {t}")
    try:
        conn.execute("DELETE FROM sqlite_sequence")
    except sqlite3.OperationalError:
        pass
    conn.commit()
    conn.execute("VACUUM")
    conn.commit()
    after = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    conn.close()

    removed = 0
    for d in [photos, os.path.join(os.path.dirname(photos or ""), "posters")]:
        if d and os.path.isdir(d):
            for f in glob.glob(os.path.join(d, "*")):
                if os.path.isfile(f):
                    os.remove(f)
                    removed += 1

    print("清空前：", {k: v for k, v in before.items() if v})
    print("清空后：", {k: v for k, v in after.items() if v} or "全部为 0")
    print(f"删除照片文件：{removed}")


if __name__ == "__main__":
    main()
