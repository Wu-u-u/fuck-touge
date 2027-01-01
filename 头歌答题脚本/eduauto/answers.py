"""评测结果等待与已保存答案读取（v0.9.13 从答题.py 抽出）。"""

from __future__ import annotations

import json
import time

import cdp
from eduauto.page import Page, probe_state
from eduauto.code import close_file_menu, list_code_files, read_saved_files
from eduauto.util import log

TOAST_NEXT = "已为您自动跳转至下一关"


TOAST_LAST = "已经是最后一关了"


FAIL_TEXT = "评测未通过"


def read_test_result(page: Page) -> dict | None:
    """读取平台新的「提交结果」面板（.test-result），没有则 None。

    近期平台把选择题/提交结果改成页面内面板：class 含 success，
    文本类似「当前状态已提交，将按照最新提交的答案计算成绩」。
    这只能说明提交成功，不能直接当满分；调用方仍需查详情页分数复核。
    """
    ws = getattr(page, "ws", None)
    if ws is None:
        return None
    try:
        val = ws.eval_json(r"""
JSON.stringify((function(){
  const els = [...document.querySelectorAll('.test-result')];
  const el = els.find(e => {
    const r = e.getBoundingClientRect();
    const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden';
  });
  if (!el) return null;
  return {cls: String(el.className || ''), text: (el.innerText || '').trim().slice(0, 200),
          new: !el.hasAttribute('data-ft-probe')};
})())
""")
    except cdp.CDPError:
        return None
    return val if isinstance(val, dict) and val.get("text") else None


def mark_test_result(page: Page) -> None:
    """给当前已有结果面板打标记，用来区分本次评测新节点。"""
    try:
        page.ws.eval("document.querySelectorAll('.test-result').forEach("
                     "e => e.setAttribute('data-ft-probe','1'))")
    except (cdp.CDPError, AttributeError):
        pass


def wait_outcome(page: Page, ctx: dict, timeout: float) -> dict:
    """评测后等待结果。

    返回 {'kind': 'next'|'last'|'fail'|'timeout', 'detail': ...}

    判定原则（实测总结）：
    · 「关卡变化」是最硬的信号，优先信；
    · 「已经是最后一关了」提示（探针按元素去重）直接判定 last；
    · 「已为您自动跳转至下一关」只当作"通过"提示，必须再等到关卡变化才算 next，
      否则会被上一关残留的提示语骗（真实踩坑）；
    · 庆祝弹层仍活着 → 按按钮文案判定，并兜底帮扩展点掉；
    · 出现新的「评测未通过」消息 → fail。
    """
    deadline = time.time() + timeout
    popup_seen_at = 0.0
    fail_seen_at = 0.0
    next_hint_at = 0.0
    while time.time() < deadline:
        time.sleep(0.4)
        try:
            st = page.state()
        except cdp.CDPError:
            continue
        pr = probe_state(page.ws)
        tr = read_test_result(page)
        toast_text = " ".join(list(pr.get("toasts", [])))
        # 只看“本次新产生”的结果面板：旧面板可能从上一关/上一次提交
        # 一直留在页面上，不能因为文本没变就当成本次结果。
        tr_is_new = bool(tr and (tr.get("new") or tr.get("text") != ctx.get("test_result0")))
        if tr_is_new:
            tr_cls = str(tr.get("cls", ""))
            tr_txt = str(tr.get("text", ""))
            if "failer" in tr_cls or "题目结果不匹配" in tr_txt:
                return {"kind": "fail", "detail": tr_txt[:120]}
        if tr and "success" in str(tr.get("cls", "")) and tr_is_new:
            has_next = bool(page.ws.eval(
                "!!([...document.querySelectorAll('a,button')].find(e=>"
                "(e.innerText||'').trim()==='下一关' && "
                "e.getBoundingClientRect().width>0))"
            ))
            return {"kind": "submitted", "detail": tr["text"][:80],
                    "last": not has_next}
        if TOAST_LAST in toast_text:
            return {"kind": "last", "detail": TOAST_LAST}
        if TOAST_NEXT in toast_text and not next_hint_at:
            next_hint_at = time.time()
        if st.get("popup"):
            btns = st.get("popupBtns", [])
            kind = "last" if any(b in ("最后一关", "完成") for b in btns) else "next"
            if not popup_seen_at:
                popup_seen_at = time.time()
            # 扩展不在时，弹层会一直留着：1.5 秒后由我们点掉。
            # 扩展已经认领弹层（__ftClicked）时别跟着点：慢加载时两边各点一次
            # 会连续跳两关，把中间那关整个漏掉。
            waited = time.time() - popup_seen_at
            try:
                claimed = bool(page.ws.eval(
                    "!![...document.querySelectorAll('.evaluate-result-container')]"
                    ".find(b=>b.__ftClicked)"
                ))
            except cdp.CDPError:
                claimed = False
            if waited > (4.0 if claimed else 1.5):
                page.click_expr(
                    "[...document.querySelectorAll('.evaluate-result-container')]"
                    " .flatMap(b=>[...b.querySelectorAll('a,button,[role=button]')])"
                    ".find(el=>/下一关|最后一关|完成/.test((el.innerText||'').trim()))"
                )
                return {"kind": kind, "detail": "self-clicked:" + ",".join(btns)}
            continue
        if st.get("failMsgs", 0) > ctx.get("fail0", 0):
            if not fail_seen_at:
                fail_seen_at = time.time()
            # 未通过不会再出庆祝弹层；给 1.2 秒宽限防止消息早于弹层
            if time.time() - fail_seen_at > 1.2 and not st.get("popup"):
                return {"kind": "fail", "detail": FAIL_TEXT}
        if st.get("index") and st.get("index") != ctx.get("index0"):
            return {"kind": "next", "detail": "关卡已跳转"}
        if st.get("url") != ctx.get("url0"):
            if ctx.get("is_last"):
                return {"kind": "last", "detail": "最后一关已结束"}
            return {"kind": "next", "detail": "页面已跳转"}
        if pr.get("popups", 0) > 0 and ctx.get("is_last"):
            # 最后一关：弹层已被扩展点掉、却没等到「最后一关」提示（理论少见）
            return {"kind": "last", "detail": "弹层已被扩展点掉（最后一关）"}
        if next_hint_at and time.time() - next_hint_at > 12:
            # 有"已跳转"提示却迟迟没有关卡变化：交给外层用工具栏兜底
            return {"kind": "next", "detail": "提示已跳转但未检测到关卡变化"}
    return {"kind": "timeout", "detail": "等待评测结果超时"}


