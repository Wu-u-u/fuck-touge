#!/usr/bin/env python3
"""章末详情复核：提交成功≠满分。"""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import eduauto.flows as flows  # noqa: E402
from eduauto import answers  # noqa: E402
from eduauto.archive import Chapter  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"✓ {name}")
    else:
        failed += 1
        print(f"✗ {name} {detail}")


ST = {"index": 1, "name": "L1", "hasNext": False, "hasPrev": False,
      "hasEditor": False, "choiceCount": 1, "hasEval": True,
      "evalDisabled": False, "failMsgs": 0, "url": "u", "ready": "complete"}


class FakePage:
    def __init__(self, *_a, **_k):
        self.target = {"id": "task-1"}
        self.ws = None

    def state(self):
        return dict(ST)

    def wait_level(self, **_k):
        return dict(ST)

    def click_eval(self):
        return True


class FakeBrowser:
    def close_target(self, *_a):
        pass

    def activate(self, *_a):
        pass


def patch(name, value):
    old = getattr(flows, name)
    setattr(flows, name, value)
    return old


ch = Chapter({"name": "测试章", "homework_id": "123",
              "levels": [{"name": "L1", "answer": "A", "type": "choice"}]})
rows = [{"name": "L1", "full": "10", "score": "0", "status": "未通过"}]
saved = {
    "enter_chapter": patch("enter_chapter", lambda *a, **k: ({"id": "task-1"}, None)),
    "Page": patch("Page", FakePage),
    "_open_levels_from_detail": patch("_open_levels_from_detail", lambda b, t, p: (t, p, True)),
    "rewind_to_first": patch("rewind_to_first", lambda p, timeout=60: (dict(ST), True)),
    "close_file_menu": patch("close_file_menu", lambda p: True),
    "answer_choice": patch("answer_choice", lambda p, a: None),
    "read_test_result": patch("read_test_result", lambda p: None),
    "wait_outcome": patch("wait_outcome", lambda p, c, t: {
        "kind": "submitted", "last": True, "detail": "提交成功"}),
    "scrape_status": patch("scrape_status", lambda *a, **k: list(rows)),
}
_old_sleep = flows.time.sleep
flows.time.sleep = lambda *_: None
try:
    stats = {"done": 0, "skipped": 0, "failed": 0}
    ret = flows.process_chapter(
        FakeBrowser(), FakePage(), {"run": {"answers": "x", "eval_timeout": 1}},
        ch, rows, stats=stats, course=type("C", (), {"classroom": "https://x"})())
finally:
    flows.time.sleep = _old_sleep
    for k, v in saved.items():
        setattr(flows, k, v)

check("提交成功但详情显示未满分时不误报完成",
      ret["done"] == 0 and ret["failed"] == 1, repr(ret))

class WaitPage:
    def state(self):
        return {"index": 1, "url": "u", "popup": False, "failMsgs": 0}
    class ws:
        @staticmethod
        def eval(expr):
            return True


wait_ctx = {"index0": 1, "url0": "u", "fail0": 0, "is_last": True,
            "test_result0": "same"}
old_panel = {"cls": "test-result success", "text": "same", "new": False}
new_panel = {"cls": "test-result success", "text": "same", "new": True}
with mock.patch.object(answers, "read_test_result", return_value=old_panel), \
     mock.patch.object(answers, "probe_state", return_value={"toasts": []}):
    out_old = answers.wait_outcome(WaitPage(), wait_ctx, 0.6)
with mock.patch.object(answers, "read_test_result", return_value=new_panel), \
     mock.patch.object(answers, "probe_state", return_value={"toasts": []}):
    out_new = answers.wait_outcome(WaitPage(), wait_ctx, 0.6)
check("旧 success 面板不当作本次提交", out_old["kind"] == "timeout", repr(out_old))
check("新 success 面板当作本次提交", out_new["kind"] == "submitted", repr(out_new))

fail_panel = {"cls": "test-result failer", "text": "0 / 93 题目结果不匹配", "new": True}
with mock.patch.object(answers, "read_test_result", return_value=fail_panel), \
     mock.patch.object(answers, "probe_state", return_value={"toasts": []}):
    out_fail = answers.wait_outcome(WaitPage(), wait_ctx, 0.6)
check("新的 failer 面板判定失败", out_fail["kind"] == "fail", repr(out_fail))

# 自动跳关与脚本兜底同时生效时，不能点两次而跳过中间关卡
class JumpPage:
    def __init__(self, index, jump_to=None):
        self.index = index
        self.jump_to = jump_to
        self.clicks = []

    def state(self):
        return {"index": self.index, "ready": "complete"}

    def wait_level(self, want_index=None, timeout=30, need_editor=None):
        return dict(self.state())

    def click_toolbar(self, label):
        self.clicks.append(label)
        if label == "下一关":
            self.index = self.jump_to or self.index + 1
        elif label == "上一关" and self.index > 1:
            self.index -= 1
        return True


_old_ws_sleep = flows.time.sleep
flows.time.sleep = lambda *_: None
try:
    p = JumpPage(index=2)                      # 插件已跳到第2关，脚本超时后再调 advance_level(1)
    st = flows.advance_level(p, 1)
    check("已在下一关时不再点「下一关」", st.get("index") == 2 and not p.clicks,
          f"{st} clicks={p.clicks}")

    p2 = JumpPage(index=1, jump_to=3)          # 双跳：1→3，应自动退回第2关
    st2 = flows.advance_level(p2, 1)
    check("一次跳两关会退回漏掉的下一关",
          st2.get("index") == 2 and p2.clicks == ["下一关", "上一关"],
          f"{st2} clicks={p2.clicks}")
finally:
    flows.time.sleep = _old_ws_sleep

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
