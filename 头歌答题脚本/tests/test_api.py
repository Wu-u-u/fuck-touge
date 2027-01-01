#!/usr/bin/env python3
"""平台只读接口与填空题档案格式自检。"""
import json
import sys
import tomllib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from eduauto import api  # noqa: E402
from eduauto import answers  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"✓ {name}")
    else:
        failed += 1
        print(f"✗ {name} {detail}")


raw = {"challenge_settings": [
    {"challenge_name": "选择题", "passed_status": 2, "evaluate_count": 3,
     "challenge_score": 50.0, "game_score": "50.00"},
    {"challenge_name": "判断题", "passed_status": 0, "evaluate_count": 1,
     "challenge_score": 50.0, "game_score": "25.00"},
    {"challenge_name": "填空题", "passed_status": 0, "evaluate_count": 0,
     "challenge_score": 0.0, "game_score": "0.00"},
]}
with mock.patch.object(api, "_get", return_value=raw):
    rows = api.chapter_rows(None, "123")
check("接口行解析：已通过/已提交/未提交",
      rows == [
          {"name": "选择题", "full": "50.0", "score": "50.00", "status": "已通过"},
          {"name": "判断题", "full": "50.0", "score": "25.00", "status": "已提交"},
          {"name": "填空题", "full": "0.0", "score": "0.00", "status": "未提交"},
      ], f"rows={rows}")

cards_raw = {"homeworks": [
    {"name": "已完成的章", "is_shixun": True, "status": ["提交中"],
     "challenge_count": 2, "finished_challenge_count": 2},
    {"name": "已截止未做", "is_shixun": True, "status": ["已截止"],
     "challenge_count": 2, "finished_challenge_count": 0},
    {"name": "补交中", "is_shixun": True, "status": ["补交中"],
     "challenge_count": 1, "finished_challenge_count": 0},
]}
with mock.patch.object(api, "_session_cookie", return_value="sess"), \
     mock.patch.object(api, "_get", return_value=cards_raw):
    cards = api.classroom_cards(None, "TESTAPI1")
check("课堂卡片接口映射",
      cards and cards[0] == {"name": "已完成的章", "hasStart": True, "closed": False,
                             "done": 2, "total": 2}
      and cards[1]["closed"] is True and cards[2]["closed"] is False,
      f"cards={cards}")

# 签名应随 method/time 变化且为 32 位 hex
s1 = api._signature("GET", "1700000000000")
s2 = api._signature("POST", "1700000000000")
check("签名生成稳定且方法敏感",
      len(s1) == 32 and all(c in "0123456789abcdef" for c in s1) and s1 != s2)

fill_answer = [["对象名", "数据属性"], ["操作"]]
payload = answers.answer_to_toml("fill", fill_answer)
parsed = tomllib.loads(payload)
check("填空题答案 TOML 兼容",
      parsed.get("answer") == fill_answer, f"payload={payload!r} parsed={parsed}")

from eduauto.code import fill_items, answer_fill  # noqa: E402

check("填空题答案二维数组校验",
      fill_items([["a", "b"], ["c"]]) == [["a", "b"], ["c"]])
try:
    fill_items("not-a-list")
    bad_ok = False
except ValueError:
    bad_ok = True
check("填空题非法答案被拒绝", bad_ok)


class FakeFillWS:
    def __init__(self, expected):
        self.expected = expected
        self.calls = 0

    def eval(self, expr):
        return 2                      # 页面两个 .option 组

    def eval_json(self, expr):
        self.calls += 1
        return self.expected


class FakeFillPage:
    def __init__(self, expected):
        self.ws = FakeFillWS(expected)


fake = FakeFillPage(fill_answer)
answer_fill(fake, fill_answer)
check("answer_fill 写入并回读核对", fake.ws.calls >= 1, f"calls={fake.ws.calls}")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
