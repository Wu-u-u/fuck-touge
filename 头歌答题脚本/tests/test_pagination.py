#!/usr/bin/env python3
"""课堂列表分页读取测试。"""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import eduauto.flows as flows  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"✓ {name}")
    else:
        failed += 1
        print(f"✗ {name} {detail}")


class PagerWS:
    def __init__(self):
        self.page = 1

    def eval(self, expr):
        if "listItem" in expr:
            return 1
        return ""

    def eval_json(self, expr):
        if "ant-pagination-item" in expr:
            return [1, 2]
        if "listItem" in expr:
            return [{"name": f"page{self.page}", "hasStart": True,
                     "closed": False, "done": 0, "total": 1}]
        return []

    def wait_for(self, *a, **k):
        return True


class PagerPage:
    def __init__(self):
        self.ws = PagerWS()

    def click_expr(self, expr):
        if "ant-pagination-item-2" in expr:
            self.ws.page = 2
            return True
        if "ant-pagination-item-1" in expr:
            self.ws.page = 1
            return True
        return False


with mock.patch.object(flows.time, "sleep", lambda *_: None):
    cards = flows.list_classroom_cards(PagerPage(), all_pages=True)
check("list_classroom_cards 翻第二页",
      [c["name"] for c in cards] == ["page1", "page2"], repr(cards))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
