"""平台只读数据接口（签名 GET）。

只用 Python 标准库发请求；cookie 从当前 CDP 浏览器的 Storage.getCookies 读取。
接口失败/结构变化时返回 None，调用方回退到原来的 DOM 方案。
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
import urllib.error
import urllib.request
import uuid

from eduauto.util import log

_API_ORIGIN = "https://data.educoder.net"
_AK_B64 = "WlRsa1pEVmlORE15TW1ZNVpqZGtPRE5rTURBNVpHVTVZbVpoTVRBd1l6TT0="
_SK_B64 = "TW1VelpHRXdObUZsTWpaaVlUbG1OelpoTldRNFpETTFOVGMwTm1ZeVptVT0="
_WARNED: set[str] = set()
_CARD_CACHE: dict[tuple[str, str], tuple[float, list[dict]]] = {}


def _decode_key(raw: str) -> str:
    return base64.b64decode(base64.b64decode(raw)).decode("utf-8")


_AK = _decode_key(_AK_B64)
_SK = _decode_key(_SK_B64)


def _warn_once(key: str, msg: str) -> None:
    if key not in _WARNED:
        _WARNED.add(key)
        log(msg)


def _cookie_from_raw(raw: str) -> str | None:
    for part in str(raw or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == "_educoder_session":
            return v
    return None


def _session_cookie(source) -> str | None:
    """从浏览器或页面会话取 _educoder_session（源可以是 Browser 或 Page）。"""
    ws = getattr(source, "ws", None)
    if ws is not None:
        try:
            result = ws.call("Storage.getCookies", {})
            for c in result.get("cookies", []):
                if c.get("name") == "_educoder_session" and "educoder" in str(c.get("domain", "")):
                    return str(c.get("value") or "")
        except Exception:
            pass
        try:
            val = _cookie_from_raw(str(ws.eval("document.cookie") or ""))
            if val:
                return val
        except Exception:
            pass
    # Browser 源兜底：从任意一个已打开的 educoder 页面读 document.cookie
    try:
        for t in source.pages():
            if "educoder.net" not in (t.get("url") or ""):
                continue
            page_ws = source.attach(t)
            try:
                val = _cookie_from_raw(str(page_ws.eval("document.cookie") or ""))
                if val:
                    return val
            finally:
                try:
                    page_ws.close()
                except Exception:
                    pass
            break
    except Exception:
        pass
    return None


def _signature(method: str, ts: str) -> str:
    payload = f"method={method.upper()}&ak={_AK}&sk={_SK}&time={ts}"
    return hashlib.md5(base64.b64encode(payload.encode("utf-8"))).hexdigest()


def _get(path: str, browser, timeout: float = 15.0, envelope: bool = True) -> dict | None:
    session = _session_cookie(browser)
    if not session:
        _warn_once("cookie", "  · 接口状态读取跳过：未找到 _educoder_session，回退详情页")
        return None
    ts = str(int(time.time() * 1000))
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Pc-Authorization": session,
        "X-EDU-Type": "pc",
        "X-EDU-Timestamp": ts,
        "X-EDU-Signature": _signature("GET", ts),
        "X-Original-Protocol": "https:",
        "X-Original-Host": "www.educoder.net",
        "X-Original-Origin": "https://www.educoder.net",
        "X-Request-Id": str(uuid.uuid4()),
        "User-Agent": "Mozilla/5.0",
    }
    req = urllib.request.Request(_API_ORIGIN + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
        data = json.loads(body)
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as e:
        _warn_once("net", f"  · 接口状态读取失败，回退详情页：{e}")
        return None
    if not isinstance(data, dict):
        _warn_once("biz", "  · 接口状态读取返回异常（响应不是对象），回退原流程")
        return None
    if envelope:
        if data.get("status") != 0:
            msg = data.get("message") if isinstance(data, dict) else "响应格式异常"
            _warn_once("biz", f"  · 接口状态读取返回异常（{msg}），回退原流程")
            return None
        payload = data.get("data")
        return payload if isinstance(payload, dict) else None
    if "status" in data and data.get("status") != 0:
        _warn_once("biz", f"  · 接口状态读取返回异常（{data.get('message')}），回退原流程")
        return None
    return data


def chapter_rows(browser, homework_id: str) -> list[dict] | None:
    """返回与 scrape_status 同形的关卡行 [{name, full, score, status}]。

    API 失败返回 None，调用方回退 DOM。
    """
    data = _get(f"/api/homework_commons/{homework_id}/shixun_challenge_data.json", browser)
    if not data:
        return None
    settings = data.get("challenge_settings")
    if not isinstance(settings, list) or not settings:
        return None
    rows: list[dict] = []
    for c in settings:
        if not isinstance(c, dict):
            continue
        name = str(c.get("challenge_name") or "").strip()
        if not name:
            continue
        try:
            passed_status = int(c.get("passed_status") or 0)
        except (TypeError, ValueError):
            passed_status = 0
        try:
            eval_count = int(c.get("evaluate_count") or 0)
        except (TypeError, ValueError):
            eval_count = 0
        if passed_status == 2:
            status = "已通过"
        elif eval_count > 0:
            status = "已提交"
        else:
            status = "未提交"
        full = c.get("challenge_score")
        if full is None:
            full = 0
        score = c.get("game_score")
        if score is None:
            score = 0
        rows.append({
            "name": name,
            "full": str(full),
            "score": str(score),
            "status": status,
        })
    return rows or None


def classroom_cards(source, course_code: str, timeout: float = 30.0) -> list[dict] | None:
    """返回与 list_classroom_cards 同形的章节卡片（API 版）。

    数据来自 /api/courses/<cid>/homework_commons.json?...&type=4（课程全部实训作业）。
    同一进程内按 (课程码, cookie 摘要) 缓存 60 秒，避免 harvest 循环重复请求。
    """
    import hashlib as _hashlib
    session = _session_cookie(source)
    if not session:
        return None
    key = (course_code, _hashlib.md5(session.encode("utf-8")).hexdigest())
    now = time.time()
    cached = _CARD_CACHE.get(key)
    if cached and now - cached[0] < 60:
        return [dict(c) for c in cached[1]]
    path = (f"/api/courses/{course_code}/homework_commons.json"
            f"?limit=2000&status=0&id={course_code}&type=4"
            "&sort_by=created_at&sort_direction=asc&order=0")
    data = _get(path, source, timeout=timeout, envelope=False)
    if not data:
        return None
    homeworks = data.get("homeworks")
    if not isinstance(homeworks, list):
        return None
    cards: list[dict] = []
    for h in homeworks:
        if not isinstance(h, dict):
            continue
        if h.get("is_shixun") is False:
            continue
        name = str(h.get("name") or h.get("shixun_name") or "").strip()
        if not name:
            continue
        status_text = " ".join(str(x) for x in (h.get("status") or []))
        closed = "已截止" in status_text
        try:
            total = int(h.get("challenge_count") or 0)
        except (TypeError, ValueError):
            total = 0
        try:
            done = int(h.get("finished_challenge_count") or 0)
        except (TypeError, ValueError):
            done = 0
        cards.append({
            "name": name,
            "hasStart": not closed,
            "closed": closed,
            "done": done,
            "total": total,
        })
    if not cards:
        return None
    _CARD_CACHE[key] = (now, cards)
    return [dict(c) for c in cards]
