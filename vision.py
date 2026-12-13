"""官宣图识别 —— 用视觉模型读海报 / 时间表，输出结构化 JSON。

配置优先级：环境变量 > data/.vision.json > 内置默认（局域网端点）。
    VISION_BASE_URL   默认 http://192.168.2.101:7864/v1
    VISION_API_KEY    必填，没有就报错，不静默降级
    VISION_MODEL      默认 deepseek-v4.1-flash

只做「读图」，不做落库。所有结果由 app.py 转成 sync_draft 草稿，等人确认。
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_BASE = "http://192.168.2.101:7864/v1"
DEFAULT_MODEL = "deepseek-v4.1-flash"

BASE_DIR = Path(__file__).resolve().parent
CONF_PATH = BASE_DIR / "data" / ".vision.json"

# 无料的几种写法（中文 / 日文 / 英文），用来兜住「图上只有字、没有数字」的情况
FREE_RE = re.compile(r"无料|無料|免费|免費|免票|free|frei|0\s*元", re.I)


class VisionError(RuntimeError):
    pass


def _conf() -> dict:
    conf = {}
    try:
        if CONF_PATH.exists():
            conf = json.loads(CONF_PATH.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        conf = {}
    base = os.environ.get("VISION_BASE_URL") or conf.get("base_url") or DEFAULT_BASE
    key = os.environ.get("VISION_API_KEY") or conf.get("api_key") or ""
    model = os.environ.get("VISION_MODEL") or conf.get("model") or DEFAULT_MODEL
    return {"base_url": base.rstrip("/"), "api_key": key, "model": model}


def available() -> bool:
    return bool(_conf()["api_key"])


PROMPT = """你在读一张活动海报或演出时间表（タイムテーブル）。只输出 JSON，不要解释，不要 Markdown 代码块。

{
  "is_timetable": true/false,
  "event_title": "活动名原文，没有就空字符串",
  "date": "YYYY-MM-DD，没有就空",
  "open_time": "开场 HH:MM，没有就空",
  "start_time": "开演 HH:MM，没有就空",
  "venue": "场地名，没有就空",
  "address": "地址，没有就空",
  "tickets": [{"label": "图上印的票种名", "price": "数字，只要数字；无料填 0"}],
  "slots": [{"order": 1, "name": "图上印的名字", "start": "HH:MM", "end": "HH:MM", "type": "group 或 special"}]
}

硬性规则：
1. 只抄图上真实印着的内容。看不清就留空字符串。绝不推测、绝不补全常见票档名称或补齐缺失的场次。
2. 时间是区间（如 16:15-16:30）时，start 和 end 都要给；只印了单点时间的，end 留空。
3. slots 按出场先后排序，order 从 1 连续编号。多列排版按「先上后下、先左后右」读。
4. type：能上台演出的团体/组合填 group；生日sp、特典会、物贩、休息、MC 等非团体环节填 special。
5. tickets 只放票价行；如果图上是「预售 99 / 现场 115 / VIP 120」这种一行多档，拆成三条。
6. **无料（免费）也要抄进 tickets**：图上印着「入場無料」「無料」「免费」「FREE」「0元」「ドリンク代のみ」这类，
   就输出一条 {"label": "图上原文，如「入場無料」", "price": "0"}，不要因为没数字就省略、也不要留空。
   收费场次照常填数字。两者同时出现（如「入場無料 / 応援ドリンク 500」）就各一条。
7. **没有逐条时间也一样要抄名单**：图上只印阵容（团体缩略图 + 名字）没有时间段时，
   仍按版式顺序把每个团体列进 slots，start 和 end 留空字符串。只有图上确实没有任何
   演出团体时才返回 []。is_timetable 只表示「是否有带时间的节目表」。
