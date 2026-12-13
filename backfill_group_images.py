"""把团体图片整理成「原图 + 缩略图 + 尺寸」。

早期版本从导航博搬图时直接用了 orj960 这种压缩尺寸（1280×960 / 90KB），
而且没有缩略图，卡片只能加载原文件。这个脚本做三件事：

1. source=url 且 source_url 是压缩尺寸的，按 large 重抓一次，像素更多才替换；
2. 缺缩略图的补一张（长边 640）；
3. 回填 width / height / bytes。

用法（容器内或本机均可）：
    python backfill_group_images.py --dry-run
    python backfill_group_images.py
    python backfill_group_images.py --no-refetch     # 只补缩略图和尺寸
"""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

import app


def fmt_size(n) -> str:
    if not n:
        return "-"
    return f"{n / 1048576:.1f}MB" if n >= 1048576 else f"{max(1, n // 1024)}KB"


def drop_files(*names: str | None) -> None:
    for n in names:
        if n:
            (app.PHOTO_DIR / n).unlink(missing_ok=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-refetch", action="store_true", help="不重新抓原图，只补缩略图/尺寸")
    a = ap.parse_args()

    conn = sqlite3.connect(app.DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("""SELECT id, group_id, kind, path, thumb, width, height, bytes,
                                  source, source_url
                           FROM group_image ORDER BY id""").fetchall()
    print(f"共 {len(rows)} 条" + ("（dry-run）" if a.dry_run else ""))
    touched = refetched = failed = 0

    for r in rows:
        cur_path = app.PHOTO_DIR / r["path"]
        data = cur_path.read_bytes() if cur_path.exists() else b""
        size = app._img_probe(data)
        if not size:
            print(f"  #{r['id']} 文件缺失或读不出：{r['path']}")
            failed += 1
            continue

        row = dict(r)
        notes: list[str] = []
        replaced = False

        # 1) 压缩尺寸的老图，重抓原图（像素更多才换）
        if (not a.no_refetch and r["source"] == "url" and r["source_url"]
                and app._IMG_SIZED.search(r["source_url"])):
            raw, _final = app._fetch_orig_image(r["source_url"])
            new_size = app._img_probe(raw) if raw else None
            if new_size and new_size[0] * new_size[1] > size[0] * size[1]:
                notes.append(f"原图 {size[0]}x{size[1]} / {fmt_size(len(data))}"
                             f" → {new_size[0]}x{new_size[1]} / {fmt_size(len(raw))}")
                if not a.dry_run:
                    info = app._save_group_image(raw, r["group_id"], r["kind"],
                                                 Path(r["path"]).suffix or ".jpg")
                    if info:
                        cur_path.unlink(missing_ok=True)
                        if r["thumb"]:
                            (app.PHOTO_DIR / r["thumb"]).unlink(missing_ok=True)
                        row.update(info)
                        row["source_url"] = app._orig_url(r["source_url"])
                        replaced = True
                        refetched += 1
            else:
                notes.append("原图取不到或没有更大，保留现有文件")

        # 2) 缩略图
        if not row.get("thumb"):
            if a.dry_run:
                row["thumb"] = "(新建)"
                notes.append("补缩略图")
            else:
                src = (app.PHOTO_DIR / row["path"]).read_bytes()
                thumb = app._make_thumb(src, row["path"])
                if thumb:
                    row["thumb"] = thumb
                    notes.append("补缩略图")

        # 3) 尺寸 / 体积
        if not replaced:
            row["width"], row["height"] = size
            row["bytes"] = len(data)

        if notes:
            touched += 1
            print(f"  #{r['id']} {r['kind']:9s} {r['path']}")
            for n in notes:
                print(f"      · {n}")
            if not a.dry_run:
                conn.execute("""UPDATE group_image
                                SET path=?, thumb=?, width=?, height=?, bytes=?, source_url=?
                                WHERE id=?""",
                             (row["path"], row["thumb"], row["width"], row["height"],
                              row["bytes"], row["source_url"], r["id"]))

    if not a.dry_run:
        conn.commit()
    print(f"处理 {touched} 条（重抓原图 {refetched}，失败 {failed}）"
          + ("，dry-run 未落库" if a.dry_run else ""))


if __name__ == "__main__":
    main()