def read_editor_code(page: Page, timeout: float = 8, need_stable: int = 3) -> str | None:
    """直接读编辑器里的代码（多 model 时取创建最早的 = 主编辑器）。

    平台会先塞占位/模板代码、稍后才加载真实代码，所以等内容稳定后才返回。
    """
    last, stable = None, 0
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            cur = page.ws.eval(
                "(window.Monaco && window.Monaco.editor.getModels().length)"
                " ? window.Monaco.editor.getModels()[0].getValue() : null"
            )
        except cdp.CDPError:
            cur = None
        if isinstance(cur, str) and cur.strip() and cur == last:
            stable += 1
            if stable >= need_stable:
                return cur
        else:
            stable = 0
        last = cur
        time.sleep(0.5)
    return last if isinstance(last, str) and last.strip() else None


def close_code_modal(page: Page, timeout: float = 6) -> None:
    """关闭「代码详情」弹窗并确认已关（X → ESC → 按钮，逐级兜底）。

    弹窗遮罩会吞掉后续所有真实鼠标点击；关不掉必须抛错停下，
    否则会出现"评测读的弹窗挡着 → 无法跳关 → 反复重读"的慢速死循环。
    """
    def visible() -> bool:
        try:
            return bool(page.ws.eval(
                "[...document.querySelectorAll('.ant-modal')].some(m=>{const r=m.getBoundingClientRect();"
                "return r.width>0||r.height>0;})"
            ))
        except cdp.CDPError:
            return False

    def click_visible(expr: str) -> bool:
        try:
            pos = page.ws.eval_json(
                "JSON.stringify((function(){const el=(" + expr + "); if(!el) return null;"
                "const r=el.getBoundingClientRect(); if(!(r.width>0&&r.height>0)) return null;"
                "return {x:r.x+r.width/2,y:r.y+r.height/2};})())"
            )
            if not pos:
                return False
            page.ws.mouse_click(pos["x"], pos["y"])
            return True
        except cdp.CDPError:
            return False

    if not visible():
        return
    time.sleep(0.5)                                  # 等开启动画结束，坐标才稳定
    click_visible("document.querySelector('.ant-modal .ant-modal-close')")
    for _ in range(5):                               # 1) X 按钮
        time.sleep(0.4)
        if not visible():
            return
    try:                                             # 2) ESC 兜底
        for typ in ("keyDown", "keyUp"):
            page.ws.call("Input.dispatchKeyEvent", {
                "type": typ, "key": "Escape", "code": "Escape",
                "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27,
            })
    except cdp.CDPError:
        pass
    for _ in range(5):
        time.sleep(0.4)
        if not visible():
            return
    click_visible("(function(){const m=[...document.querySelectorAll('.ant-modal')]"
                  ".find(m=>{const r=m.getBoundingClientRect(); return r.width>0||r.height>0;});"
                  "if(!m) return null; return [...m.querySelectorAll('button,[role=button]')]"
                  ".find(e=>/^(知道了|关闭|确定|OK)$/.test((e.innerText||'').trim()));})()")
    for _ in range(5):                               # 3) 「知道了」等按钮
        time.sleep(0.4)
        if not visible():
            return
    raise RuntimeError("「代码详情」弹窗无法关闭，已停止（遮罩会吞掉后续点击）")


