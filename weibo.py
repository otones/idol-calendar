"""微博只读抓取。

取 cookie 的顺序（`candidates`）：账号池 → 手工 Cookie 文件 → 匿名 visitor。
账号池存在库表 `weibo_account`，一个账号一个 Cookie；某个账号 403 / 风控时记一次失败、
换下一个继续，成功的账号排到队尾（轮换）。全池都不行才退回匿名 —— 匿名只能读单条博文，
主页时间线与搜索一律 403 / 跳登录。

不登录时不做对抗：不破解验证码、不刷号、不并发。
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from pathlib import Path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

BASE = Path(__file__).resolve().parent
COOKIE_CACHE = BASE / "data" / ".weibo_cookie.json"
MANUAL_COOKIE = BASE / "data" / "weibo_cookie.txt"   # 兜底：手动粘贴浏览器 Cookie
USER_CACHE = BASE / "data" / ".weibo_users.json"     # @昵称 → uid 的解析缓存

MIN_GAP = 3.0          # 同一进程内请求间隔，避免风控
COOKIE_TTL = 6 * 3600  # visitor cookie 缓存 6 小时

_last_req = [0.0]
_mem = {"cookie": None, "ts": 0.0}


class WeiboError(Exception):
    """抓取失败（网络 / 风控 / 博文不存在）。"""


def _throttle() -> None:
    gap = time.time() - _last_req[0]
    if gap < MIN_GAP:
        time.sleep(MIN_GAP - gap)
    _last_req[0] = time.time()


def _get(url: str, cookie: str = "", referer: str = "https://weibo.com/",
         data: bytes | None = None, timeout: int = 15) -> tuple[str, list[str]]:
    _throttle()
    headers = {
        "User-Agent": UA,
        "Referer": referer,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace"), (r.headers.get_all("Set-Cookie") or [])
    except urllib.error.HTTPError as e:
        raise WeiboError(f"微博接口返回 {e.code}") from e
    except Exception as e:  # noqa: BLE001
        raise WeiboError(f"请求失败：{e}") from e


def _gen_visitor_cookie() -> str:
    raw, _ = _get("https://passport.weibo.com/visitor/genvisitor",
                  data=b"cb=gen_callback&fp={}",
                  referer="https://passport.weibo.com/visitor/visitor")
    m = re.search(r'"tid":"([^"]+)"', raw)
    if not m:
        raise WeiboError("拿不到 visitor tid")
    tid = m.group(1)
    url = ("https://passport.weibo.com/visitor/visitor?a=incarnate"
           f"&t={tid}&w=2&c=095&gc=&cb=cross_domain&from=weibo&_rand=0.123")
    _, set_cookies = _get(url, referer="https://passport.weibo.com/visitor/visitor")
    pairs, seen = [], set()
    for c in set_cookies:
        kv = c.split(";", 1)[0].strip()
        name = kv.split("=", 1)[0]
        if name and name not in seen and not kv.endswith("="):
            seen.add(name)
            pairs.append(kv)
    if not pairs:
        raise WeiboError("visitor cookie 为空（可能被风控）")
    return "; ".join(pairs)


def visitor_cookie(force: bool = False) -> str:
    """匿名 visitor cookie：内存 / 磁盘缓存 6 小时，过期就重新领一份。"""
    now = time.time()
    if not force:
        if _mem["cookie"] and now - _mem["ts"] < COOKIE_TTL:
            return _mem["cookie"]
        if COOKIE_CACHE.exists():
            try:
                d = json.loads(COOKIE_CACHE.read_text(encoding="utf-8"))
                if now - float(d.get("ts", 0)) < COOKIE_TTL and d.get("cookie"):
                    _mem.update(cookie=d["cookie"], ts=float(d["ts"]))
                    return d["cookie"]
            except Exception:  # noqa: BLE001
                pass
    cookie = _gen_visitor_cookie()
    _mem.update(cookie=cookie, ts=now)
    try:
        COOKIE_CACHE.parent.mkdir(parents=True, exist_ok=True)
        COOKIE_CACHE.write_text(json.dumps({"cookie": cookie, "ts": now}), encoding="utf-8")
    except OSError:
        pass
    return cookie


# ---------------- 账号池 ----------------
# 表在主力库里（app.py 建的 weibo_account）。这里直连只读，不 import app.py，
# 免得 app → weibo 的双向依赖；读出来的结果缓存 20 秒，避免每次请求都开库。

DB_PATH = BASE / "data" / "idol.db"
ACCOUNT_TTL = 20.0
_acc_cache: dict = {"ts": 0.0, "items": []}


class WeiboGone(WeiboError):
    """博文 / 用户不存在。跟 cookie 无关：不换账号、也不给账号记失败。"""


def _acc_conn():
    conn = sqlite3.connect(DB_PATH, timeout=3)
    conn.row_factory = sqlite3.Row
    return conn


def load_accounts(force: bool = False) -> list[dict]:
    """启用的账号，按「可用 → 未验证 → 失败」+ 最久没用过的在前（天然轮换）。"""
    now = time.time()
    if not force and _acc_cache["items"] and now - _acc_cache["ts"] < ACCOUNT_TTL:
        return _acc_cache["items"]
    items: list[dict] = []
    if DB_PATH.exists():
        try:
            conn = _acc_conn()
            items = [dict(r) for r in conn.execute("""
                SELECT id, name, cookie, status, ok_count, fail_count, last_used_at
                FROM weibo_account
                WHERE enabled = 1 AND COALESCE(cookie, '') <> ''
                ORDER BY CASE status WHEN 'ok' THEN 0 WHEN 'unknown' THEN 1 ELSE 2 END,
                         fail_count,
                         COALESCE(last_used_at, '') ASC,
                         id""")]
            conn.close()
        except Exception:  # noqa: BLE001  表还没建 / 库被锁：当作没配账号
            items = []
    _acc_cache.update(ts=now, items=items)
    return items


def account_mark(acc: dict, ok: bool, reason: str = "") -> None:
    """记一次成功 / 失败。访客与手工文件（没有 id）不记。"""
    acc_id = (acc or {}).get("id") or 0
    if not acc_id:
        return
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        conn = _acc_conn()
        if ok:
            conn.execute("""UPDATE weibo_account
                            SET status='ok', ok_at=?, ok_count=ok_count+1,
                                last_used_at=?, fail_reason=NULL
                            WHERE id=?""", (stamp, stamp, acc_id))
        else:
            conn.execute("""UPDATE weibo_account
                            SET status='fail', fail_at=?, fail_reason=?,
                                fail_count=fail_count+1, last_used_at=?
                            WHERE id=?""", (stamp, (reason or "")[:200], stamp, acc_id))
        conn.commit()
        conn.close()
    except Exception:  # noqa: BLE001
        pass
    _acc_cache["items"] = []      # 下次重新排序


def candidates() -> list[dict]:
    """候选 cookie，按优先级排好。kind: pool / manual / visitor。"""
    out = [{"id": a["id"], "name": a.get("name") or f"账号 {a['id']}",
            "cookie": a["cookie"], "kind": "pool"} for a in load_accounts()]
    if MANUAL_COOKIE.exists():
        try:
            manual = MANUAL_COOKIE.read_text(encoding="utf-8").strip()
        except OSError:
            manual = ""
        if manual:
            out.append({"id": 0, "name": "手工 Cookie 文件", "cookie": manual, "kind": "manual"})
    out.append({"id": 0, "name": "匿名 visitor", "cookie": "", "kind": "visitor"})
    return out


def _cookie_of(acc: dict) -> str:
    if acc["kind"] == "visitor":
        return visitor_cookie()
    return acc["cookie"]


def _with_account(fn):
    """按候选顺序试 cookie，返回 (结果, 用到的账号)。

    失败就换下一个；`WeiboGone` 直接抛出去，不算账号的错（博文删了跟 cookie 无关）。
    """
    last: Exception | None = None
    for acc in candidates():
        try:
            cookie = _cookie_of(acc)
        except WeiboError as e:
            last = e
            continue
        try:
            res = fn(cookie)
        except WeiboGone:
            raise
        except WeiboError as e:
            last = e
            account_mark(acc, False, str(e))
            continue
        account_mark(acc, True)
        return res, acc
    raise last or WeiboError("没有可用的 Cookie")


def get_cookie(force: bool = False) -> str:
    """当前会优先使用的那个 cookie（兼容旧调用：只需一个能用的字符串时用）。"""
    for acc in candidates():
        if acc["kind"] == "pool":
            return acc["cookie"]
        if acc["kind"] == "manual":
            return acc["cookie"]
    return visitor_cookie(force)


_TAG = re.compile(r"<[^>]+>")
_BR = re.compile(r"<br\s*/?>", re.I)
# 微博图片地址里的尺寸段（orj960 / wap360 / mw690 …），统一换成 large 取原图
_SIZED = re.compile(r"/(?:orj\d+|wap\d+|mw\d+|bmiddle|thumbnail|thumb\d+|small|square)/")


def html_to_text(s: str) -> str:
    s = _BR.sub("\n", s or "")
    s = _TAG.sub("", s)
    return (s.replace("&nbsp;", " ").replace("&amp;", "&")
             .replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"'))


def normalize_id(text: str) -> str:
    """从完整链接 / m.weibo.cn 链接 / 纯 id 里取出 mblogid。"""
    text = (text or "").strip()
    if not text:
        return ""
    m = re.search(r"(?:weibo\.com/(?:\d+|u)/(?:\d+)/)?([A-Za-z0-9]{8,12})(?:\?|$)", text)
    if m:
        return m.group(1)
    m = re.search(r"/detail/([A-Za-z0-9]{8,12})", text)
    if m:
        return m.group(1)
    return text if re.fullmatch(r"[A-Za-z0-9]{8,12}", text) else ""


def _pics_of(d: dict) -> list[str]:
    """把一条博文里的图片地址全部取出（原图、去重）。

    同一张图会在 pics / mix_media_info / pic_ids 里出现多次，尺寸后缀还不同，
    统一换成原图地址并按图片 id 去重。
    """
    pics: list[str] = []
    seen_pic: set[str] = set()

    def add_pic(u: str) -> None:
        if not u:
            return
        m = re.search(r"/([^/]+?)\.(?:jpg|jpeg|png|gif)(?:\?|$)", u)
        pid = m.group(1) if m else ""
        if not pid or pid in seen_pic:
            return
        seen_pic.add(pid)
        pics.append(_SIZED.sub("/large/", u))

    for p in (d.get("pics") or []):                       # 普通带图博
        add_pic((p.get("large") or p.get("bmiddle") or {}).get("url") or "")
    # 新版图集 / 图文混排：图片只放在 mix_media_info.items 里，pics 和 pic_infos 都是空
    for it in ((d.get("mix_media_info") or {}).get("items") or []):
        if (it.get("type") or "") != "pic":
            continue
        data = it.get("data") or {}
        add_pic((data.get("large") or {}).get("url")
                or (data.get("bmiddle") or {}).get("url") or "")
    infos = d.get("pic_infos") or {}
    for pid in (d.get("pic_ids") or []):                  # 长文博 / 老版字段
        u = ((infos.get(pid) or {}).get("large") or {}).get("url")
        add_pic(u or (f"https://wx1.sinaimg.cn/large/{pid}.jpg" if pid else ""))
    return [u for u in pics if u]


_MONTHS = {m: i for i, m in enumerate(
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}


def _wb_date(created_at: str) -> str:
    """微博的 created_at（Tue Oct 27 18:30:13 +0800 2026）→ 2026-10-27。"""
    m = re.search(r"(\w{3}) (\d{1,2}) .*?(\d{4})", created_at or "")
    if not m or m.group(1) not in _MONTHS:
        return ""
    return f"{m.group(3)}-{_MONTHS[m.group(1)]:02d}-{int(m.group(2)):02d}"


def _ajax(url: str, cookie: str, referer: str) -> str:
    raw, _ = _get(url, cookie, referer)
    if not raw.lstrip().startswith("{"):
        raise WeiboError("接口未返回 JSON（多半被风控，请稍后重试或换 Cookie）")
    return raw


def _check_ok(d: dict) -> None:
    """接口返回 ok≠1 时区分三种情况。

    - `ok=0` + 「不存在 / 删除」= 博文真没了：抛 WeiboGone，不换账号也不记失败。
    - `ok=-100` = Cookie 无效 / 需要登录（微博用 200 回的软失败）：算这个号不能用，换下一个。
    - 其它 = 风控 / 限流：同样换下一个。
    """
    ok = d.get("ok")
    if ok is None or str(ok) == "1":
        return
    code = str(ok)
    msg = str(d.get("message") or "")
    if code == "0" and ("不存在" in msg or "删除" in msg):
        raise WeiboGone(msg or "博文不存在或已删除")
    if code == "-100":
        raise WeiboError("Cookie 无效或已过期（ok=-100，需要重新登录）")
    raise WeiboError(msg or f"接口返回 ok={code}")


def fetch_post(mblogid: str) -> dict:
    """抓一条博文，长文会自动补全为全文。账号池里谁通用谁。"""
    mblogid = normalize_id(mblogid) or mblogid
    if not mblogid:
        raise WeiboError("无法识别微博链接")

    referer = f"https://weibo.com/{mblogid}"
    show_url = f"https://weibo.com/ajax/statuses/show?id={mblogid}"

    def once(cookie: str) -> dict:
        d = json.loads(_ajax(show_url, cookie, referer))
        _check_ok(d)
        if not d.get("id"):
            raise WeiboGone("博文不存在或已删除")
        return d

    d, acc = _with_account(once)
    cookie = _cookie_of(acc)

    text = d.get("text_raw") or html_to_text(d.get("text", ""))
    if d.get("isLongText"):
        lt_url = f"https://weibo.com/ajax/statuses/longtext?id={d['id']}"
        full = None
        try:
            lt = json.loads(_ajax(lt_url, cookie, referer))
            full = (lt.get("data") or {}).get("longTextContent")
        except WeiboError:
            # 这个号读不了长文就换一个；都读不到才退化成截断正文
            try:
                lt, _ = _with_account(lambda c: json.loads(_ajax(lt_url, c, referer)))
                full = (lt.get("data") or {}).get("longTextContent")
            except WeiboError:
                pass
        if full:
            text = html_to_text(full)

    user = d.get("user") or {}
    pics = _pics_of(d)
    return {
        "mblogid": d.get("mblogid") or mblogid,
        "mid": str(d.get("id") or ""),
        "uid": str(user.get("id") or ""),
        "screen_name": user.get("screen_name") or "",
        "created_at": d.get("created_at") or "",
        "text": text.strip(),
        "pics": [u for u in pics if u],
        "url": f"https://weibo.com/{user.get('id') or ''}/{d.get('mblogid') or mblogid}",
        "is_long": bool(d.get("isLongText")),
    }


# ---------------- 时间线 / 搜索 ----------------
# 翻博文和搜索都只能用登录态，而且不是每个号都行：实测同一批号里，有的号读资料、
# 搜关键词都正常，但 mymblog 回 ok=-100。所以这里不走 get_cookie()（那只按队列
# 取第一个），而是先用一次真请求确认哪个号真能翻，再复用 10 分钟。

_SESSION = {"id": 0, "name": "", "cookie": "", "ts": 0.0}
SESSION_TTL = 600


def _can_crawl(cookie: str) -> tuple[bool, str]:
    uid = PROBE_UID
    try:
        d = json.loads(_get(f"https://weibo.com/ajax/statuses/mymblog?uid={uid}&feature=0",
                            cookie, f"https://weibo.com/u/{uid}")[0])
    except WeiboError as e:
        return False, str(e)
    lst = (d.get("data") or {}).get("list") or []
    if lst:
        return True, f"拿到 {len(lst)} 条"
    if str(d.get("ok")) == "-100":
        return False, "Cookie 翻不了时间线（ok=-100）"
    return False, f"时间线为空（ok={d.get('ok')}）"


def session(reset: bool = False) -> dict:
    """挑一个真能翻时间线 / 搜索的账号，10 分钟内复用；结果记回账号池。"""
    now = time.time()
    if not reset and _SESSION["cookie"] and now - _SESSION["ts"] < SESSION_TTL:
        return dict(_SESSION)
    last = ""
    for acc in candidates():
        try:
            cookie = _cookie_of(acc)
        except WeiboError as e:
            last = str(e)
            continue
        ok, detail = _can_crawl(cookie)
        if ok:
            account_mark(acc, True)
            _SESSION.update(id=acc.get("id") or 0, name=acc.get("name") or "",
                            cookie=cookie, ts=now)
            return dict(_SESSION)
        last = detail
        account_mark(acc, False, f"翻时间线：{detail}")
    _SESSION.update(id=0, name="", cookie="", ts=0.0)
    raise WeiboError(last or "没有能翻时间线的账号（需要登录态 Cookie）")


def _post_brief(it: dict, uid: str = "") -> dict:
    """时间线列表里的一条博文 → 统一结构（不带长文补全，正文够匹配用了）。"""
    u = it.get("user") or {}
    mid = str(it.get("id") or "")
    mblogid = it.get("mblogid") or ""
    created = it.get("created_at") or ""
    return {
        "mblogid": mblogid, "mid": mid,
        "uid": str(u.get("id") or uid),
        "created_at": created,
        "date": _wb_date(created),
        "text": (it.get("text_raw") or html_to_text(it.get("text") or "")).strip(),
        "pics": _pics_of(it),
        "is_long": bool(it.get("isLongText")),
        "reposts": it.get("reposts_count") or 0,
        "comments": it.get("comments_count") or 0,
        "url": f"https://weibo.com/{u.get('id') or uid}/{mblogid}",
    }


def timeline(uid: str, max_pages: int = 40, stop_before: str = "") -> dict:
    """从最新往回翻某人的微博（since_id 游标，不是 page）。

    `page=2` 这种老写法现在只会回空列表，必须用上一页的 `since_id` 续着翻。
    stop_before='2026-01-01' 时翻到更早就停，返回 {uid, items, pages, stopped, by}。
    """
    uid = str(uid or "").strip()
    if not uid:
        raise WeiboError("缺少 uid")
    sess = session()
    items: list[dict] = []
    since, pages, stopped = "", 0, ""
    for i in range(max_pages):
        url = f"https://weibo.com/ajax/statuses/mymblog?uid={uid}&feature=0"
        if since:
            url += f"&since_id={since}"
        try:
            d = json.loads(_ajax(url, sess["cookie"], f"https://weibo.com/u/{uid}"))
        except WeiboError as e:  # noqa: BLE001
            # 半路掉登录 / 限流：换个号把这一页重试一次，别让整轮白跑
            try:
                sess = session(reset=True)
                d = json.loads(_ajax(url, sess["cookie"], f"https://weibo.com/u/{uid}"))
            except WeiboError as e2:
                raise WeiboError(f"翻到第 {i + 1} 页断了：{e2}") from e2
        data = d.get("data") or {}
        lst = data.get("list") or []
        if not lst:
            stopped = "到底了"
            break
        for it in lst:
            items.append(_post_brief(it, uid))
        pages += 1
        since = str(data.get("since_id") or "")
        oldest = items[-1]["date"]
        if stop_before and oldest and oldest < stop_before:
            stopped = f"翻到 {oldest}，已早于 {stop_before}"
            break
        if not since:
            stopped = "没有 since_id 了"
            break
    else:
        stopped = f"翻满 {max_pages} 页"
    return {"uid": uid, "items": items, "pages": pages, "stopped": stopped,
            "by": sess.get("name") or ""}


_CARD = re.compile(r'<div class="card-wrap"[^>]*mid="(\d+)"(.*?)(?=<div class="card-wrap"|</body>)', re.S)
_COPYURL = re.compile(r"copyurl\('https://weibo\.com/(\d+)/([A-Za-z0-9]{9,12})")
_CTXT = re.compile(r'<p class="txt"[^>]*>(.*?)</p>', re.S)
_NICK = re.compile(r'nick-name="([^"]+)"')
_CFROM = re.compile(r'<div class="from">(.*?)</div>', re.S)


def search_posts(q: str, start: str = "", end: str = "", page: int = 1) -> list[dict]:
    """关键词搜索（登录态才有结果）。start/end 形如 '2026-06-01'，只搜这段里的博。

    搜索页是服务端渲染的 HTML；卡片里的 `copyurl('https://weibo.com/uid/mblogid')`
    是最靠得住的 uid + mblogid 来源（头像链接、正文 @ 都会混进别的 uid）。
    """
    sess = session()
    url = "https://s.weibo.com/weibo?q=" + urllib.parse.quote(q) + "&typeall=1&suball=1"
    if start and end:
        url += f"&timescope=custom:{start}:{end}"
    if page > 1:
        url += f"&page={page}"
    raw, _ = _get(url, sess["cookie"], "https://s.weibo.com/")
    if len(raw) < 3000:
        raise WeiboError("搜索被踢回登录页（当前 Cookie 不是登录态）")
    out: list[dict] = []
    for mid, body in _CARD.findall(raw):
        m = _COPYURL.search(body)
        if not m:
            continue
        t = _CTXT.search(body)
        n = _NICK.search(body)
        f = _CFROM.search(body)
        out.append({
            "uid": m.group(1), "mblogid": m.group(2), "mid": mid,
            "screen_name": n.group(1) if n else "",
            "text": html_to_text(t.group(1)).strip() if t else "",
            "from": html_to_text(f.group(1)).strip() if f else "",
            "url": f"https://weibo.com/{m.group(1)}/{m.group(2)}",
        })
    return out


def _load_user_cache() -> dict:
    try:
        return json.loads(USER_CACHE.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}


def _save_user_cache(d: dict) -> None:
    try:
        USER_CACHE.parent.mkdir(parents=True, exist_ok=True)
        USER_CACHE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def resolve_user(screen_name: str, ttl_days: int = 30) -> dict | None:
    """昵称 → {uid, screen_name}。匿名可查，结果缓存 30 天。

    @ 在博文里只有昵称没有 uid（长文接口给的是纯文本，详情页也只链到 /n/名字），
    所以只能反查一次。缓存住以后就不再走网络。
    """
    name = (screen_name or "").strip().lstrip("@")
    if not name:
        return None
    cache = _load_user_cache()
    hit = cache.get(name)
    if hit and time.time() - float(hit.get("ts") or 0) < ttl_days * 86400:
        return {"uid": hit.get("uid") or "", "screen_name": hit.get("screen_name") or name,
                "cached": True}
    url = "https://weibo.com/ajax/profile/info?screen_name=" + urllib.parse.quote(name)

    def once(cookie: str) -> dict:
        d = json.loads(_get(url, cookie, "https://weibo.com/")[0])
        _check_ok(d)
        return d

    try:
        d, _acc = _with_account(once)
    except (WeiboError, ValueError):
        return None
    user = (d.get("data") or {}).get("user") or {}
    uid = str(user.get("idstr") or user.get("id") or "")
    if not uid:
        return None
    real = user.get("screen_name") or name
    cache[name] = {"uid": uid, "screen_name": real, "ts": time.time()}
    if real != name:
        cache.setdefault(real, cache[name])
    _save_user_cache(cache)
    return {"uid": uid, "screen_name": real, "cached": False}


def resolve_uid(screen_name: str) -> str:
    u = resolve_user(screen_name)
    return (u or {}).get("uid", "")


def fetch_profile(uid: str) -> dict:
    """uid → 主页资料。匿名也能读（resolve_user 用的同一个接口）。"""
    uid = str(uid or "").strip()
    if not uid:
        raise WeiboError("缺少 uid")
    url = f"https://weibo.com/ajax/profile/info?uid={uid}"

    def once(cookie: str) -> dict:
        d = json.loads(_ajax(url, cookie, "https://weibo.com/"))
        _check_ok(d)
        u = (d.get("data") or {}).get("user") or {}
        if not u.get("idstr") and not u.get("id"):
            raise WeiboGone("查不到该用户（可能已注销）")
        return u

    u, _acc = _with_account(once)
    return {
        "uid": str(u.get("idstr") or u.get("id") or uid),
        "screen_name": u.get("screen_name") or "",
        "description": (u.get("description") or "").strip(),
        "followers": u.get("followers_count") or 0,
        "statuses": u.get("statuses_count") or 0,
        "verified": bool(u.get("verified")),
    }


_MEMBER_HEAD = re.compile(r"【[^】]*(成员|练习生|预备生|毕业|暂休)[^】]*】")
_DECOR = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9·._\-]")


def looks_like_event(text: str) -> bool:
    return bool(re.search(r"(活动时间|演出时间|公演时间)", text)) or bool(
        re.search(r"OPEN[：:]", text, re.I))


def _name_at_rows(text: str) -> list[tuple[str, str]]:
    """「名字@账号」一行一条 —— 成员名单最常见的写法（账号常是「名字_团体名」）。"""
    out: list[tuple[str, str]] = []
    for line in text.splitlines():
        line = line.strip()
        if line.count("@") != 1:
            continue
        pre, handle = line.split("@", 1)
        core = _DECOR.sub("", pre)
        handle = handle.strip()
        if 2 <= len(core) <= 14 and handle:
            out.append((core, handle))
    return out


def looks_like_nav(text: str) -> bool:
    """判断是不是「导航博」：有成员名单（分段【正式成员】也算），通常还带行程。"""
    if ("组合成员" in text or "【成员" in text) and "行程" in text:
        return True
    if _MEMBER_HEAD.search(text) and ("行程" in text or "@" in text):
        return True
    # 没写【】分段的名单：一行「名字@账号」，且账号共享同一后缀（成员号常是「名字_团体名」）。
    # 只认明确不是单场活动博的文本，免得把「摄影：@xx」「主办：@xx」当成成员。
    if not looks_like_event(text):
        rows = _name_at_rows(text)
        if len(rows) >= 2:
            tails = {h.rsplit("_", 1)[-1] for _, h in rows if "_" in h}
            if len(rows) >= 3 or len(tails) == 1:
                return True
    return False


# ---------------- 能力体检（设置页用） ----------------

PROBE_UID = "7490637851"   # 用它测「他人时间线」：博文多、常年在线


def probe_cookie(cookie: str, uid: str = PROBE_UID, scope: str = "full") -> dict:
    """用指定 cookie 实测四项能力，给设置页的「抓取能力体检」用。

    匿名能读单条博文和用户资料，但读不了别人时间线、也过不了搜索 —— 这两项才是
    「登录态」的判据，所以 login 只看时间线。

    scope='login' 时只测前两项（资料 / 时间线）：多账号体检时每个号 4 个请求太慢，
    而且能不能翻博文本来就由时间线一项决定。
    """
    ck = (cookie or "").strip()
    checks: list[dict] = []
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")

    def add(key: str, label: str, ok: bool, detail: str = "") -> None:
        checks.append({"key": key, "label": label, "ok": bool(ok), "detail": detail})

    if not ck:
        add("cookie", "Cookie", False, "没有可用的 Cookie")
        return {"login": False, "checks": checks, "at": stamp}

    # 1 用户资料：匿名也能读，用来判断这个号是不是整个被风控了
    try:
        d = json.loads(_get(f"https://weibo.com/ajax/profile/info?uid={uid}", ck,
                            "https://weibo.com/")[0])
        if str(d.get("ok")) == "-100":
            add("profile", "读用户资料", False, "Cookie 无效或已过期（ok=-100）")
        else:
            u = (d.get("data") or {}).get("user") or {}
            add("profile", "读用户资料", bool(u.get("screen_name")),
                u.get("screen_name") or f"返回空（ok={d.get('ok')}）")
    except Exception as e:  # noqa: BLE001
        add("profile", "读用户资料", False, str(e))

    # 2 他人时间线：匿名 403，登录态才通 —— 自动翻博文的前提
    mblogid = ""
    try:
        d = json.loads(_get(f"https://weibo.com/ajax/statuses/mymblog?uid={uid}&feature=0",
                            ck, f"https://weibo.com/u/{uid}")[0])
        lst = (d.get("data") or {}).get("list") or []
        if lst:
            mblogid = str(lst[0].get("mblogid") or "")
            add("timeline", "读他人时间线", True, f"拿到 {len(lst)} 条")
        elif str(d.get("ok")) == "-100":
            add("timeline", "读他人时间线", False, "Cookie 翻不了时间线（ok=-100）")
        else:
            add("timeline", "读他人时间线", False, f"ok={d.get('ok')} 列表为空")
    except Exception as e:  # noqa: BLE001
        add("timeline", "读他人时间线", False, str(e))

    login = any(c["key"] == "timeline" and c["ok"] for c in checks)
    if scope != "full":
        return {"login": login, "checks": checks, "at": stamp, "scope": scope}

    # 3 单条博文：优先读时间线第一条；读不到时间线就用库里存过的博文（匿名也能测这一项）
    if not mblogid:
        try:
            conn = _acc_conn()
            row = conn.execute("""SELECT mblogid FROM source_post
                                  WHERE COALESCE(mblogid, '') <> ''
                                  ORDER BY id DESC LIMIT 1""").fetchone()
            conn.close()
            mblogid = str(row[0] or "") if row else ""
        except Exception:  # noqa: BLE001
            mblogid = ""
    if mblogid:
        try:
            d = json.loads(_get(f"https://weibo.com/ajax/statuses/show?id={mblogid}", ck,
                                f"https://weibo.com/{mblogid}")[0])
            add("post", "读单条博文", bool(d.get("id")),
                (d.get("user") or {}).get("screen_name") or "")
        except Exception as e:  # noqa: BLE001
            add("post", "读单条博文", False, str(e))
    else:
        add("post", "读单条博文", False, "没拿到测试博文（先看时间线）")

    # 4 关键词搜索：登录态才有结果列表，匿名直接跳登录
    try:
        raw, _ = _get("https://s.weibo.com/weibo?q=" + urllib.parse.quote("偶像乌托邦"), ck,
                      "https://s.weibo.com/")
        ok = "card-wrap" in raw
        add("search", "关键词搜索", ok, "有结果" if ok else "没有结果列表（多半跳了登录）")
    except Exception as e:  # noqa: BLE001
        add("search", "关键词搜索", False, str(e))

    return {"login": login, "checks": checks, "at": stamp}
