"""微博正文 → 结构化数据。

只做确定性解析（正则 / 行块），不做猜测：字段缺失就留空并降低置信度，
交给界面让人确认。目前覆盖两类博文：
  · 导航博（成员名单 + 行程一览表）
  · 单场活动博（时间 / 地点 / 票务 / 参演团体）
"""
from __future__ import annotations

import re

_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200d\u2764\u2665\u2660-\u2667]"
)
_DATE = re.compile(r"(20\d{2})\s*[.\-/年]\s*(\d{1,2})\s*[.\-/月]\s*(\d{1,2})")
_TIME = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})")
_AT = re.compile(r"@([^\s@#，。、）)】\]]+)")
_CITY = re.compile(r"(北京|上海|天津|重庆|杭州|南京|苏州|成都|武汉|西安|广州|深圳|长沙|合肥|"
                   r"宁波|温州|厦门|福州|济南|青岛|郑州|沈阳|大连|哈尔滨|昆明|南昌|南宁)")

SECTIONS = ("组合成员", "成员", "相关链接", "近期行程", "行程一览", "往期行程")

# 【正式成员】【练习生/预备生】【暂休成员】【已毕业成员】这种分段式名单
_SEC_HEAD = re.compile(r"【([^】]{1,16})】")
# 顺序即优先级：「已毕业成员、练习生」这种标题同时含两个关键词，必须先判毕业
_SEC_STATUS = (
    (("毕业",), "graduated", "已毕业"),
    (("暂休", "休止", "休业", "活动休止"), "hiatus", "暂休"),
    (("练习生", "预备生", "研修"), "trainee", "练习生"),
    (("正式",), "active", "正式成员"),
)


def clean_name(raw: str) -> str:
    s = _EMOJI.sub("", raw or "")
    s = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9·._\-]", "", s)
    return s.strip(" .-_")


def _line_after(text: str, keys: tuple[str, ...]) -> str:
    for line in text.splitlines():
        for k in keys:
            if k in line:
                return line.split("：", 1)[-1].split(":", 1)[-1].strip()
    return ""


def _section(text: str, start_keys: tuple[str, ...], end_keys: tuple[str, ...]) -> str:
    lines = text.splitlines()
    buf, on = [], False
    for line in lines:
        if not on:
            if any(k in line for k in start_keys):
                on = True
            continue
        if any(k in line for k in end_keys):
            break
        buf.append(line)
    return "\n".join(buf)


_SEC_STOP = ("历史行程", "往期行程", "行程一览", "近期行程", "相关链接", "联系方式",
             "粉丝群", "官方微博", "商务合作")


