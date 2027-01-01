#!/usr/bin/env python3
"""run/harvest 流程的汇总/退出码回归测试（不依赖浏览器）。"""
import contextlib
import io
import sys
import tempfile
import tomllib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import eduauto.flows as flows  # noqa: E402
from eduauto.archive import Chapter, Level  # noqa: E402
from eduauto.course import Course  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"✓ {name}")
    else:
        failed += 1
        print(f"✗ {name} {detail}")


class Args:
    chapter = []
    yes = True


class FakePage:
    target = {}
    ws = None


class FakeBrowser:
    pass


CFG = {"edge": {"courses": "http://example"},
       "run": {"answers_dir": "unused", "eval_timeout": 1, "level_timeout": 1}}


def run_case(proc, rows=None, args=None):
    ch = Chapter({"name": "测试章", "homework_id": "123",
                  "levels": [{"name": "L1", "answer": "A", "type": "choice"}]})
    saved = {}
    for name, value in {
        "load_answers": lambda p, **k: [ch],
        "resolve_chapter_args": lambda chs, pats, strict=True: chs,
        "ensure_browser": lambda cfg: FakeBrowser(),
        "current_course": lambda browser, cfg: Course(
            "测试课程", "TEST", "http://example", __import__("pathlib").Path("unused.toml")),
        "classroom_page": lambda browser, cfg, old=None, url=None: FakePage(),
        "ensure_login": lambda browser, ws=None, **k: None,
        "scrape_status": lambda *a, **k: (rows if rows is not None else [
            {"name": "L1", "full": "10", "score": "0", "status": "未通过"}]),
        "process_chapter": proc,
    }.items():
        saved[name] = getattr(flows, name)
        setattr(flows, name, value)
    buf = io.StringIO()
    code = 0
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            try:
                flows.cmd_run(args or Args(), CFG)
            except SystemExit as e:
                code = e.code
    finally:
        for name, value in saved.items():
            setattr(flows, name, value)
    return code, buf.getvalue()


def with_patches(patches: dict, fn):
    """给 flows 模块打补丁跑一次 fn，结束后恢复（含原函数）。"""
    saved = {}
    for name, value in patches.items():
        saved[name] = getattr(flows, name)
        setattr(flows, name, value)
    try:
        return fn()
    finally:
        for name, value in saved.items():
            setattr(flows, name, value)


def catch_exit(fn):
    """跑 fn，接住 SystemExit；返回 (exit_code, 输出)。"""
    buf = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(buf):
        try:
            fn()
        except SystemExit as e:
            code = e.code if e.code is not None else 0
    return code, buf.getvalue()


def abort(*a, **k):
    raise SystemExit(2)


def ok(*a, **k):
    return {"done": 1, "skipped": 0, "failed": 0}


def soft_fail(*a, **k):
    return {"done": 0, "skipped": 0, "failed": 1}


code, out = run_case(abort)
check("run 单章异常默认继续并打印汇总",
      code == 2 and "汇总" in out and "失败 1 关" in out
      and "继续后续章节" in out and "完成（有 1 章失败" in out, f"code={code} out={out}")
def runtime_error(*a, **k):
    raise RuntimeError("下拉收不起来")


code, out = run_case(ok, rows=[{"name": "别的关", "full": "10", "score": "0", "status": "未通过"}])
check("run 详情表关卡名不一致跳过", code == 2 and "关卡名与档案不一致" in out
      and "失败 1 关" in out, f"code={code}")

def keyboard_interrupt(*a, **k):
    raise KeyboardInterrupt


code, out = run_case(keyboard_interrupt)
check("run 捕获 Ctrl+C 并汇总", code == 2 and "汇总" in out
      and "用户中断" in out and "已中止" in out, f"code={code}")

code, out = run_case(runtime_error)
check("run 捕获 RuntimeError 后继续并汇总",
      code == 2 and "汇总" in out and "章节中止" in out
      and "继续后续章节" in out and "完成（有 1 章失败" in out, f"code={code} out={out}")