8. slots 里只放会登台的团体/组合和舞台环节；票种、日期、场地、主办方、二维码说明都不要放进去。"""


def _extract_json(text: str) -> dict:
    s = (text or "").strip()
    s = re.sub(r"^```(?:json)?", "", s).strip()
    s = re.sub(r"```$", "", s).strip()
    try:
        return json.loads(s)
    except Exception:  # noqa: BLE001
        pass
    i, j = s.find("{"), s.rfind("}")
    if i >= 0 and j > i:
        try:
            return json.loads(s[i:j + 1])
        except Exception:  # noqa: BLE001
            pass
    raise VisionError("模型没有返回可解析的 JSON")


def _post(img_path: Path, prompt: str, timeout: int = 180) -> str:
    conf = _conf()
    if not conf["api_key"]:
        raise VisionError("没有配置视觉模型密钥（VISION_API_KEY）")
    raw = img_path.read_bytes()
    mime = "image/png" if raw[:4] == b"\x89PNG" else "image/jpeg"
    b64 = base64.b64encode(raw).decode()
    body = {
        "model": conf["model"],
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
            ],
        }],
        "temperature": 0,
        "max_tokens": 3000,
    }
    req = urllib.request.Request(
        conf["base_url"] + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + conf["api_key"]},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode()[:200]
        except Exception:  # noqa: BLE001
            pass
        raise VisionError(f"模型接口 {e.code}：{detail}") from e
    except Exception as e:  # noqa: BLE001
        raise VisionError(f"连不上模型接口：{e}") from e
    try:
        return d["choices"][0]["message"]["content"]
    except Exception as e:  # noqa: BLE001
        raise VisionError("模型返回结构异常") from e


def read_poster(img_path: Path) -> dict:
    """读一张图，返回规范化后的结果（字段一定齐全，值可能为空）。"""
    if not img_path.exists():
        raise VisionError("图片文件不存在")
    text = _post(img_path, PROMPT)
    data = _extract_json(text)

    def g(k, default=""):
        v = data.get(k)
        return v if isinstance(v, str) else (default if v is None else str(v))

    tickets = []
    for t in (data.get("tickets") or []):
        if not isinstance(t, dict):
            continue
        label = str(t.get("label") or "").strip()
        raw = str(t.get("price") or "").strip()
        price = re.sub(r"[^\d.]", "", raw)
        try:
            free = bool(price) and float(price) == 0
        except ValueError:
            free = False
        if not free and not price:
            # 无料的场次图上有时候只有「入場無料 / FREE」几个字，没有数字
            free = bool(FREE_RE.search(label) or FREE_RE.search(raw))
        if free:
            tickets.append({"label": label or "無料", "price": "0"})
            continue
        if not price:
            continue
        tickets.append({"label": label, "price": price})

    slots = []
    for i, s in enumerate(data.get("slots") or []):
        if not isinstance(s, dict):
            continue
        name = str(s.get("name") or "").strip()
        if not name:
            continue
        kind = "special" if str(s.get("type") or "").lower() == "special" else "group"
        slots.append({
            "order": int(s.get("order") or i + 1),
            "name": name,
            "start": _hhmm(s.get("start")),
            "end": _hhmm(s.get("end")),
            "type": kind,
        })
    # 海报多是两列排版，模型按「先上后下、先左后右」给的 order 跨列就对不上时间。
    # 既然读到了开演时间，就以时间为准排一次；没读到时间的保持原来的先后（稳定排序）。
    slots.sort(key=lambda x: (x["start"] or "99:99", x["order"]))

    conf = _conf()
    return {
        "is_timetable": bool(data.get("is_timetable")) or bool(slots),
        "event_title": g("event_title"),
        "date": _date(g("date")),
        "open_time": _hhmm(g("open_time")),
        "start_time": _hhmm(g("start_time")),
        "venue": g("venue"),
        "address": g("address"),
        "tickets": tickets,
        "slots": slots,
        "_model": conf["model"],
    }


def _hhmm(v) -> str:
    s = str(v or "").strip()
    m = re.search(r"(\d{1,2})\s*[:：]\s*(\d{2})", s)
    if not m:
        return ""
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return ""
    return f"{h:02d}:{mi:02d}"


def _date(v) -> str:
    s = str(v or "").strip()
    m = re.search(r"(\d{4})\D{1,3}(\d{1,2})\D{1,3}(\d{1,2})", s)
    if not m:
        return ""
    y, mo, d = (int(x) for x in m.groups())
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return ""
    return f"{y:04d}-{mo:02d}-{d:02d}"


def slot_label(start: str, end: str) -> str:
    if start and end:
        return f"{start}–{end}"
    return start or ""