def read_submitted_code(page: Page, timeout: float = 15) -> str | None:
    """从『记录』里最近一次"评测通过"的提交中读取当时提交的代码。

    比编辑器更可靠：有些关卡平台不回显已提交代码（编辑器只剩模板，实测五章第 5 关）。
    原理：点开「查看代码」后平台会新建一个 Monaco model，直接读那个 model 的完整内容，
    避免抓带行号和 &nbsp; 的展示文本。
    """
    def click_expr(expr: str) -> bool:
        pos = page.ws.eval_json(
            "JSON.stringify((function(){const el=(" + expr + "); if(!el) return null;"
            "const r=el.getBoundingClientRect(); if(!(r.width>0&&r.height>0)) return null;"
            "return {x:r.x+r.width/2,y:r.y+r.height/2};})())"
        )
        if not pos:
            return False
        page.ws.mouse_click(pos["x"], pos["y"])
        return True

    try:
        before = set(page.ws.eval_json(
            "JSON.stringify(window.Monaco.editor.getModels().map(m=>m.uri.toString()))"
        ) or [])
        # 1) 切到「记录」页签
        if not click_expr(
            "[...document.querySelectorAll('*')].find(e=>(e.innerText||'').trim()==='记录')"
        ):
            return None
        page.ws.wait_for("!!document.querySelector('.ant-table-row')", timeout=timeout)
        # 2) 点最近一次"评测通过"那一行的「查看代码」
        if not click_expr(
            "(function(){const rows=[...document.querySelectorAll('.ant-table-row')];"
            "const row=rows.find(r=>(r.innerText||'').includes('评测通过'));"
            "if(!row) return null;"
            "return [...row.querySelectorAll('*')].find(e=>(e.innerText||'').trim()==='查看代码');})()"
        ):
            return None
        # 3) 等新 model 出现并读取
        code = None
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(0.4)
            models = page.ws.eval_json(
                "JSON.stringify(window.Monaco.editor.getModels().map(m=>({uri:m.uri.toString(), value:m.getValue()})))"
            ) or []
            new = [m for m in models if m["uri"] not in before]
            if new:
                code = new[-1]["value"]
                break
        return code or None
    finally:
        # 4) 关掉弹窗（无论成功失败；关不掉会抛错，避免遮罩悄悄吞掉后续点击）
        close_code_modal(page)


_TEMPLATE_MARKERS = (
    "请在此", "在此填写", "在此处填写", "实现代码", "填写代码",
    "your code here", "your code goes here", "write your code",
    "# todo", "// todo", "/* todo",
)


def looks_like_template(code: str) -> bool:
    """判断编辑器内容是否更像平台模板/占位，而不是用户答案。

    保守策略：至少命中 1 个标记；若只命中 1 个且文本较长（>=400 字符），
    视为正常代码里的注释，避免误伤。空内容也算模板。
    """
    text = str(code or "")
    if not text.strip():
        return True
    low = text.lower()
    hits = sum(1 for marker in _TEMPLATE_MARKERS if marker in low)
    return hits >= 1 and (hits >= 2 or len(text) < 400)