code, out = run_case(ok)
check("run 成功正常汇总", code == 0 and "汇总" in out and "完成" in out
      and "作答 1 关" in out, f"code={code}")
code, out = run_case(soft_fail)
check("run 软失败（有章失败）→ exit 2",
      code == 2 and "完成（有 1 章失败" in out and "失败 1 关" in out
      and "已中止" not in out, f"code={code} out={out}")


# ── 真实 process_chapter 中途 die：已经作答的关数不能丢 ──────────
class DieRunPage:
    """L1 选择题作答并评测通过后，页面卡在「进不了下一关」。"""
    target = {}
    _st = {"index": 1, "name": "L1", "hasNext": True, "hasPrev": False,
           "hasEditor": False, "choiceCount": 1, "hasEval": True,
           "evalDisabled": False, "failMsgs": 0, "url": "u", "ready": "complete"}

    def __init__(self, *_a, **_k):
        pass

    def state(self):
        return dict(self._st)

    def wait_level(self, want_index=None, timeout=30, need_editor=None):
        return dict(self._st)

    def click_eval(self):
        return True


def run_real_die_case():
    ch = Chapter({"name": "测试章", "homework_id": "123",
                  "levels": [{"name": "L1", "answer": "A", "type": "choice"}]})

    def body():
        return catch_exit(lambda: flows.cmd_run(Args(), CFG))

    patches = {"load_answers": lambda p, **k: [ch],
               "resolve_chapter_args": lambda chs, pats, strict=True: chs,
               "ensure_browser": lambda cfg: FakeBrowser(),
               "current_course": lambda browser, cfg: Course(
                   "测试课程", "TEST", "http://example", Path("unused.toml")),
               "classroom_page": lambda browser, cfg, old=None, url=None: FakePage(),
               "ensure_login": lambda browser, ws=None, **k: None,
               "scrape_status": lambda *a, **k: [
                   {"name": "L1", "full": "10", "score": "0", "status": "未通过"}],
               "Page": DieRunPage,
               "enter_chapter": lambda b, classroom, name, timeout=20, on_fail="die": (
                   {"id": "chap-1", "url": "https://cls.test/tasks/99/555/1"}, None),
               "_open_levels_from_detail": lambda b, t, pg: (t, pg, True),
               "rewind_to_first": lambda page, timeout=60: (
                   {"index": 1, "name": "L1", "hasNext": True, "hasPrev": False}, True),
               "wait_index_change": lambda page, old, timeout=60: {"index": old},
               "advance_level": lambda page, old, timeout=60: {"index": old},
               "wait_outcome": lambda page, ctx, timeout: {
                   "kind": "next", "detail": "评测通过（模拟）"},
               "answer_choice": lambda page, items: None}
    return with_patches(patches, body)


code, out = run_real_die_case()
check("异常后保留部分统计：已作答 1 关可见",
      code == 2 and "完成（有 1 章失败" in out and "第1关评测已通过，但页面无法进入下一关" in out
      and "测试章：作答 1 关，跳过 0 关，失败 1 关" in out,
      f"code={code} out={out}")


# ── harvest 中止：已采答案先写回档案再退出 ──────────────────────
HARVEST_FIX = """# 档案
version = 1

[[chapters]]
name = "第一章"
homework_id = "555"

[[chapters.levels]]
name = "L1"
multi = false
answer = ""
"""


class ScrapeWS:
    """课堂/详情页替身：支撑真实 scrape_status 与 card_progress_js。"""

    def __init__(self, rows, prog):
        self.rows = rows
        self.prog = prog

    def call(self, *a, **k):
        return {}

    def wait_for(self, expr, timeout=30.0, **kw):
        return True    # URL 落地、表格渲染都按成功处理

    def eval(self, expr):
        if "ant-spin-spinning" in expr:
            return False
        if "querySelectorAll('.ant-table-row').length" in expr:
            return len(self.rows)
        if "ant-table-row" in expr:
            return all((r.get("status") or "").strip() for r in self.rows)
        return None

    def eval_json(self, expr):
        if "spin" in expr and "ant-table-row" in expr:
            return {"spin": False, "n": len(self.rows),
                    "ready": all((r.get("status") or "").strip() for r in self.rows)}
        if "ant-table-row" in expr:
            return [dict(r) for r in self.rows]
        if "findCard" in expr:
            return dict(self.prog)
        return None

    def mouse_click(self, *a, **k):
        pass

    def close(self):
        pass