def _members_by_section(text: str) -> list[dict]:
    """解析【正式成员】/【暂休成员】这类分段名单。

    昵称形如 `@CutieHoney-兜宝Doki`：账号是整串，人名取最后一段。
    分段标题决定状态，括号里的原因（留学 / 病休）写进 note。

    段落边界：下一个【标题】、或「历史行程 / 相关链接」这类后续段落标题。
    已毕业那一段常是顿号分开的纯名字，只取段落里第一条这样的行，免得把
    后面的宣传文案当成毕业生。
    """
    heads = list(_SEC_HEAD.finditer(text))
    out: list[dict] = []
    seen: set[str] = set()

    for i, h in enumerate(heads):
        title = h.group(1)
        status = role = ""
        for keys, st, rl in _SEC_STATUS:
            if any(k in title for k in keys):
                status, role = st, rl
                break
        if not status:
            continue

        seg = text[h.end(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        lines: list[str] = []
        for line in seg.splitlines():
            if any(k in line for k in _SEC_STOP):
                break
            lines.append(line.strip())

        def push(name: str, weibo: str, note: str) -> None:
            name = (name or "").strip()
            if not name or len(name) > 14 or name in seen:
                return
            seen.add(name)
            out.append({"name": name, "weibo": weibo, "status": status,
                        "role": role, "note": note or None})

        plain_used = False
        for line in lines:
            if not line or _SEC_HEAD.fullmatch(line) or "【" in line:
                continue
            if re.match(r"^[\d.\s]+[\u4e00-\u9fff]", line):   # 「3.1 杭州」这类日期行
                continue
            note = ""
            paren = re.search(r"[（(]([^）)]{1,10})[）)]", line)
            if paren:
                note = paren.group(1).strip()
            ats = list(_AT.finditer(line))
            if ats:
                for at in ats:
                    handle = at.group(1).strip()
                    if not handle:
                        continue
                    name = handle.rsplit("-", 1)[-1] if "-" in handle else handle
                    push(name, handle, note)
                continue
            # 纯名字行：只有毕业段会出现，且只认第一条（含顿号的那行名单）
            if status == "graduated" and not plain_used and re.search(r"[、,，]", line):
                plain_used = True
                plain = re.sub(r"[（(][^）)]*[）)]", "", line)
                for nm in re.split(r"[、,，/|]+", plain):
                    nm = clean_name(nm)
                    if nm and len(nm) <= 10:
                        push(nm, "", note)
    return out


def parse_nav(text: str) -> dict:
    """导航博：简介 + 成员 + 行程一览。"""
    warnings: list[str] = []

    intro = ""
    m = re.search(r"[「『](.+?)[」』]", text, re.S)
    if m:
        intro = m.group(1).strip()

    members: list[dict] = _members_by_section(text)
    block = None if members else _section(text, ("组合成员", "【成员"), ("相关链接", "近期行程", "行程一览"))
    for line in ((block or text) if not members else "").splitlines():
        if "@" not in line:
            continue
        at = _AT.search(line)
        if not at:
            continue
        name = clean_name(line[: at.start()])
        if not name or len(name) > 12:
            continue
        members.append({"name": name, "weibo": at.group(1).strip(),
                        "status": "active", "role": "", "note": None})

    # 成员块没抓到就退回全篇扫描（导航博结构变动时的兜底）
    if not members:
        for at in _AT.finditer(text):
            name = clean_name(text[max(0, at.start() - 12): at.start()])
            if name and len(name) <= 12:
                members.append({"name": name, "weibo": at.group(1).strip()})
        warnings.append("成员块未识别，改用全篇 @ 扫描，请核对")

    schedule: list[dict] = []
    for line in text.splitlines():
        m = _DATE.search(line)
        if not m:
            continue
        rest = line[m.end():].strip(" \t·・:：-|")
        if not rest:
            continue
        parts = rest.split(None, 1)
        city = parts[0]
        venue = parts[1].strip() if len(parts) > 1 else ""
        if not _CITY.search(city):
            # 日期后面不是城市，可能是正文里的日期，跳过
            continue
        schedule.append({
            "date": f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}",
            "city": city,
            "venue": venue,
            "title": f"{city} {venue}".strip(),
        })

    if not schedule:
        if "历史行程" in text or "往期行程" in text:
            warnings.append("这条只有「历史行程」（且不带年份），没有可导入的未来场次")
        else:
            warnings.append("没解析到行程行（形如 2026.11.07 杭州 迷笛）")

    qq = ""
    m = re.search(r"(?:粉丝群|饭堂|QQ)[^0-9]{0,8}(\d{6,12})", text)
    if m:
        qq = m.group(1)

    conf = 1.0
    if not members:
        conf -= 0.3
    if not schedule:
        conf -= 0.2

    return {
        "kind": "nav",
        "intro": intro,
        "members": members,
        "schedule": schedule,
        "qq": qq,
        "confidence": round(max(conf, 0.1), 2),
        "warnings": warnings,
    }


def parse_event(text: str) -> dict:
    """单场活动博：时间 / 地点 / 票务 / 参演团体。"""
    warnings: list[str] = []

    title = ""
    m = re.search(r"【([^】]{2,60})】", text)
    if m:
        title = m.group(1).strip()
    else:
        first = next((l.strip() for l in text.splitlines() if l.strip()), "")
        title = first[:60]

    date_hint = _line_after(text, ("活动时间", "演出时间", "公演时间", "日期"))
    m = _DATE.search(date_hint) or _DATE.search(text)
    date = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else ""
    if not date:
        warnings.append("没找到日期")

    open_time = start_time = ""
    m = re.search(r"OPEN\s*[：:]\s*" + _TIME.pattern, text, re.I)
    if m:
        open_time = f"{int(m.group(1)):02d}:{m.group(2)}"
    m = re.search(r"START\s*[：:]\s*" + _TIME.pattern, text, re.I)
    if m:
        start_time = f"{int(m.group(1)):02d}:{m.group(2)}"
    if not (open_time or start_time):
        warnings.append("没找到 OPEN / START 时间")

    venue_name = address = ""
    venue_line = _line_after(text, ("活动地点", "演出地点", "场地", "地点"))
    if venue_line:
        m = re.search(r"^(.+?)\s*[（(](.+?)[）)]", venue_line)
        if m:
            venue_name, address = m.group(1).strip(), m.group(2).strip()
        else:
            venue_name = venue_line.strip()
    if not venue_name:
        warnings.append("没找到场地")

    city = ""
    m = _CITY.search(address or venue_name)
    if m:
        city = m.group(1)

    ticket = _line_after(text, ("票务信息", "票务", "票价"))
    ticket = re.split(r"[（(]", ticket)[0].strip(" ：:")

    groups, seen = [], set()
    for at in _AT.finditer(text):
        g = at.group(1).strip(" .。,")
        if g and g not in seen and len(g) <= 30:
            seen.add(g)
            groups.append(g)

    note_bits = []
    if ticket:
        note_bits.append(f"票务：{ticket}")

    conf = 1.0
    conf -= 0.15 * len(warnings)

    return {
        "kind": "event",
        "title": title,
        "date": date,
        "open_time": open_time,
        "start_time": start_time,
        "venue_name": venue_name,
        "address": address,
        "city": city,
        "ticket": ticket,
        "groups": groups,
        "note": " · ".join(note_bits),
        "confidence": round(max(conf, 0.1), 2),
        "warnings": warnings,
    }
