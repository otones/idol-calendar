"""一次性补齐成员的微博 uid。

来源：成员资料里已记的 weibo_name（官博同步写进来的 @句柄），反查 uid 后写回。
顺带把待确认队列里的成员草稿 payload 也补上 uid，写入选中时不用再查。

用法（容器内）：python backfill_uids.py
"""
import json
import re
import sqlite3
import sys

sys.path.insert(0, "/app")
import weibo                      # noqa: E402
from app import DB_PATH           # noqa: E402

conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row

# 0) 老数据把微博号写在 note（"微博 @xxx"）里，先搬进 weibo_name
moved = 0
for r in conn.execute("""SELECT id, note FROM member
                         WHERE COALESCE(weibo_name,'') = ''
                           AND note LIKE '%微博 @%'""").fetchall():
    m = re.search(r"微博\s*@([^\s@·,，。、)]+)", r["note"])
    if m:
        conn.execute("UPDATE member SET weibo_name=? WHERE id=?", (m.group(1), r["id"]))
        moved += 1
conn.commit()
print(f"note -> weibo_name moved={moved}")

# 1) 存量成员：有微博号、没 uid
fixed = fail = 0
rows = conn.execute("""SELECT id, name, weibo_name FROM member
                       WHERE weibo_uid IS NULL
                         AND COALESCE(weibo_name,'') <> ''""").fetchall()
for r in rows:
    u = weibo.resolve_user(r["weibo_name"])
    if u and u.get("uid"):
        conn.execute("UPDATE member SET weibo_uid=? WHERE id=? AND weibo_uid IS NULL",
                     (u["uid"], r["id"]))
        fixed += 1
        print(f"  ok  {r['name']} <- @{u['screen_name']} uid={u['uid']}")
    else:
        fail += 1
        print(f"  ??  {r['name']} <- @{r['weibo_name']} 查不到，先留着")
conn.commit()
print(f"members: scanned={len(rows)} fixed={fixed} unresolved={fail}")

# 2) 待确认的成员草稿：payload 里补 uid（库里已有就直接抄，不发请求）
n = 0
for d in conn.execute("""SELECT id, payload FROM sync_draft
                         WHERE status='pending' AND kind='member'""").fetchall():
    p = json.loads(d["payload"])
    if not p.get("weibo") or p.get("weibo_uid"):
        continue
    hit = conn.execute("SELECT weibo_uid FROM member WHERE name=?", (p["name"],)).fetchone()
    uid = hit and hit["weibo_uid"]
    if not uid:
        u = weibo.resolve_user(p["weibo"])
        uid = u and u.get("uid") or None
    if uid:
        p["weibo_uid"] = uid
        conn.execute("UPDATE sync_draft SET payload=? WHERE id=?",
                     (json.dumps(p, ensure_ascii=False), d["id"]))
        n += 1
        print(f"  draft#{d['id']} {p['name']} uid={uid}")
conn.commit()
print(f"drafts patched={n}")

# 3) 已绑 uid 但简介还是空的：拉主页资料补上（也顺带刷新昵称）
n = 0
for r in conn.execute("""SELECT id, name, weibo_uid FROM member
                         WHERE weibo_uid IS NOT NULL
                           AND COALESCE(weibo_desc,'') = ''""").fetchall():
    try:
        p = weibo.fetch_profile(r["weibo_uid"])
    except weibo.WeiboError as e:
        print(f"  !!  {r['name']} 资料拉取失败：{e}")
        continue
    conn.execute("""UPDATE member SET weibo_name=?, weibo_desc=?
                    WHERE id=?""", (p["screen_name"] or None, p["description"] or None, r["id"]))
    n += 1
    print(f"  ok  {r['name']} 简介已更新")
conn.commit()
print(f"profiles filled={n}")