class FlowPage:
    def __init__(self, ws=None, target=None):
        self.ws = ws
        self.target = target or {}


class HarvestBrowser:
    def __init__(self):
        self.closed = []

    def pages(self):
        return []

    def close_target(self, tid):
        self.closed.append(tid)


HARGS = type("HArgs", (), {"chapter": [], "force": False})


def run_harvest_abort(tmp_dir: Path):
    arch = tmp_dir / "answers.toml"
    arch.write_text(HARVEST_FIX, encoding="utf-8")
    hcfg = {"edge": {"courses": "http://example"},
            "run": {"answers_dir": str(tmp_dir / "answers"), "eval_timeout": 1, "level_timeout": 1}}
    browser = HarvestBrowser()
    ws = ScrapeWS([{"name": "L1", "full": "10", "score": "10", "status": "已通过"}],
                  {"done": 1, "total": 1, "name": "第一章"})
    patches = {
        "ensure_browser": lambda cfg: browser,
        "current_course": lambda browser, cfg: Course(
            "第一章", "abc", "https://cls.test/classrooms/abc/shixun_homework", arch),
        "ensure_login": lambda browser, ws=None, **k: None,
        "list_classroom_cards": lambda page, **kwargs: [
            {"name": "第一章", "hasStart": True, "closed": False, "done": 1, "total": 1}],
        "classroom_page": lambda b, cfg, old=None, url=None: FlowPage(
            ws, {"id": "cls-1", "url": "https://cls.test/classrooms/abc/shixun_homework"}),
        "enter_chapter": lambda b, classroom, name, timeout=20, on_fail="die": (
            {"id": "chap-1", "url": "https://cls.test/tasks/99/555/1"}, None),
        "Page": FlowPage,
        "rewind_to_first": lambda page, timeout=60: (
            {"index": 1, "name": "L1", "hasNext": True, "hasPrev": False}, True),
        "read_saved_answer": lambda page, st, **k: ("code", "print(88)", "8 字符"),
        "advance_level": lambda page, old, timeout=60: {"index": old},
    }

    def body():
        return catch_exit(lambda: flows.cmd_harvest(HARGS(), hcfg))
    return with_patches(patches, body), browser, arch


_out_pair, _hb, _arch = run_harvest_abort(Path(tempfile.mkdtemp()))
code, out = _out_pair
with open(_arch, "rb") as _f:
    _data = tomllib.load(_f)
_lv = _data["chapters"][0]["levels"][0]
check("harvest 中止：已采答案写回档案再退出",
      code == 2 and "print(88)" in str(_lv.get("answer", ""))
      and "已写回答案档案：第一章 1 关" in out
      and "采集中止" in out and "chap-1" in _hb.closed,
      f"code={code} lv={_lv} closed={_hb.closed} out={out}")
check("harvest 中止：die 原因与已写回日志仍在",
      "第1关采集后无法进入下一关" in out and "已写回：「L1」" in out, f"out={out}")

# ---------- run -b/--batch：锁定当前课程，按槽位顺序切换 ----------
class BatchPage:
    def __init__(self, tid):
        self.target = {"id": tid}
        self.ws = None


class BatchBrowser:
    def __init__(self):
        self.closed = []

    def close_target(self, tid):
        self.closed.append(tid)


bargs = type("BArgs", (), {"chapter": [], "yes": True, "batch": [2, 1]})()
bcourse = Course("测试课程", "TEST",
                 "https://cls.test/classrooms/TEST/shixun_homework",
                 Path("unused.toml"))
bbrowser = BatchBrowser()
bcalls = []