def read_saved_answer(page: Page, st: dict) -> tuple[str | None, str | None, str]:
    """读取当前关卡服务器上已保存的答案。

    返回 (kind, value, note)：kind = 'code'（完整代码）或 'choice'（每题字母列表）；
    读不到则 kind=None。

    单文件代码关（models == 1）**优先读评测记录**：平台可能不回显已提交的代码，
    编辑器里只剩模板/示例（实测采成 public class Demo 这类占位），记录里的才是
    真正提交过的答案。记录非空且不像模板就用记录；记录读不到/也像模板才回退
    编辑器；编辑器也像模板或为空则放弃采集，绝不把占位代码写进档案。
    多文件关走 read_saved_files，路径不变。
    """
    if st.get("hasEditor"):
        # 始终检测「代码文件」下拉：档案里的 multi 可能过期，不能据此跳过，
        # 否则平台后来变成多文件时会把当前 model 当成整关答案采走。
        paths, _ = list_code_files(page)          # 单文件关卡也会有 1 项
        if len(paths) > 1:
            return read_saved_files(page, paths)  # 多文件：逐个点开读
        close_file_menu(page)
        rec_src = ""
        if st.get("models", 0) == 1:
            try:
                rec = read_submitted_code(page)   # 单文件：优先读评测记录
            except (cdp.CDPError, RuntimeError) as e:
                # 记录页签打不开/弹窗关不掉时不能拖垮整章：记录视为没读到，回退编辑器
                rec = None
                log(f"  ! 评测记录读取失败，回退编辑器：{e}")
                try:
                    close_code_modal(page)
                except Exception:
                    pass
                rec_src = "评测记录也没读到"
            else:
                if rec and rec.strip() and not looks_like_template(rec):
                    return "code", rec, f"{len(rec)} 字符（评测记录）"
                rec_src = "评测记录没读到" if not (rec and rec.strip()) else "评测记录也像模板"
        code = read_editor_code(page)             # 记录无效时回退：直接读编辑器
        src = "编辑器" + (f"，{rec_src}" if rec_src else "")
        if not code or not code.strip() or looks_like_template(code):
            if st.get("models", 0) != 1:
                if not code or not code.strip():
                    return None, None, f"编辑器没读到内容，且有 {st.get('models')} 个 model"
                return None, None, "编辑器内容像模板，且无法读取评测记录"
            return None, None, (f"编辑器内容像模板或为空（{rec_src}），"
                                "放弃采集（防止把模板/占位代码写进档案）")
        return "code", code, f"{len(code)} 字符（{src}）"
    if st.get("fillCount", 0) > 0 and st.get("choiceInputs", 0) == 0:
        for _ in range(12):
            try:
                groups = page.ws.eval_json(r"""
JSON.stringify([...document.querySelectorAll('.option')].map(g =>
  [...g.querySelectorAll('textarea')].map(t => t.value)))
""") or []
            except cdp.CDPError:
                groups = []
            if groups and any(any(str(v or "").strip() for v in g) for g in groups):
                blanks = sum(len(g) for g in groups)
                return "fill", groups, f"{len(groups)} 题填空题（{blanks} 空，已采集）"
            time.sleep(0.5)
        return None, None, "没有已保存的填空答案"
    if st.get("choiceCount", 0) > 0:
        # 等服务器保存的选项回显
        for _ in range(12):
            groups = page.ws.eval_json(r"""
JSON.stringify([...document.querySelectorAll('.option')].map(g => {
  const ins = [...g.querySelectorAll('input')];
  const checked = [];
  ins.forEach((inp, i) => { if (inp.checked) checked.push(String.fromCharCode(65 + i)); });
  return checked;
}))
""")
            if groups and any(groups):
                return "choice", groups, f"{len(groups)} 题选择题（已采集）"
            time.sleep(0.5)
        return None, None, "没有已保存的选项"
    return None, None, "未知题型"


def _clean_code(text: str) -> str:
    """统一换行并拒绝 TOML 字面量不允许的控制字符。"""
    text = str(text).replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    bad = sorted({ch for ch in text if ord(ch) < 32 and ch not in "\n\t"})
    if bad:
        raise RuntimeError(f"代码里含有 TOML 不允许的控制字符：{bad!r}，请手动清理后重试")
    return text


def answer_to_toml(kind: str, value) -> str:
    """把采集到的答案转成 TOML 里的 answer 行（多文件则是 files 子块）。"""
    if kind == "files":
        blocks = []
        for path, code in value:
            text = _clean_code(code)
            if "'''" in text:
                raise RuntimeError(
                    f"文件 {path} 的代码里含有三个单引号，无法用字面量字符串写入，请手动粘贴")
            blocks.append(
                "[[chapters.levels.files]]\n"
                f"path = {json.dumps(path, ensure_ascii=False)}\n"
                "answer = '''\n" + text + "\n'''"
            )
        return "\n".join(blocks)
    if kind in ("choice", "fill"):
        return "answer = " + json.dumps(value, ensure_ascii=False)
    text = _clean_code(value)
    if "'''" in text:
        raise RuntimeError("代码里含有三个单引号，无法用字面量字符串写入，请手动粘贴")
    return "answer = '''\n" + text + "\n'''"
