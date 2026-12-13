"""一次性诊断：当前微博抓取能力到哪一步。

回答「没有 cookie / cookie 失效」这类问题，逐项打印结果，不写库。
    python probe_weibo.py
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import weibo

D = Path(__file__).resolve().parent / "data"


def show_cache() -> None:
    p = D / ".weibo_cookie.json"
    print("== cookie 缓存 ==")
    if not p.exists():
        print("  .weibo_cookie.json 不存在（还没领过 visitor cookie）")
    else:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            ts = float(d.get("ts", 0))
            age = (time.time() - ts) / 3600
            names = [kv.split("=", 1)[0] for kv in d.get("cookie", "").split(";") if "=" in kv]
            print(f"  写入时间 {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts))}"
                  f" · 距今 {age:.1f} 小时 · TTL {weibo.COOKIE_TTL / 3600:.0f} 小时")
            print(f"  字段 {names}")
            print(f"  过期？ {'是（下次请求会重新领）' if age >= weibo.COOKIE_TTL / 3600 else '否'}")
        except Exception as e:  # noqa: BLE001
            print(f"  解析失败：{e}")
    m = D / "weibo_cookie.txt"
    print("== 手动登录 Cookie ==")
    if m.exists():
        txt = m.read_text(encoding="utf-8").strip()
        names = [kv.split("=", 1)[0] for kv in txt.split(";") if "=" in kv]
        print(f"  weibo_cookie.txt 存在 · {len(txt)} 字节 · 字段 {names}")
        print(f"  含 SUB？ {'是（已登录态）' if 'SUB' in names else '否（不是登录 Cookie）'}")
    else:
        print("  weibo_cookie.txt 不存在 —— 没有配过登录 Cookie，只有匿名 visitor")


def probe() -> None:
    print("== 实测 ==")
    try:
        ck = weibo.get_cookie(force=True)
        names = [kv.split("=", 1)[0] for kv in ck.split(";") if "=" in kv]
        print(f"  领 visitor cookie：成功 · 字段 {names}")
    except Exception as e:  # noqa: BLE001
        print(f"  领 visitor cookie：失败 {type(e).__name__} {e}")
        return
    ck = weibo.get_cookie()

    tests = [
        ("单条博文 show", "https://weibo.com/ajax/statuses/show?id=Orj960xyz"),
        ("用户资料 profile", "https://weibo.com/ajax/profile/info?uid=7490637851"),
        ("他人博文列表 mymblog",
         "https://weibo.com/ajax/statuses/mymblog?uid=7490637851&page=1&feature=0"),
        ("搜索 s.weibo.com", "https://s.weibo.com/weibo?q=%E5%81%B6%E5%83%8F%E4%B9%8C%E6%89%98%E9%82%A6"),
    ]
    for label, url in tests:
        try:
            raw, _ = weibo._get(url, ck, "https://weibo.com/")
            head = raw.lstrip()[:60].replace("\n", " ")
            ok = head.startswith("{") and '"ok":1' in raw[:400]
            print(f"  {label}：HTTP 200 · {len(raw)} 字节 · JSON={head.startswith('{')}"
                  f" · ok=1={ok} · {head[:50]}")
        except Exception as e:  # noqa: BLE001
            print(f"  {label}：{type(e).__name__} {e}")


if __name__ == "__main__":
    show_cache()
    probe()