def batch_run(args, cfg, browser, course):
    bcalls.append(course.code)
    return 0


bpatches = {
    "ensure_browser": lambda cfg: bbrowser,
    "current_course": lambda browser, cfg: bcourse,
    "open_course_list": lambda browser, cfg, old=None, url=None: BatchPage("list"),
    "ensure_login": lambda browser, ws=None, timeout=600: None,
    "list_courses": lambda page: ["测试课程"],
    "select_course": lambda browser, page, name: (
        {"id": "course"}, Course("测试课程", "TEST", bcourse.classroom,
                                 Path("unused.toml"))),
    "_run_selected_course": batch_run,
}
with mock.patch("eduauto.config.setup_slot",
                side_effect=lambda cfg, s: (s, f"/tmp/profile-{s}", "")):
    bcode, bout = with_patches(
        bpatches, lambda: catch_exit(lambda: flows.cmd_run_batch(bargs, CFG)))
check("批量 run 按 -b 参数顺序执行同一课程",
      bcode == 0 and bcalls == ["TEST", "TEST"]
      and "槽位 2：成功" in bout and "槽位 1：成功" in bout,
      f"code={bcode} calls={bcalls} out={bout}")

# ---------- run 自动筛选：已完成的章节不再打开 ----------
_filter_chs = [
    Chapter({"name": "已完成", "levels": [{"name": "L1"}]}),
    Chapter({"name": "进行中", "levels": [{"name": "L1"}]}),
    Chapter({"name": "无卡片", "levels": [{"name": "L1"}]}),
]
_filter_cards = [
    {"name": "已完成", "closed": False, "done": 3, "total": 3},
    {"name": "进行中", "closed": False, "done": 1, "total": 3},
]
_filtered = flows._filter_todo_by_cards(_filter_chs, _filter_cards)
check("run 自动筛选跳过已完成章节",
      [c.name for c in _filtered] == ["进行中", "无卡片"],
      str([c.name for c in _filtered]))

# 多文件关卡在后台真实点击下拉不可靠，必须放弃预加载交给前台流程
_multifile_lv = Level({"name": "多文件关", "multi": True,
                       "files": [{"path": "src/A.java", "answer": "class A {}"}]})
check("多文件关卡不预加载",
      flows._fill_preloaded_level(None, {}, _multifile_lv) is False)

# ---------- run 预加载：下一章先初始化并填第一关，再交给 process ----------
_pipeline_chs = [
    Chapter({"name": f"预加载章{i}", "homework_id": str(i),
             "levels": [{"name": "L1", "answer": "A", "type": "choice"}]})
    for i in (1, 2, 3)
]
_events = []


def _fake_prepare(browser, cfg, course, ch):
    _events.append(("prepare", ch.name))
    return (ch.name, {"id": "pre-" + ch.name}, FakePage(),
            {"index": 1, "name": "L1", "hasEditor": False, "choiceCount": 1})


def _fake_process(browser, classroom, cfg, ch, rows, stats=None, preopened=None, **kwargs):
    _events.append(("process", ch.name,
                    preopened[0].get("id") if preopened else None))
    stats = stats or {"done": 0, "skipped": 0, "failed": 0}
    stats["done"] += 1
    return stats


_pipeline_patches = {
    "load_answers": lambda p, **k: _pipeline_chs,
    "resolve_chapter_args": lambda chs, pats, strict=True: chs,
    "ensure_browser": lambda cfg: FakeBrowser(),
    "current_course": lambda browser, cfg: Course(
        "测试课程", "TEST", "http://example", Path("unused.toml")),
    "classroom_page": lambda browser, cfg, old=None, url=None: FakePage(),
    "ensure_login": lambda browser, ws=None, **k: None,
    "scrape_status": lambda *a, **k: [
        {"name": "L1", "full": "10", "score": "0", "status": "未通过"}],
    "prepare_chapter": _fake_prepare,
    "process_chapter": _fake_process,
}
_pipeline_code, _pipeline_out = with_patches(
    _pipeline_patches,
    lambda: catch_exit(lambda: flows._run_selected_course(
        Args(), CFG, FakeBrowser(),
        Course("测试课程", "TEST", "http://example", Path("unused.toml")))))
_pipeline_process = [e for e in _events if e[0] == "process"]
check("run 预加载流水线按时接管下一章",
      _pipeline_code == 0
      and [e[1] for e in _pipeline_process] == ["预加载章1", "预加载章2", "预加载章3"]
      and _pipeline_process[1][2] == "pre-预加载章2"
      and _pipeline_process[2][2] == "pre-预加载章3"
      and ("prepare", "预加载章2") in _events
      and ("prepare", "预加载章3") in _events,
      f"code={_pipeline_code} events={_events} out={_pipeline_out}")


# ---------- AI 自动补空答案：直接写档案 ----------
import tempfile as _tempfile
from unittest.mock import patch as _patch

_ai_tmp = Path(_tempfile.mkdtemp())
_ai_arch = _ai_tmp / "ai-auto.toml"
_ai_arch.write_text(
    "[[chapters]]\nname = \"AI章\"\nhomework_id = \"1\"\n\n"
    "[[chapters.levels]]\nname = \"L1\"\nanswer = \"\"\n",
    encoding="utf-8")
_ai_ch = Chapter({"name": "AI章", "homework_id": "1",
                  "levels": [{"name": "L1", "answer": ""}]})
class _AIWS:
    def eval(self, expr):
        return "题目：1+1 等于几？ A)1 B)2"
class _AIPage:
    ws = _AIWS()
_ai_cfg = {"run": {"answers": str(_ai_arch), "ai": True}}
with _patch.object(flows, "draft_answer", lambda *a, **k: "B"):
    _ok = flows._ai_fill_answer(_AIPage(), {"choiceCount": 2}, _ai_ch.levels[0], _ai_ch, 1, _ai_cfg)
_ai_data = tomllib.loads(_ai_arch.read_text(encoding="utf-8"))
check("AI 自动填空答案并写档案",
      _ok and _ai_ch.levels[0].answer == "B"
      and _ai_data["chapters"][0]["levels"][0]["answer"] == "B",
      f"ok={_ok} lv={_ai_ch.levels[0].answer} data={_ai_data}")

# 代码题必须把编辑器模板（尤其已有 main）交给 AI，且提示不要重复 main
_ai_code_arch = _ai_tmp / "ai-code.toml"
_ai_code_arch.write_text(
    "[[chapters]]\nname = \"Code章\"\nhomework_id = \"3\"\n\n"
    "[[chapters.levels]]\nname = \"L1\"\nanswer = \"\"\n",
    encoding="utf-8")
_ai_code_ch = Chapter({"name": "Code章", "homework_id": "3",
                       "levels": [{"name": "L1", "answer": ""}]})
_ai_code_prompt = {}
def _capture_code(prompt, cfg, **kwargs):
    _ai_code_prompt["text"] = prompt
    return "#include <iostream>\nint f(int x){return x;}"
with _patch.object(flows, "read_editor_code", lambda page, timeout=5: "#include <iostream>\nint main(){return 0;}"), \
     _patch.object(flows, "draft_answer", _capture_code):
    _code_ok = flows._ai_fill_answer(_AIPage(), {"hasEditor": True}, _ai_code_ch.levels[0],
                                     _ai_code_ch, 1, {"run": {"answers": str(_ai_code_arch), "ai": True}})
check("AI 代码题提示包含编辑器模板并禁止重复 main",
      _code_ok and "#include <iostream>" in _ai_code_prompt.get("text", "")
      and "不要再定义 main" in _ai_code_prompt.get("text", ""),
      f"ok={_code_ok} prompt={_ai_code_prompt.get('text','')[:200]}")

# AI 失败后二次修正：错误和上次答案必须进入提示，并写回档案
_ai_retry_arch = _ai_tmp / "ai-retry.toml"
_ai_retry_arch.write_text(
    "[[chapters]]\nname = \"Retry章\"\nhomework_id = \"4\"\n\n"
    "[[chapters.levels]]\nname = \"L1\"\nanswer = \"int old() {}\"\n",
    encoding="utf-8")
_ai_retry_ch = Chapter({"name": "Retry章", "homework_id": "4",
                        "levels": [{"name": "L1", "answer": "int old() {}"}]})
_ai_retry_prompt = {}
def _capture_retry(prompt, cfg, **kwargs):
    _ai_retry_prompt["text"] = prompt
    return "#include <iostream>\nint fixed() { return 1; }"
with _patch.object(flows, "read_editor_code", lambda page, timeout=5: "int old() {}"), \
     _patch.object(flows, "draft_answer", _capture_retry):
    _retry_ok = flows._ai_retry_after_failure(
        _AIPage(), {"hasEditor": True}, _ai_retry_ch.levels[0], _ai_retry_ch, 1,
        {"run": {"answers": str(_ai_retry_arch), "ai": True}},
        "int old() {}", "compile error: missing include")
check("AI 失败二次修正携带错误并写回",
      _retry_ok and "compile error" in _ai_retry_prompt.get("text", "")
      and "int old" in _ai_retry_prompt.get("text", "")
      and "int fixed" in _ai_retry_ch.levels[0].answer,
      f"ok={_retry_ok} prompt={_ai_retry_prompt.get('text','')[:200]}")

_ai_mf_arch = _ai_tmp / "ai-mf.toml"
_ai_mf_arch.write_text(
    "[[chapters]]\nname = \"MF章\"\nhomework_id = \"2\"\n\n"
    "[[chapters.levels]]\nname = \"L1\"\nmulti = true\nanswer = \"\"\n",
    encoding="utf-8")
_ai_mf_ch = Chapter({"name": "MF章", "homework_id": "2",
                     "levels": [{"name": "L1", "multi": True}]})
_ai_mf_cfg = {"run": {"answers": str(_ai_mf_arch), "ai": True}}
with _patch.object(flows, "draft_answer", lambda *a, **k: "class X {}"), \
     _patch.object(flows, "list_code_files", lambda page: (["src/A.java", "src/B.java"], "")), \
     _patch.object(flows, "record_operation", lambda *a, **k: None):
    _mf_ok = flows._ai_fill_answer(_AIPage(), {"hasEditor": True}, _ai_mf_ch.levels[0], _ai_mf_ch, 1, _ai_mf_cfg)
_ai_mf_data = tomllib.loads(_ai_mf_arch.read_text(encoding="utf-8"))
_ai_mf_files = _ai_mf_data["chapters"][0]["levels"][0].get("files", [])
check("AI 自动填多文件答案并写档案",
      _mf_ok and len(_ai_mf_files) == 2
      and [x["path"] for x in _ai_mf_files] == ["src/A.java", "src/B.java"]
      and all(x["answer"].strip() for x in _ai_mf_files),
      f"ok={_mf_ok} files={_ai_mf_files} data={_ai_mf_data}")


# ---------- 缺答案只跳过本章，不 break 整轮 ----------
_missing_chs = [
    Chapter({"name": "缺答案章", "homework_id": "1",
             "levels": [{"name": "L1", "answer": "", "type": "choice"}]}),
    Chapter({"name": "后续章", "homework_id": "2",
             "levels": [{"name": "L1", "answer": "A", "type": "choice"}]}),
]
_missing_events = []
def _missing_process(browser, classroom, cfg, ch, rows, stats=None, preopened=None, **kwargs):
    _missing_events.append(ch.name)
    s = stats or {"done": 0, "skipped": 0, "failed": 0, "missing": 0}
    s["done"] += 1
    return s
_missing_patches = {
    "load_answers": lambda p, **k: _missing_chs,
    "resolve_chapter_args": lambda chs, pats, strict=True: chs,
    "ensure_browser": lambda cfg: FakeBrowser(),
    "current_course": lambda browser, cfg: Course("测试课程", "TEST", "http://example", Path("unused.toml")),
    "classroom_page": lambda browser, cfg, old=None, url=None: FakePage(),
    "ensure_login": lambda browser, ws=None, **k: None,
    "scrape_status": lambda *a, **k: [{"name": "L1", "full": "10", "score": "0", "status": "未通过"}],
    "process_chapter": _missing_process,
}
_missing_buf = io.StringIO()
with_patches(
    _missing_patches,
    lambda: None)
# 直接调用以便拿到返回值（catch_exit 只接 SystemExit，不接普通 return）
_saved = {}
for _name, _value in _missing_patches.items():
    _saved[_name] = getattr(flows, _name)
    setattr(flows, _name, _value)
try:
    with contextlib.redirect_stdout(_missing_buf):
        _missing_code = flows._run_selected_course(
            Args(), CFG, FakeBrowser(),
            Course("测试课程", "TEST", "http://example", Path("unused.toml")))
finally:
    for _name, _value in _saved.items():
        setattr(flows, _name, _value)
_missing_out = _missing_buf.getvalue()
check("缺答案章跳过但继续后续章",
      _missing_code == 2 and _missing_events == ["后续章"]
      and "缺答案章" in _missing_out and "后续章" in _missing_out,
      f"code={_missing_code} events={_missing_events} out={_missing_out}")

# 单章异常后仍执行后续章节
_keep_chs = [
    Chapter({"name": "失败章", "homework_id": "1",
             "levels": [{"name": "L1", "answer": "A", "type": "choice"}]}),
    Chapter({"name": "后续章", "homework_id": "2",
             "levels": [{"name": "L1", "answer": "A", "type": "choice"}]}),
]
_keep_events = []
def _keep_process(browser, classroom, cfg, ch, rows, stats=None, preopened=None, **kwargs):
    _keep_events.append(ch.name)
    if ch.name == "失败章":
        raise SystemExit(2)
    stats = stats or {"done": 0, "skipped": 0, "failed": 0, "missing": 0}
    stats["done"] += 1
    return stats
_keep_patches = {
    "load_answers": lambda p, **k: _keep_chs,
    "resolve_chapter_args": lambda chs, pats, strict=True: chs,
    "ensure_browser": lambda cfg: FakeBrowser(),
    "current_course": lambda browser, cfg: Course("测试课程", "TEST", "http://example", Path("unused.toml")),
    "classroom_page": lambda browser, cfg, old=None, url=None: FakePage(),
    "ensure_login": lambda browser, ws=None, **k: None,
    "scrape_status": lambda *a, **k: [{"name": "L1", "full": "10", "score": "0", "status": "未通过"}],
    "prepare_chapter": lambda *a, **k: None,
    "process_chapter": _keep_process,
}
_saved_keep = {}
for _name, _value in _keep_patches.items():
    _saved_keep[_name] = getattr(flows, _name)
    setattr(flows, _name, _value)
try:
    _keep_buf = io.StringIO()
    with contextlib.redirect_stdout(_keep_buf):
        _keep_code = flows._run_selected_course(
            Args(), CFG, FakeBrowser(),
            Course("测试课程", "TEST", "http://example", Path("unused.toml")))
finally:
    for _name, _value in _saved_keep.items():
        setattr(flows, _name, _value)
_keep_out = _keep_buf.getvalue()
check("单章失败后默认继续后续章",
      _keep_code == 2 and _keep_events == ["失败章", "后续章"]
      and "继续后续章节" in _keep_out,
      f"code={_keep_code} events={_keep_events} out={_keep_out}")

_cn_chs = [Chapter({"name": "【离散数学（2026秋）】第6章 代数结构", "homework_id": "1",
                    "levels": []})]
_cn_hits = flows.resolve_chapter_args(_cn_chs, ["第六章"], strict=False)
check("章节匹配「第六章」等价「第6章」",
      [c.name for c in _cn_hits] == ["【离散数学（2026秋）】第6章 代数结构"],
      f"hits={[c.name for c in _cn_hits]}")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
