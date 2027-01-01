"""harvest/run 命令流程与档案状态输出（v0.9.13 从答题.py 抽出）。"""

from __future__ import annotations

from pathlib import Path
import json
import re
import sys
import threading
import time

import cdp
from eduauto import status as script_status
from eduauto.page import Page
from eduauto.archive import (Chapter, cn_to_int, find_level, load_answers, sync_chapter_name,
                             write_back_answers, write_scan_skeleton)
from eduauto.util import die, fmt_secs, log, norm
from eduauto.answers import (answer_to_toml, mark_test_result, read_editor_code,
                            read_saved_answer, read_test_result, wait_outcome)
from eduauto.ai import AIError, draft_answer, record_operation
from eduauto.browser import classroom_page, ensure_browser, ensure_login, stop_browser
from eduauto.config import load_course_order, load_state, remember_course_order, setup_slot
from eduauto.course import (choose_course, current_course, ensure_answers_file,
                            find_answers_file, list_courses, open_course_list, select_course)
from eduauto.code import answer_choice, answer_fill, choice_letters, close_file_menu, list_code_files, set_code, write_files
from eduauto.workspace import ChapterEnterError, advance_level, card_progress_js, enter_chapter, is_passed_row, rewind_to_first, rewind_to_index, row_at, scrape_status, wait_index_change, _ENTER_LOCK


class ChapterIncomplete(RuntimeError):
    """本章缺答案/档案不完整；跳过本章，不终止整轮。"""


FAIL_LABELS = {
    "missing": "缺答案",
    "status": "状态/详情",
    "entry": "进入章节",
    "write": "写入",
    "choice": "选项",
    "eval": "评测响应",
    "eval_fail": "评测未通过",
    "eval_timeout": "评测超时",
    "navigation": "跳关",
    "exception": "异常",
}


def _chapter_norm(s: str) -> str:
    """章节名匹配键：空白归一化，并把「第六章」视作「第6章」。"""
    def repl(m):
        n = cn_to_int(m.group(1))
        return f"第{n}章" if n is not None else m.group(0)
    return re.sub(r"第([零一二两三四五六七八九十]+)章", repl, norm(s))


def _book_matches(chapters, name: str) -> list:
    """返回与卡片名匹配的档案章节：完全相等优先，其次双向子串。"""
    n = _chapter_norm(name)
    exact = [c for c in chapters if _chapter_norm(c.name) == n]
    if exact:
        return exact
    return [c for c in chapters
            if n and (n in _chapter_norm(c.name) or _chapter_norm(c.name) in n)]


def _book_lookup(chapters, name: str):
    """唯一匹配时返回章节；0 个或多个模糊命中都返回 None（多命中不猜）。"""
    hits = _book_matches(chapters, name)
    return hits[0] if len(hits) == 1 else None


def list_classroom_cards(page: Page, *, all_pages: bool = False) -> list[dict]:
    """读课堂章节卡片（名称 / 是否可进入 / 进度 / 是否已截止）。

    优先走课程 homework_commons 只读接口；接口不可用时回退课堂页 DOM 扫描。
    all_pages=True 时 DOM 回退会翻完分页再回到第 1 页，供 run 自动筛选使用。
    """
    try:
        from eduauto import api
        cur_url = str(page.ws.eval("location.href") or "")
        m_cid = re.search(r"/classrooms/([^/]+)/", cur_url)
        if m_cid:
            cards = api.classroom_cards(page, m_cid.group(1))
            if cards is not None:
                return cards
    except Exception:
        pass
    # 卡片异步渲染：先等列表出现（最多 30 秒），避免读到空列表
    for _ in range(60):
        try:
            if page.ws.eval("document.querySelectorAll('[class*=\"listItem\"]').length") > 0:
                break
        except cdp.CDPError:
            pass
        time.sleep(0.5)

    def read_cards() -> list[dict]:
        return page.ws.eval_json(r"""
JSON.stringify([...document.querySelectorAll('[class*="listItem"]')].map(c => {
  const t = (c.innerText||'').split('\n').map(s=>s.trim()).filter(Boolean);
  const hasStart = [...c.querySelectorAll('*')].some(el => (el.innerText||'').trim() === '开始学习');
  const prog = (c.innerText||'').match(/(\d+)\s*\/\s*(\d+)/);
  const raw = c.innerText || '';
  const closed = raw.includes('已截止') || (raw.includes('查看作品') && !hasStart);
  // 卡片标题前可能有多个状态标签（提交中 / 已开启补交 / 补交中），
  // 不能固定取 t[1]；优先读标题节点，读不到再退回状态标签之后的首行。
  const nameEl = c.querySelector('[class*="name___"]');
  const name = ((nameEl && nameEl.innerText) || t[1] || '').trim();
  return {name, hasStart, closed,
          done: prog ? +prog[1] : 0, total: prog ? +prog[2] : 0};
}).filter(c => c.name))
""") or []

    cards = read_cards()
    if all_pages:
        try:
            nums = page.ws.eval_json(
                "JSON.stringify([...document.querySelectorAll('.ant-pagination-item')]"
                ".map(e=>parseInt(e.innerText,10)).filter(n=>n>1))"
            ) or []
        except cdp.CDPError:
            nums = []
        seen = {str(c.get("name") or "") for c in cards}
        for n in sorted(set(int(x) for x in nums)):
            if not page.click_expr(f"document.querySelector('.ant-pagination-item-{n}')"):
                continue
            page.ws.wait_for(
                "document.querySelectorAll('[class*=\"listItem\"]').length > 0",
                timeout=10,
            )
            time.sleep(0.6)
            for c in read_cards():
                name = str(c.get("name") or "")
                if name and name not in seen:
                    seen.add(name)
                    cards.append(c)
        # 回到第 1 页，后续 enter_chapter 仍在第一页查找
        page.click_expr("document.querySelector('.ant-pagination-item-1')")
        time.sleep(0.6)
    if not cards:
        log("  ! 课堂页没有读到章节卡片（页面可能还没加载完，稍后重试）")
    return cards


def harvest_levels(page: Page, passed: set, ch: "Chapter | None", force: bool,
                   collected: "dict | None" = None) -> dict:
    """在章节页里走一遍关卡，采集 passed 集合里关卡的答案。

    collected 可传外部 dict（cmd_harvest 这样用）：本章中途 die 退出时，
    已采到的答案仍在那个 dict 里，外层还能写回档案，不再随异常丢掉。
    """
    if collected is None:
        collected = {}
    st, reached_first = rewind_to_first(page)
    if not reached_first:
        idx = st.get("index")
        log(f"  ! 无法回到第 1 关（当前停在第{idx or '?'}关），停止采集本章，"
            "已采结果保留")
        return collected
    guard = 0
    while guard < 50:
        guard += 1
        idx = st.get("index")
        if not idx:
            log("  ! 页面状态读取失败，停止采集本章")
            break
        if idx in passed:
            lv = find_level(ch, idx, st.get("name") or "") if ch is not None else None
            if not force and lv is not None and not lv.answer_empty():
                log(f"  · 第{idx}关「{st.get('name')}」已有答案，跳过采集（-f 可强制重采）")
            else:
                kind, value, note = read_saved_answer(page, st)
                if kind:
                    try:
                        multi_flag = False if kind == "code" else (True if kind == "files" else None)
                        collected[idx] = {"answer": answer_to_toml(kind, value),
                                          "multi": multi_flag,
                                          "name": st.get("name") or ""}
                        log(f"  ✓ 第{idx}关「{st.get('name')}」：{note}")
                    except RuntimeError as e:
                        log(f"  ! 第{idx}关采集失败：{e}")
                else:
                    log(f"  ! 第{idx}关没采到答案：{note}")
        if not st.get("hasNext"):
            break
        st = advance_level(page, idx)
        if st.get("index") == idx:
            die(f"第{idx}关采集后无法进入下一关（可能被弹窗/遮罩挡住），已暂停。")
    return collected


def _write_skeleton(answers_path: Path, name: str, hid: str, rows: list[dict],
                    collected: "dict | None" = None) -> bool:
    """写入骨架；返回档案文件是否真的变化（用来避免虚报“已补骨架”）。"""
    before = answers_path.read_bytes() if answers_path.exists() else None
    levels = []
    for i, r in enumerate(rows, 1):
        lv: dict = {"name": r["name"]}
        c = (collected or {}).get(i)
        if c and isinstance(c, dict) and c.get("multi") is not None:
            lv["multi"] = c["multi"]
        levels.append(lv)
    write_scan_skeleton(answers_path, [{"name": name, "homework_id": hid, "levels": levels}])
    after = answers_path.read_bytes() if answers_path.exists() else None
    return before != after



def _reload_chapter(answers_path: Path, name: str) -> "Chapter | None":
    """补骨架后重新加载章节，避免内存里的旧 levels 漏掉新增关卡。"""
    for c in load_answers(answers_path, missing_ok=True):
        if norm(c.name) == norm(name):
            return c
    return None


def _open_levels_from_detail(browser: cdp.Browser, target: dict, page: Page):
    # 和 enter_chapter 共用一把锁：点击详情页的进入按钮会开新标签页，
    # 若与另一线程的 enter_chapter 并发，对方会把新标签误认成自己的（串章）。
    with _ENTER_LOCK:
        return _open_levels_from_detail_locked(browser, target, page)


def _open_levels_from_detail_locked(browser: cdp.Browser, target: dict, page: Page):
    """进入章节若落在详情页，点「查看实战/继续挑战/进入实训」进关卡。

    返回 (target, page, ok)；成功进入时 target/page 已切换到关卡标签页。
    按钮可能异步渲染，先等它出现；点击后既接受新标签页，也接受当前页跳转。
    """
    if "/detail" not in (target["url"] or ""):
        return target, page, True
    # 补交/已提交章节的详情页常以**后台标签页**打开；后台标签页收不到
    # 真实鼠标点击，「查看实战」会一动不动。先切到前台再点。
    try:
        if page.ws.eval("document.visibilityState") != "visible":
            page.ws.call("Page.bringToFront")
            time.sleep(0.4)
    except cdp.CDPError:
        pass
    before = {p["id"] for p in browser.pages()}
    clicked = False
    deadline = time.time() + 15
    while time.time() < deadline and not clicked:
        for btn_text in ("查看实战", "继续挑战", "进入实训", "开启挑战"):
            if page.click_expr(
                "[...document.querySelectorAll('a,button')].find("
                f"e=>(e.innerText||'').trim()==={json.dumps(btn_text)})"
            ):
                clicked = True
                break
        if not clicked:
            time.sleep(0.5)
    if not clicked:
        return target, page, False
    deadline = time.time() + 20
    while time.time() < deadline:
        time.sleep(0.4)
        cur = next((p for p in browser.pages() if p["id"] == target["id"]), None)
        if cur and "/tasks/" in (cur.get("url") or ""):
            return cur, Page(browser.attach(cur), cur), True
        nxt = [p for p in browser.pages()
               if p["id"] not in before and "/tasks/" in (p.get("url") or "")]
        if nxt:
            browser.close_target(target["id"])
            target = nxt[0]
            return target, Page(browser.attach(target), target), True
    return target, page, False


def _match_card(cards: list[dict], name: str) -> dict | None:
    """在课堂卡片里唯一匹配一个章节名（完全相等优先，其次双向子串）。"""
    n = norm(name)
    exact = [c for c in cards if norm(str(c.get("name") or "")) == n]
    fuzzy = [c for c in cards
             if n and (n in norm(str(c.get("name") or ""))
                       or norm(str(c.get("name") or "")) in n)]
    hits = exact or fuzzy
    return hits[0] if len(hits) == 1 else None


def _filter_todo_by_cards(todo: list[Chapter], cards: list[dict]) -> list[Chapter]:
    """按课堂卡片的 done/total 先排除已完成/已截止章节，避免白开详情页。"""
    if not cards:
        return todo
    keep = []
    for ch in todo:
        ns = norm(ch.name)
        exact = [c for c in cards if norm(str(c.get("name") or "")) == ns]
        fuzzy = [c for c in cards
                 if ns and (ns in norm(str(c.get("name") or ""))
                            or norm(str(c.get("name") or "")) in ns)]
        hits = exact or fuzzy
        if len(hits) != 1:
            keep.append(ch)          # 卡片没对上/有歧义时保留，交给详情页判断
            continue
        card = hits[0]
        total = int(card.get("total") or 0)
        done = int(card.get("done") or 0)
        if card.get("closed") or (total > 0 and done >= total):
            log(f"  · 已自动跳过：{ch.name}（{done}/{total}，"
                f"{'已截止' if card.get('closed') else '已完成'}）")
            continue
        keep.append(ch)
    return keep


def _rows_match_levels(rows: list[dict], ch: Chapter) -> bool:
    """详情表前缀是否与档案一致（防止复用标签页时读到上一章旧表）。

    允许 rows 比档案多（平台新增了关卡，后续走补骨架）；rows 比档案短
    或前 len(ch.levels) 个名字不一致则视为旧表/异常，拒绝。
    """
    if len(rows) < len(ch.levels):
        return False
    for row, lv in zip(rows, ch.levels):
        if norm(str(row.get("name") or "")) != norm(lv.name):
            return False
    return True


def cmd_harvest(args, cfg: dict) -> None:
    """扫描 + 采集（v0.9.12 合并 scan）。

    · 不带章节参数：自动发现课堂里的全部章节；
    · 已截止章节（只有「查看作品」）：只提示，不建骨架、不采集；
    · 档案里没有的章节：先补骨架；有已满分关卡再逐关采集；
    · 档案里已有、且已满分关卡的答案都齐了：整章跳过（-f 强制重采）。
    """
    browser = ensure_browser(cfg)
    course = current_course(browser, cfg)
    if course is None:
        die("没有当前课程：先 python3 答题.py cd -ls，再 python3 答题.py cd 序号/课程名")
    answers_path = course.answers or find_answers_file(cfg, course.code)
    if answers_path is None:
        die(f"课程「{course.name}」还没有答案档案：先 python3 答题.py cd {course.name}")
    cfg["run"]["answers"] = str(answers_path)   # 内部错误提示复用
    chapters = load_answers(answers_path, missing_ok=True)
    todo: list[Chapter] | None = None
    if args.chapter:
        todo = resolve_chapter_args(chapters, args.chapter, strict=False)
    classroom = classroom_page(browser, cfg, url=course.classroom)
    ensure_login(browser, classroom.ws)
    script_status.set_state("running", "扫描/采集")
    script_status.set_context(course=course.name, chapter="", level="")

    if args.chapter:
        targets = [{"name": ch.name, "ch": ch, "card": None} for ch in (todo or [])]
        covered = {_chapter_norm(t["name"]) for t in targets}

        def _in_archive(pat: str) -> bool:
            pn = _chapter_norm(pat)
            return any(pn and (pn in _chapter_norm(c.name)
                               or _chapter_norm(c.name) in pn) for c in chapters)

        unmatched = [pat for pat in args.chapter if not _in_archive(pat)]
        if unmatched:
            classroom = classroom_page(browser, cfg, old=classroom, url=course.classroom)
            for card in list_classroom_cards(classroom, all_pages=True):
                cn = _chapter_norm(card["name"])
                if cn in covered:
                    continue
                hits = _book_matches(chapters, card["name"])
                if len(hits) > 1:
                    log(f"  ! 卡片「{card['name']}」匹配到多个档案章节，跳过")
                    continue
                if hits:
                    continue
                if any(_chapter_norm(x) in cn or cn in _chapter_norm(x)
                       for x in unmatched):
                    targets.append({"name": card["name"], "ch": None, "card": card})
                    covered.add(cn)
        if not targets:
            die("答案档案和课堂里都找不到指定章节。")
    else:
        classroom = classroom_page(browser, cfg, old=classroom, url=course.classroom)
        targets = []
        for c in list_classroom_cards(classroom, all_pages=True):
            hits = _book_matches(chapters, c["name"])
            if len(hits) > 1:
                log(f"  ! 卡片「{c['name']}」匹配到 {len(hits)} 个档案章节，"
                    "无法确定对应关系，跳过（请把档案章节名区分清楚）")
                continue
            targets.append({"name": c["name"], "ch": hits[0] if hits else None, "card": c})

    all_changes: dict = {}
    for t in targets:
        name, ch, card = t["name"], t["ch"], t["card"]
        key = ch.name if ch is not None else name
        # 进章节用课堂卡片上的标题（档案名可能比卡片标题长，点不到「开始学习」）；
        # 写回档案仍用 key（档案章节名）。
        entry_name = (card or {}).get("name") or name
        log(f"\n→ 章节：{name}")
        if card and card.get("closed"):
            log("  ! 已截止（只能查看作品）——跳过，不建骨架、不采集")
            continue

        # 新章节：先进入拿 homework_id
        target = None
        page = None
        if ch is None or not ch.homework_id:
            classroom = classroom_page(browser, cfg, old=classroom, url=course.classroom)
            try:
                target, ws = enter_chapter(browser, classroom, entry_name, on_fail="raise")
            except ChapterEnterError as e:
                log(f"  ! 无法进入本章（{e}）——已截止/不可进，跳过（不建骨架）")
                continue
            page = Page(ws, target)
            m = re.search(r"/tasks/[^/]+/(\d+)/", target["url"] or "") or re.search(r"/shixun_homework/(\d+)/detail", target["url"] or "")
            if not m:
                browser.close_target(target["id"])
                log("  ! 无法从任务页解析 homework_id，跳过")
                continue
            hid = m.group(1)
        else:
            hid = ch.homework_id

        # 详情表格：这章有哪些关、哪些已满分
        classroom = classroom_page(browser, cfg, old=classroom, url=course.classroom)
        if card is None:
            # 显式指定档案章节时，先等卡片渲染出来并唯一匹配，避免课堂进度读成 0
            card = _match_card(list_classroom_cards(classroom, all_pages=True), name)
            if card and card.get("closed"):
                log("  ! 已截止（只能查看作品）——跳过，不建骨架、不采集")
                continue
        if ch is not None and card is not None:
            card_name = str(card.get("name") or "")
            if sync_chapter_name(answers_path, ch.name, card_name):
                log(f"  · 档案章节名已同步为平台完整名「{card_name}」")
                ch.name = card_name
                name = card_name
                key = card_name
        if card is not None:
            prog = {"done": card.get("done", 0), "total": card.get("total", 0),
                    "name": card.get("name", "")}
        else:
            prog = classroom.ws.eval_json(card_progress_js(name)) or {}
        if prog.get("reason"):
            log(f"  ! 未能唯一定位课堂卡片（{prog['reason']}），课堂进度读数不可靠，"
                "以下以详情页实读为准")
        expect = prog.get("total") or (card or {}).get("total")
        rows = scrape_status(browser, classroom,
                             course.classroom + f"/{hid}/detail?tabs=1",
                             expect=expect)
        if not rows:
            if target:
                browser.close_target(target["id"])
            log("  ! 详情页没有读到关卡列表，跳过")
            continue
        if ch is not None and not _rows_match_levels(rows, ch):
            if target:
                browser.close_target(target["id"])
            log("  ! 详情表关卡名与档案不一致（可能读到了上一章的旧表），跳过本章")
            continue
        if expect and len(rows) < expect:
            # 表格截断（加载慢/分页没拉全）：按残表建骨架/采集会静默丢关卡
            if target:
                browser.close_target(target["id"])
            log(f"  ! 详情页只读到 {len(rows)} 行（课堂卡片显示共 {expect} 关），"
                "表格可能没加载完，跳过本章（不建骨架、不采集），稍后重试")
            continue
        passed = {i for i, r in enumerate(rows, 1) if is_passed_row(r)}

        # 骨架先行：新章节先落盘（采集中途失败也不会丢关卡结构）
        if ch is None:
            if _write_skeleton(answers_path, key, hid, rows):
                log("  ✓ 已补骨架")
            else:
                log("  · 档案里已有本章骨架，未重复写入")
        elif len(ch.levels) != len(rows):
            if _write_skeleton(answers_path, key, hid, rows):
                log("  · 档案关卡数与平台不一致，已补骨架")
                ch = _reload_chapter(answers_path, key) or ch
            else:
                log("  · 档案关卡数与平台不一致，未能自动改动，请手动核对")
        if ch is not None and not ch.homework_id:
            if _write_skeleton(answers_path, key, hid, rows):
                log("  · 已补写 homework_id")
                ch = _reload_chapter(answers_path, key) or ch

        if not passed:
            log("  → 没有已满分的关卡，跳过")
            if target:
                browser.close_target(target["id"])
            continue

        if ch is not None and not args.force:
            complete = all(
                (lv := find_level(ch, i, "")) is not None and not lv.answer_empty()
                for i in passed
            )
            if complete:
                log("  → 已满分关卡的答案都已齐，整章跳过（-f 可强制重采）")
                if target:
                    browser.close_target(target["id"])
                continue

        log(f"  已满分关卡：{sorted(passed)}")

        # 进入章节（新章节已在里面了）
        if target is None:
            classroom = classroom_page(browser, cfg, old=classroom, url=course.classroom)
            try:
                target, ws = enter_chapter(browser, classroom, entry_name, on_fail="raise")
            except ChapterEnterError as e:
                log(f"  ! 无法进入本章（{e}）——已截止的章节只有「查看作品」，跳过")
                continue
            page = Page(ws, target)

        target, page, entered = _open_levels_from_detail(browser, target, page)
        if not entered:
            browser.close_target(target["id"])
            log("  ! 详情页上没找到进入关卡的按钮，跳过本章")
            continue

        collected: dict = {}
        aborted: "SystemExit | None" = None
        try:
            harvest_levels(page, passed, ch, args.force, collected)
        except SystemExit as e:
            aborted = e            # 中止也要保留已采的回答案，先写回再 re-raise
        except (RuntimeError, cdp.CDPError) as e:
            aborted = SystemExit(2)
            log(f"  ! 采集中止：{e}")
        except KeyboardInterrupt:
            aborted = SystemExit(2)
            log("  ! 用户中断（Ctrl+C），先写回已采答案…")
        finally:
            try:
                browser.close_target(target["id"])
            except Exception:
                pass

        if collected:
            written = write_back_answers(answers_path, {key: collected}, force=args.force)
            if written:
                log(f"  ✓ 已写回答案档案：{key} {written} 关")
                all_changes[key] = collected
            else:
                log("  ! 采到答案但档案没有可写回的关卡，请检查章节/关卡是否对齐")
        if aborted is not None:
            if collected:
                log(f"  ! 采集中止：已把中止前采到的 {len(collected)} 关答案写回档案，"
                    "没有丢；继续跑到这里为止")
            raise aborted

    total = {n: len(v) for n, v in all_changes.items() if v}
    if total:
        log("\n✓ 采集完成：" + "、".join(f"{n} {c} 关" for n, c in total.items()) + "（已按章即时写回）")
    else:
        log("\n本轮没有采集到可写回的答案。")


def _fill_preloaded_level(page: Page, st: dict, lv) -> bool:
    """只给预加载标签页写第一关答案，不点评测。

    多文件关卡需要真实点击「代码文件」下拉；预加载页在后台时点击不可靠，
    统一交给主流程在前台处理。
    """
    if lv.files or lv.multi is True:
        return False
    if st.get("hasEditor"):
        code = str(lv.answer or "")
        if lv.multi is False and not lv.files:
            if not code.strip():
                return False
            set_code(page, code)
            return True
        paths, _ = list_code_files(page)
        if len(paths) > 1:
            if not lv.files:
                close_file_menu(page)
                return False
            missing = [f.get("path") for f in lv.files
                       if not str(f.get("answer") or "").strip()]
            if missing:
                close_file_menu(page)
                return False
            write_files(page, paths, lv.files)
            return True
        close_file_menu(page)
        if not code.strip() and len(lv.files) == 1:
            code = str(lv.files[0].get("answer") or "")
        if not code.strip():
            return False
        set_code(page, code)
        return True
    if st.get("choiceCount", 0) > 0:
        if lv.answer_empty():
            return False
        answer_choice(page, choice_letters(lv.answer))
        return True
    return False


def prepare_chapter(browser: cdp.Browser, cfg: dict, course, ch: Chapter):
    """预加载一章：开标签、进入章节、回到第一关并写好第一关，不评测。

    返回 (name, target, Page, state)；失败返回 None。主线程会在当前章结束后
    接管这个标签页，避免下一章再从头加载。
    """
    classroom = None
    target = None
    try:
        classroom = classroom_page(browser, cfg, url=course.classroom)
        ensure_login(browser, classroom.ws,
                     timeout=float(cfg.get("run", {}).get("login_timeout", 90) or 90))
        target, ws = enter_chapter(browser, classroom, ch.name, on_fail="raise")
        page = Page(ws, target)
        target, page, entered = _open_levels_from_detail(browser, target, page)
        if not entered:
            raise RuntimeError("详情页上没有进入关卡的按钮")
        st, reached_first = rewind_to_first(page)
        if not st.get("index") or not reached_first:
            raise RuntimeError("无法回到第 1 关")
        # 选择题/编辑器 DOM 可能还没渲染完；wait_level 会等 ready + 题目控件。
        st = page.wait_level(want_index=st.get("index"), timeout=15)
        if (st.get("ready") != "complete"
                or not (st.get("hasEditor") or st.get("choiceCount", 0) > 0)):
            log(f"  · 预加载未就绪：{ch.name}，交给主流程")
            if target.get("id"):
                browser.close_target(target["id"])
            return None
        lv = find_level(ch, st.get("index") or 1, st.get("name") or "")
        if lv is not None and (lv.files or lv.multi is True):
            log(f"  · 多文件关卡不预加载：{ch.name}，交给主流程")
            if target.get("id"):
                browser.close_target(target["id"])
            return None
        if lv is None or not _fill_preloaded_level(page, st, lv):
            raise RuntimeError("第一关没有可写入的答案")
        log(f"  · 预加载完成：{ch.name}（第{st.get('index')}关）")
        return ch.name, target, page, st
    except BaseException as e:
        if target and target.get("id"):
            browser.close_target(target["id"])
        log(f"  ! 预加载失败：{ch.name}（{e}）")
        return None
    finally:
        classroom_id = classroom.target.get("id") if classroom is not None else None
        target_id = target.get("id") if target else None
        # SPA 可能把课堂页导航成任务页；同一个 id 只关一次。绝不关主线程页面。
        if classroom_id and classroom_id != target_id:
            browser.close_target(classroom_id)


def _ai_fill_answer(page: Page, st: dict, lv, ch: Chapter, idx: int, cfg: dict) -> bool:
    """空答案时让 AI 读当前题面并写入档案；只支持单文件代码/选择题。"""
    if lv is None or not lv.answer_empty():
        return True
    kind = "choice" if st.get("choiceCount", 0) > 0 else "code"
    try:
        body = str(page.ws.eval("(document.body&&document.body.innerText)||''") or "")
    except cdp.CDPError:
        body = ""
    if not body.strip():
        record_operation("fail", f"{ch.name} 第{idx}关：页面题面为空", "error")
        return False
    # 代码题必须把当前编辑器模板一起发给模型；否则模型只给函数，丢失
    # include/main，平台编译会因 cin/cout 未声明而失败。
    editor = ""
    if kind == "code":
        try:
            editor = str(read_editor_code(page, timeout=5) or "")
        except (RuntimeError, cdp.CDPError):
            editor = ""
    prompt = body[:12000]
    if editor.strip():
        prompt += (
            "\n\n当前编辑器里的原始模板。请以模板为骨架补齐实现，保留 "
            "include、using 和函数签名；如果模板/平台已经提供 main，不要再定义 "
            "main（不要造成 main 重定义）；不要输出 Markdown：\n"
            + editor
        )
    answers_path = Path(str(cfg["run"]["answers"]))

    # 多文件关卡：逐文件问 AI，写回 files 子块；不自动提交。
    if lv.files or lv.multi is True:
        paths = [str(x.get("path") or "") for x in lv.files
                 if str(x.get("path") or "").strip()]
        if not paths:
            try:
                paths = list_code_files(page)[0]
            except (RuntimeError, cdp.CDPError) as e:
                record_operation("fail", f"{ch.name} 第{idx}关：读取代码文件失败：{e}", "error")
                return False
        if not paths:
            record_operation("skip", f"{ch.name} 第{idx}关：没有代码文件", "skip")
            return False
        last = ""
        for attempt in (1, 2):
            try:
                files = []
                for path in paths:
                    code = draft_answer(
                        prompt, cfg, kind="code",
                        context=f"{ch.name} 第{idx}关 {st.get('name','')} 文件 {path}",
                    )
                    files.append((path, code))
                lv.files = [{"path": p, "answer": c} for p, c in files]
                payload = answer_to_toml("files", files)
                changed = write_back_answers(answers_path, {ch.name: {idx: payload}}, force=True)
                record_operation("answer", f"{ch.name} 第{idx}关 files 尝试{attempt}",
                                 "ok" if changed else "warn")
                if changed:
                    log(f"  · AI 已写入第{idx}关多文件答案（{len(files)} 个文件）")
                    return True
                last = "档案写入返回 0"
            except (AIError, RuntimeError, OSError) as e:
                last = str(e)
                record_operation("answer", f"{ch.name} 第{idx}关 files 尝试{attempt}：{last}", "error")
                log(f"  ! AI 第{idx}关多文件尝试{attempt}失败：{e}")
        log(f"  ! AI 无法生成第{idx}关多文件答案：{last}")
        return False

    last = ""
    for attempt in (1, 2):
        try:
            answer = draft_answer(prompt, cfg, kind=kind,
                                  context=f"{ch.name} 第{idx}关 {st.get('name','')}，共 {st.get('choiceCount', 0)} 题",
                                  choice_count=int(st.get('choiceCount', 0) or 0) if kind == "choice" else 0)
            lv.answer = answer
            payload = answer_to_toml(kind, answer)
            changed = write_back_answers(answers_path, {ch.name: {idx: payload}}, force=True)
            record_operation("answer", f"{ch.name} 第{idx}关 {kind} 尝试{attempt}",
                             "ok" if changed else "warn")
            if changed:
                log(f"  · AI 已写入第{idx}关答案（{kind}，{len(str(answer))} 字符）")
                return True
            last = "档案写入返回 0"
        except (AIError, RuntimeError, OSError) as e:
            last = str(e)
            record_operation("answer", f"{ch.name} 第{idx}关 {kind} 尝试{attempt}：{last}", "error")
            log(f"  ! AI 第{idx}关尝试{attempt}失败：{e}")
    log(f"  ! AI 无法生成第{idx}关答案：{last}")
    return False


def _ai_retry_after_failure(page: Page, st: dict, lv, ch: Chapter, idx: int,
                            cfg: dict, previous: str, error: str) -> bool:
    """把评测错误反馈给 AI 再试一次；只支持单文件代码/选择题。"""
    if lv is None or lv.files or lv.multi is True:
        return False
    kind = "choice" if st.get("choiceCount", 0) > 0 else "code"
    try:
        body = str(page.ws.eval("(document.body&&document.body.innerText)||''") or "")
    except cdp.CDPError:
        body = ""
    editor = ""
    if kind == "code":
        try:
            editor = str(read_editor_code(page, timeout=5) or "")
        except (RuntimeError, cdp.CDPError):
            editor = ""
    prompt = body[:10000]
    if editor.strip():
        prompt += ("\n\n当前编辑器模板（保留 include/using/函数签名；"
                   "平台已有 main 时不要再定义 main）：\n" + editor)
    if previous.strip():
        prompt += "\n\n上一次 AI 提交的答案：\n" + previous[:8000]
    if error.strip():
        prompt += "\n\n上一次评测失败信息（请修正）：\n" + error[-4000:]
    try:
        answer = draft_answer(
            prompt, cfg, kind=kind,
            context=f"{ch.name} 第{idx}关 {st.get('name','')} AI 二次修正",
            choice_count=int(st.get("choiceCount", 0) or 0) if kind == "choice" else 0,
        )
        lv.answer = answer
        changed = write_back_answers(
            Path(str(cfg["run"]["answers"])), {ch.name: {idx: answer_to_toml(kind, answer)}},
            force=True,
        )
        record_operation("retry", f"{ch.name} 第{idx}关 {kind}", "ok" if changed else "warn")
        return bool(changed)
    except (AIError, RuntimeError, OSError) as e:
        record_operation("retry", f"{ch.name} 第{idx}关：{e}", "error")
        log(f"  ! AI 二次修正失败：{e}")
        return False


def process_chapter(browser: cdp.Browser, classroom: Page, cfg: dict,
                    ch: Chapter, status: list[dict],
                    stats: "dict | None" = None,
                    preopened: "tuple[dict, Page, dict] | None" = None,
                    course=None) -> dict:
    """跑完一章。返回统计 {done, skipped, failed}。

    stats 可传外部汇总里已就位的 dict（cmd_run 这样用）：本章中途 die 退出时，
    已累计的作答/跳过数会留在那个 dict 里随之带回，不再丢失。

    preopened 为预加载线程已经进入并填好第一关的 (target, page, state)；
    传入时不再重新打开/回退本章，直接从该关卡继续。

    注意：正常结束才关掉本章标签页；中途失败（die）保留页面给用户排查。
    """
    if stats is None:
        stats = {"done": 0, "skipped": 0, "failed": 0}
    script_status.set_context(chapter=ch.name, level="")
    if preopened is None:
        try:
            target, ws = enter_chapter(browser, classroom, ch.name, on_fail="raise")
        except ChapterEnterError as e:
            # 整章没跑起来：按失败 1 关计（记成 skipped 会把「关数」单位用错）
            log(f"  ! 无法进入本章（{e}），跳过")
            stats["failed"] += 1
            return stats
        page = Page(ws)
        st = {}
    else:
        target, page, st = preopened
    ok = False
    try:
        if preopened is None:
            target, page, entered = _open_levels_from_detail(browser, target, page)
            if not entered:
                stats["failed"] += 1
                log("  ! 详情页上没找到进入关卡的按钮，跳过本章")
                browser.close_target(target["id"])
                return stats
            st, reached_first = rewind_to_first(page)
            if not st.get("index"):
                die(f"章节「{ch.name}」进入后未能读到关卡信息。")
            if not reached_first:
                die(f"章节「{ch.name}」无法回到第 1 关（当前停在第{st.get('index')}关），"
                    "前面关卡会被跳过，已暂停。\n"
                    "  请手动点「上一关」回到第 1 关，或先 harvest 后再运行。")
        elif preopened is not None:
            # 预加载标签页在后台时，真实鼠标点「下一关」会点空，先切到前台。
            browser.activate(target["id"])
            if not st.get("index"):
                st = page.wait_level(timeout=30)
        if not st.get("index"):
            die(f"章节「{ch.name}」预加载页未能读到关卡信息。")
        log(f"  从第{st.get('index')}关开始：{st.get('name')}")
        guard = 0
        ai_retries: set[int] = set()
        while guard < 50:
            guard += 1
            t_level = time.time()
            cur = st.get("index") or None
            st = page.wait_level(want_index=cur, timeout=30)
            idx, lname = st.get("index"), st.get("name")
            if not idx:
                die(f"章节「{ch.name}」页面状态读取失败。")
            script_status.set_context(level=f"第{idx}关 {lname}")
            lv = find_level(ch, idx, lname)
            row = row_at(status, idx, lname)
            row_status = (row or {}).get("status", "")
            if lv is None:
                stats["failed"] += 1
                die(f"第{idx}关「{lname}」不在答案档案里。请先 harvest 补全档案。")
            need_skip = lv.skip or is_passed_row(row)
            log(f"  第{idx}关 {lname}："
                f"{'跳过（' + (row_status or '档案标记') + '）' if need_skip else '作答'}")
            if need_skip:
                stats["skipped"] += 1
                if not st.get("hasNext"):
                    log("  → 已是最后一关，本章结束")
                    break
                st = advance_level(page, idx)
                if st.get("index") == idx:
                    die(f"第{idx}关跳过时无法跳到下一关，已暂停。")
                continue

            is_fill_page = st.get("fillCount", 0) > 0 and st.get("choiceInputs", 0) == 0
            # AI 自动补空答案（只处理单文件代码/选择题；填空题不支持 AI）
            if cfg.get("run", {}).get("ai") and not is_fill_page:
                _ai_fill_answer(page, st, lv, ch, idx, cfg)

            # 作答
            if st.get("hasEditor") and lv.multi is False and not lv.files:
                # 档案已标明单文件：不碰「代码文件」下拉，直接整文件覆盖（快）
                code = str(lv.answer or "")
                if not code.strip():
                    stats["failed"] += 1
                    raise ChapterIncomplete(f"第{idx}关「{lname}」的 answer 是空的")
                try:
                    set_code(page, code)
                except RuntimeError as e:
                    stats["failed"] += 1
                    die(f"第{idx}关「{lname}」写入代码失败，已暂停：{e}")
            elif st.get("hasEditor"):
                paths, _ = list_code_files(page)
                if len(paths) > 1:
                    log(f"    检测到 {len(paths)} 个代码文件：" + "、".join(paths))
                    if not lv.files:
                        close_file_menu(page)
                        snippet = "\n".join(
                            "    [[chapters.levels.files]]\n"
                            f"    path = {json.dumps(p, ensure_ascii=False)}\n"
                            "    answer = '''…'''"
                            for p in paths)
                        stats["failed"] += 1
                        die(f"第{idx}关「{lname}」有多个代码文件，档案里还没有对应的 files 条目。\n"
                            f"  可运行 harvest 采集（已满分时），或参照下面的格式补全：\n{snippet}\n"
                            f"  档案：{cfg['run']['answers']}")
                    missing = [f.get("path") for f in lv.files
                               if not str(f.get("answer") or "").strip()]
                    if missing:
                        close_file_menu(page)
                        stats["failed"] += 1
                        raise ChapterIncomplete(
                            f"第{idx}关「{lname}」还有代码文件没填答案：" + "、".join(missing))
                    try:
                        write_files(page, paths, lv.files)
                    except RuntimeError as e:
                        stats["failed"] += 1
                        die(f"第{idx}关「{lname}」写入代码失败，已暂停：{e}")
                else:
                    close_file_menu(page)
                    code = str(lv.answer or "")
                    if not code.strip() and len(lv.files) == 1:
                        code = str(lv.files[0].get("answer") or "")
                    if not code.strip():
                        stats["failed"] += 1
                        raise ChapterIncomplete(f"第{idx}关「{lname}」的 answer 是空的")
                    try:
                        set_code(page, code)
                    except RuntimeError as e:
                        stats["failed"] += 1
                        die(f"第{idx}关「{lname}」写入代码失败，已暂停：{e}")
            elif is_fill_page:
                if lv.answer_empty():
                    stats["failed"] += 1
                    raise ChapterIncomplete(f"第{idx}关「{lname}」的 answer 是空的")
                try:
                    answer_fill(page, lv.answer)
                except (ValueError, RuntimeError) as e:
                    stats["failed"] += 1
                    die(f"第{idx}关「{lname}」填空写入失败，已暂停：{e}")
            elif st.get("choiceCount", 0) > 0:
                if lv.answer_empty():
                    stats["failed"] += 1
                    raise ChapterIncomplete(f"第{idx}关「{lname}」的 answer 是空的")
                try:
                    answer_choice(page, choice_letters(lv.answer))
                except (ValueError, RuntimeError) as e:
                    stats["failed"] += 1
                    die(f"第{idx}关「{lname}」选项勾选失败，已暂停：{e}")
            else:
                stats["failed"] += 1
                die(f"第{idx}关「{lname}」既没有编辑器也没有选择题/填空题，无法作答，已暂停。")

            fail0 = st.get("failMsgs", 0)
            ctx = {"index0": idx, "url0": st.get("url"), "fail0": fail0,
                   "is_last": not st.get("hasNext"),
                   "test_result0": (read_test_result(page) or {}).get("text")}
            # 下拉/遮罩没关时，wait_eval_ready 可能一直等到超时；先确认能关。
            if getattr(page, "ws", None) is not None and not close_file_menu(page):
                stats["failed"] += 1
                die(f"第{idx}关「{lname}」代码文件下拉无法收起，"
                    "评测按钮会被遮罩挡住，已暂停；请手动关闭下拉后重试。")
            mark_test_result(page)
            log("    点「评测」…")
            if not page.click_eval():
                stats["failed"] += 1
                die(f"第{idx}关「{lname}」点评测后未检测到响应（可能仍在冷却或被遮挡），已暂停。")
            outcome = wait_outcome(page, ctx, float(cfg["run"]["eval_timeout"]))
            log(f"    结果：{outcome['kind']}（{outcome['detail']}）")
            if outcome["kind"] in ("fail", "timeout") and cfg.get("run", {}).get("ai") \
                    and idx not in ai_retries:
                ai_retries.add(idx)
                try:
                    err = str(page.ws.eval("(document.body&&document.body.innerText)||''") or "")[-5000:]
                except cdp.CDPError:
                    err = str(outcome.get("detail") or "")
                log(f"  · AI 首次答案失败，带着错误信息重试第{idx}关…")
                if _ai_retry_after_failure(page, st, lv, ch, idx, cfg,
                                           str(lv.answer or ""), err):
                    log("  · AI 已写入二次答案，重新评测")
                    continue
            if outcome["kind"] == "fail":
                stats["failed"] += 1
                die(f"第{idx}关「{lname}」评测未通过，已暂停。\n"
                    f"  请查看浏览器里的错误详情，或修改答案档案后重新运行。")
            if outcome["kind"] == "timeout":
                stats["failed"] += 1
                die(f"第{idx}关「{lname}」等待评测结果超时，已暂停。")
            if outcome["kind"] == "submitted":
                # 选择题答案由用户确认正确；平台只显示「提交成功」面板，
                # 不查详情页分数，直接进入下一关（避免白等详情表/60 秒跳转轮询）。
                log("    ✓ 提交成功（选择题答案已确认，直接继续）")
                outcome["kind"] = "last" if outcome.get("last") else "next"
                outcome["submitted_panel"] = True
            stats["done"] += 1
            if outcome["kind"] == "last":
                log("  → 本章最后一关已通过，本章结束"
                    f"（本关用时 {time.time() - t_level:.1f} 秒）")
                break
            # next：先给插件/平台一点时间（插件只在庆祝弹层出现时跳，
            # 选择题的新 UI 通常只给提交面板），没动再走脚本兜底。
            if outcome.get("submitted_panel"):
                nxt = wait_index_change(page, idx, timeout=6.0)
                if nxt.get("index") in (0, idx):
                    nxt = advance_level(page, idx)
            else:
                nxt = wait_index_change(page, idx, timeout=float(cfg["run"]["level_timeout"]))
                if nxt.get("index") == idx:
                    log("  ! 评测通过但页面没有跳到下一关，尝试点工具栏「下一关」…")
                    nxt = advance_level(page, idx)
            if nxt.get("index") == idx:
                die(f"第{idx}关评测已通过，但页面无法进入下一关，已暂停。")
            if (nxt.get("index") or 0) > idx + 1:
                log(f"  ! 页面跳过了第{idx + 1}关（当前第{nxt['index']}关），退回处理…")
                nxt = rewind_to_index(page, idx + 1, timeout=30)
            st = nxt
            log(f"    （本关用时 {time.time() - t_level:.1f} 秒）")
        # 「提交成功」不等于满分：选择题可能是部分分。章末回详情页复核一次，
        # 避免把 3/4 误报成 4/4；分数更新有延迟时再等 2 秒复查。
        time.sleep(1.0)
        if course is None:
            log("  ! 缺少 course 上下文，跳过章末详情复核")
            ok = True
            return stats
        verified = scrape_status(
            browser, classroom,
            course.classroom + f"/{ch.homework_id}/detail?tabs=1",
            expect=len(ch.levels),
        )
        def _unpassed(rows_: list[dict]) -> list:
            return [lv.name for i, lv in enumerate(ch.levels, 1)
                    if not lv.skip and not is_passed_row(row_at(rows_, i, lv.name))]
        bad = _unpassed(verified) if verified else []
        if bad or not verified:
            time.sleep(2.0)
            again = scrape_status(
                browser, classroom,
                course.classroom + f"/{ch.homework_id}/detail?tabs=1",
                expect=len(ch.levels),
            )
            if again:
                verified = again
                bad = _unpassed(verified)
        if not verified:
            stats["failed"] += 1
            log("  ! 章末复核没能读到详情页，无法确认是否满分")
        elif bad:
            stats["failed"] += len(bad)
            stats["done"] = max(0, stats["done"] - len(bad))
            log("  ! 平台复核仍未满分：" + "、".join(bad))
        else:
            log("  ✓ 平台复核：本章关卡均已满分")
        ok = True
        return stats
    except ChapterIncomplete:
        # 缺答案属于“跳过本章”，不保留现场；外层会继续下一章。
        try:
            browser.close_target(target["id"])
        except Exception:
            pass
        raise
    finally:
        if ok:
            browser.close_target(target["id"])


def resolve_chapter_args(chapters: list[Chapter], patterns: list[str],
                         *, strict: bool = True) -> list[Chapter]:
    """把命令行里的章节名/片段解析成章节列表（方案 B）。

    匹配忽略空白；短名命中多个章节时列出候选询问（回车=全部命中）。
    strict=True 时，档案里找不到的片段直接报错退出；harvest 传 False（可能来自课堂新章节）。
    """
    if not patterns:
        return list(chapters)
    order = {c.name: i for i, c in enumerate(chapters)}
    picked: dict[str, Chapter] = {}
    missing: list[str] = []
    for pat in patterns:
        pn = _chapter_norm(pat)
        hits = [c for c in chapters if pn and pn in _chapter_norm(c.name)]
        if not hits:
            missing.append(pat)
            continue
        if len(hits) > 1:
            log(f"\n！短名「{pat}」一次命中 {len(hits)} 个章节：")
            for i, h in enumerate(hits, 1):
                log(f"  {i}. {h.name}")
            try:
                ans = input("  选择要跑的编号（逗号分隔；回车=全部命中）：").strip()
            except EOFError:
                die("短名命中多个章节且无法询问，请把章节名写得更具体一些。")
            keep = hits
            if ans:
                sel = []
                for part in ans.replace("，", ",").split(","):
                    part = part.strip()
                    if part.isdigit() and 1 <= int(part) <= len(hits):
                        sel.append(hits[int(part) - 1])
                if not sel:
                    die(f"编号无效：{ans}（可选 1-{len(hits)}，逗号分隔）")
                keep = sel
            for h in keep:
                picked[h.name] = h
        else:
            picked[hits[0].name] = hits[0]
    if missing:
        if strict:
            die("答案档案里找不到这些章节：" + "、".join(missing))
        log("  ! 答案档案里没有：" + "、".join(missing) + "（将尝试从课堂里发现）")
    result = list(picked.values())
    result.sort(key=lambda c: order[c.name])
    return result


def cmd_cd(args, cfg: dict) -> None:
    """选择课程：cd 列课程，cd 序号/名称 进入课程起始页。"""
    browser = ensure_browser(cfg)
    page = open_course_list(browser, cfg)
    ensure_login(browser, page.ws)
    courses = list_courses(page)
    current = load_state().get("current")
    if args.target is None:
        if not courses:
            log("没有发现课程")
        else:
            log("课程列表：")
            for i, name in enumerate(courses, 1):
                log(f"  {i}. {name}")
            # 个人课堂按“最新动态”排序，两次打开顺序可能变。把这次展示的
            # 顺序留住，紧接着的 cd 序号就按用户看到的编号选。
            remember_course_order(current, courses)
        return
    if not courses:
        die("没有发现课程")
    saved_order = load_course_order(current)
    if saved_order and set(saved_order) == set(courses):
        courses = saved_order
    name = choose_course(courses, args.target)
    target, course = select_course(browser, page, name)
    script_status.set_context(course=course.name, chapter="", level="")
    ensure_answers_file(cfg, course)
    # 保留课程卡片自然打开的页面；不要强制导航到 shixun_homework，
    # 否则容易被平台卡成骨架 loading。run/harvest 会按需另开实训页。
    if page.target.get("id") and page.target["id"] != target.get("id"):
        browser.close_target(page.target["id"])
    log(f"✓ 已进入课程：{course.name}（{course.code}）")
    log(f"  课程页：{target.get('url') or course.classroom}")


def _run_selected_course(args, cfg: dict, browser, course) -> int:
    """在当前已选定的浏览器/课程上跑 run，返回退出码（0=成功，2=有失败）。"""
    login_timeout = float(getattr(args, "login_timeout", 90) or 90)
    if not 0 < login_timeout <= 600:
        die("login_timeout 必须在 (0, 600] 秒")
    cfg.setdefault("run", {})["login_timeout"] = login_timeout
    if hasattr(args, "ai"):
        cfg["run"]["ai"] = bool(getattr(args, "ai"))
    answers_path = course.answers or find_answers_file(cfg, course.code)
    if answers_path is None:
        die(f"课程「{course.name}」还没有答案档案：先 python3 答题.py cd {course.name}")
    cfg["run"]["answers"] = str(answers_path)
    chapters = load_answers(answers_path, missing_ok=True)
    if not chapters:
        die(f"课程「{course.name}」还没有章节骨架：先 python3 答题.py harvest")
    todo = resolve_chapter_args(chapters, args.chapter)
    if not todo:
        die("答案档案里找不到指定章节。")

    classroom = classroom_page(browser, cfg, url=course.classroom)
    ensure_login(browser, classroom.ws, timeout=cfg["run"].get("login_timeout", 90))
    script_status.set_state("running", "准备运行")
    script_status.set_context(course=course.name, chapter="", level="")

    card_done: dict[str, int] = {}
    if not args.chapter:
        cards = (list_classroom_cards(classroom, all_pages=True)
                 if getattr(classroom, "ws", None) is not None else [])
        for c in cards:
            card_done[norm(str(c.get("name") or ""))] = int(c.get("done") or 0)
        todo = _filter_todo_by_cards(todo, cards)
        if not todo:
            log("所有章节都已完成或在档案里标了 skip，没有需要打开的页面。")
            return 0

    t0 = time.time()

    # 计划预览（原 check 命令并入：先看每关答案状态，再决定是否开跑）
    log("\n将按档案顺序处理：")
    print_archive_status(todo)
    if not args.yes:
        try:
            input("\n回车开始（Ctrl+C 取消）…")
        except (EOFError, KeyboardInterrupt):
            die("已取消。")

    results = {}
    status_page = classroom     # 复用登录用的课堂页做状态检查标签，全程不重复开

    def run_one(ch, prepared=None) -> None:
        log(f"\n══ 章节：{ch.name} ══")
        if prepared is not None and prepared[0] != ch.name:
            browser.close_target(prepared[1]["id"])
            prepared = None
        if not ch.homework_id:
            die(f"章节「{ch.name}」缺少 homework_id，请先 harvest。")
        log("  → 检查平台状态…")
        rows = scrape_status(browser, status_page,
                             course.classroom + f"/{ch.homework_id}/detail?tabs=1",
                             expect=len(ch.levels))
        if not rows:
            log("  ! 详情页没有读到关卡列表，跳过本章")
            if prepared is not None:
                browser.close_target(prepared[1]["id"])
            results[ch.name] = {"done": 0, "skipped": 0, "failed": 1,
                                "failure_kind": "status"}
            return
        if len(rows) != len(ch.levels):
            log(f"  ! 平台关卡数（{len(rows)}）与档案（{len(ch.levels)}）不一致，"
                "请先 harvest 补骨架；跳过本章")
            if prepared is not None:
                browser.close_target(prepared[1]["id"])
            results[ch.name] = {"done": 0, "skipped": 0, "failed": 1,
                                "failure_kind": "status"}
            return
        if not _rows_match_levels(rows, ch):
            log("  ! 详情表关卡名与档案不一致（可能读到了上一章的旧表），跳过本章")
            if prepared is not None:
                browser.close_target(prepared[1]["id"])
            results[ch.name] = {"done": 0, "skipped": 0, "failed": 1,
                                "failure_kind": "status"}
            return
        to_run = [lv for i, lv in enumerate(ch.levels, 1)
                  if not lv.skip and not is_passed_row(row_at(rows, i, lv.name))]
        if not to_run:
            log("  → 本章所有关卡都已通过或在档案里标了 skip，跳过")
            if prepared is not None:
                browser.close_target(prepared[1]["id"])
            results[ch.name] = {"done": 0, "skipped": len(ch.levels), "failed": 0}
            return
        missing = [lv.name for lv in to_run if lv.answer_empty()]
        if missing and not cfg.get("run", {}).get("ai"):
            if prepared is not None:
                browser.close_target(prepared[1]["id"])
            log(f"  ! 本章缺答案，跳过整章：{'、'.join(missing)}")
            results[ch.name] = {"done": 0, "skipped": 0, "failed": 1,
                                "missing": len(missing), "failure_kind": "missing"}
            return
        t_ch = time.time()
        stats = {"done": 0, "skipped": 0, "failed": 0, "missing": 0}
        results[ch.name] = stats      # 先就位：本章中途 die 时已作答数不丢
        if prepared is not None:
            _, ptarget, ppage, pstate = prepared
            ret = process_chapter(browser, classroom, cfg, ch, rows,
                                  stats=stats, preopened=(ptarget, ppage, pstate),
                                  course=course)
        else:
            # 只有真的要跑时，才开一个干净的课堂页去点「开始学习」
            entry_classroom = classroom_page(browser, cfg, url=course.classroom)
            try:
                ret = process_chapter(browser, entry_classroom, cfg, ch, rows,
                                      stats=stats, course=course)
            finally:
                if entry_classroom.target.get("id"):
                    browser.close_target(entry_classroom.target["id"])
        if isinstance(ret, dict) and ret is not stats:
            stats.update(ret)          # 替身实现/旧式实现直接返回统计时并入
        stats["secs"] = time.time() - t_ch


    preloads: dict[int, tuple | None] = {}
    preload_threads: dict[int, threading.Thread] = {}
    preload_lock = threading.Lock()

    def start_preload(idx: int) -> None:
        if idx >= len(todo) or idx in preload_threads:
            return
        ch = todo[idx]
        # 部分进度章节的第一关可能已通过；预加载会把已通过关卡重新填一遍，
        # 接管后容易和旧结果面板/旧关卡状态打架。只预加载全新章节。
        if card_done.get(norm(ch.name), 0) > 0:
            log(f"  · {ch.name} 已有进度，跳过预加载")
            return

        def worker():
            p = prepare_chapter(browser, cfg, course, ch)
            with preload_lock:
                preloads[idx] = p

        t = threading.Thread(target=worker, name=f"preload-{ch.name}", daemon=True)
        preload_threads[idx] = t
        t.start()

    if len(todo) > 1:
        start_preload(1)

    abort_code = 0
    for i, ch in enumerate(todo):
        t = preload_threads.pop(i, None)
        if t is not None:
            t.join()
        with preload_lock:
            p = preloads.pop(i, None)
        prepared = p if p is not None and p[0] == ch.name else None
        if p is not None and prepared is None:
            browser.close_target(p[1]["id"])
        try:
            run_one(ch, prepared)
        except ChapterIncomplete as e:
            log(f"  ! 本章缺答案，跳过整章：{e}")
            s = results.get(ch.name) or {"done": 0, "skipped": 0, "failed": 0, "missing": 0}
            s["failed"] = 1
            s["missing"] = max(1, int(s.get("missing", 0)))
            s["failure_kind"] = "missing"
            results[ch.name] = s
            if i + 2 < len(todo):
                start_preload(i + 2)
            continue
        except (SystemExit, RuntimeError, KeyboardInterrupt) as e:
            if isinstance(e, RuntimeError):
                log(f"  ! 章节中止：{e}")
            elif isinstance(e, KeyboardInterrupt):
                log("  ! 用户中断（Ctrl+C），先汇总已跑章节…")
            # die 的章节按失败 1 关+中止计入汇总；已就位的 stats 保留部分进度
            s = results.get(ch.name) or {"done": 0, "skipped": 0, "failed": 0}
            if not s.get("failed"):
                s["failed"] = 1
            s.setdefault("failure_kind", "exception")
            s["aborted"] = True
            results[ch.name] = s
            if not isinstance(e, KeyboardInterrupt):
                log("  → 继续后续章节")
                if i + 2 < len(todo):
                    start_preload(i + 2)
                continue
            abort_code = 2
            break
        if i + 2 < len(todo):
            start_preload(i + 2)

    for t in preload_threads.values():
        t.join()
    with preload_lock:
        pending = list(preloads.values())
    for p in pending:
        if p is not None:
            browser.close_target(p[1]["id"])

    log("\n══════ 汇总 ══════")
    for name, s in results.items():
        extra = f"（用时 {fmt_secs(s['secs'])}）" if s.get("secs") else ""
        miss = s.get("missing", 0)
        miss_txt = f"，缺答案 {miss} 关" if miss else ""
        kind = s.get("failure_kind")
        kind_txt = f"（{FAIL_LABELS.get(kind, kind)}）" if kind else ""
        log(f"  {name}：作答 {s['done']} 关，跳过 {s['skipped']} 关，"
            f"失败 {s['failed']} 关{kind_txt}{miss_txt}{extra}")
    if abort_code:
        log(f"\n已中止（总用时 {fmt_secs(time.time() - t0)}）。浏览器保持打开，可自行检查。")
        return abort_code
    failed_chs = [n for n, s in results.items() if s.get("failed", 0) > 0]
    if failed_chs:
        # 软失败：整轮跑完但有章节没跑成，不能谎报完美收官
        log(f"\n完成（有 {len(failed_chs)} 章失败，总用时 {fmt_secs(time.time() - t0)}）。"
            "浏览器保持打开，可自行检查。")
        return 2
    log(f"\n完成（总用时 {fmt_secs(time.time() - t0)}）。浏览器保持打开，可自行检查。")
    return 0


def cmd_worker(args, cfg: dict) -> None:
    """单槽 worker：设置槽位 + 进入指定课程 + run，供 parallel.py 子进程调用。"""
    slot, profile, note = setup_slot(cfg, str(args.slot))
    if note:
        log(f"→ 档案槽『{slot}』：{note}")
    cfg["edge"]["profile"] = profile
    login_timeout = float(getattr(args, "login_timeout", 90) or 90)
    if not 0 < login_timeout <= 600:
        die("login_timeout 必须在 (0, 600] 秒")
    browser = None
    try:
        browser = ensure_browser(cfg)
        page = open_course_list(browser, cfg)
        ensure_login(browser, page.ws, timeout=login_timeout)
        names = list_courses(page)
        wanted = choose_course(names, args.course)
        target, course = select_course(browser, page, wanted)
        if page.target.get("id") and page.target["id"] != target.get("id"):
            browser.close_target(page.target["id"])
        ensure_answers_file(cfg, course)
        code = _run_selected_course(args, cfg, browser, course)
        if code:
            sys.exit(code)
    finally:
        if browser is not None:
            stop_browser(int(cfg["edge"]["port"]))


def cmd_run(args, cfg: dict) -> None:
    """单槽 run；带 -b/--batch 时先锁定当前课程，再逐槽执行同一门课。"""
    batch = getattr(args, "batch", None)
    if batch:
        cmd_run_batch(args, cfg)
        return
    browser = ensure_browser(cfg)
    course = current_course(browser, cfg)
    if course is None:
        die("没有当前课程：先 python3 答题.py cd -ls，再 python3 答题.py cd 序号/课程名")
    code = _run_selected_course(args, cfg, browser, course)
    if code:
        sys.exit(code)


def cmd_run_batch(args, cfg: dict) -> None:
    """在当前课程上执行 `run -b 槽位...`：每槽切档、进入同一课程并跑同一份档案。"""
    slots: list[int] = []
    for raw in args.batch:
        n = int(raw)
        if not (1 <= n <= 99):
            die(f"批量槽位只支持 1-99：{raw}")
        if n not in slots:
            slots.append(n)

    # 先用当前槽位的当前课程锁定目标；之后切换档案不会改变课程名/课程码。
    browser = ensure_browser(cfg)
    course = current_course(browser, cfg)
    if course is None:
        die("没有当前课程：先 python3 答题.py cd -ls，再 python3 答题.py cd 序号/课程名")
    answers_path = course.answers or find_answers_file(cfg, course.code)
    if answers_path is None:
        die(f"课程「{course.name}」还没有答案档案：先 python3 答题.py cd {course.name}")
    course.answers = answers_path

    log(f"\n批量运行课程：{course.name}（{course.code}）")
    log("目标槽位：" + "、".join(str(s) for s in slots))
    if not args.yes:
        try:
            input("\n回车开始批量运行（Ctrl+C 取消）…")
        except (EOFError, KeyboardInterrupt):
            die("已取消。")
        args.yes = True       # 批次只确认一次，后面每个槽不再重复等待

    from eduauto.config import setup_slot

    results: list[tuple[int, int]] = []
    for slot in slots:
        log(f"\n══════ 槽位 {slot} ══════")
        code = 2
        try:
            _, profile, note = setup_slot(cfg, str(slot))
            if note:
                log(f"→ 档案槽『{slot}』：{note}")
            cfg["edge"]["profile"] = profile
            browser = ensure_browser(cfg)       # 会自动关掉旧档案并启动目标档案
            page = open_course_list(browser, cfg)
            # 批量不替某个槽位无限等登录：60 秒还没登录就记为失败，
            # 继续后面的槽位，避免整批卡住。
            ensure_login(browser, page.ws, timeout=60)
            names = list_courses(page)
            wanted = next((n for n in names if norm(n) == norm(course.name)), None)
            if wanted is None:
                log(f"  ! 槽位 {slot} 的「我的」课程里没有：{course.name}")
                if page.target.get("id"):
                    browser.close_target(page.target["id"])
            else:
                target, selected = select_course(browser, page, wanted)
                if page.target.get("id") and page.target["id"] != target.get("id"):
                    browser.close_target(page.target["id"])
                # 选课页本身只用于解析课程码；真正的答题在
                # _run_selected_course 里新开的课堂页完成。关掉它，
                # 避免留下截图里那种一直 loading 的课程标签。
                if target.get("id"):
                    browser.close_target(target["id"])
                if selected.code != course.code:
                    log(f"  ! 槽位 {slot} 的同名课程码不同："
                        f"{selected.code}（期望 {course.code}），跳过以免用错档案")
                else:
                    selected.answers = answers_path
                    code = _run_selected_course(args, cfg, browser, selected)
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) and e.code else 2
        except (RuntimeError, cdp.CDPError, KeyboardInterrupt) as e:
            log(f"  ! 槽位 {slot} 运行失败：{e}")
            code = 2
        results.append((slot, code))

    log("\n══════ 批量汇总 ══════")
    for slot, code in results:
        log(f"  槽位 {slot}：{'成功' if code == 0 else '失败（退出码 %s）' % code}")
    if any(code != 0 for _, code in results):
        log("\n批量运行有槽位失败；浏览器停在最后一个槽位，可自行检查。")
        sys.exit(2)
    log("\n批量运行全部成功；浏览器停在最后一个槽位。")


def print_archive_status(chapters: list) -> None:
    """打印每章的关卡与答案状态（run 开跑前预览用；原 check 命令并入）。"""
    for ch in chapters:
        log(f"\n【{ch.name}】homework_id={ch.homework_id or '(缺)'}")
        for i, lv in enumerate(ch.levels, 1):
            kind = lv.type or "auto"
            if lv.skip:
                desc = "skip"
            elif lv.files:
                parts = [f"{f.get('path', '?').rsplit('/', 1)[-1]}"
                         f"{'✓' if str(f.get('answer') or '').strip() else ' 缺'}"
                         for f in lv.files]
                desc = f"{len(lv.files)} 个文件（{'，'.join(parts)}）"
            elif lv.answer_empty():
                desc = "缺答案"
            elif isinstance(lv.answer, list):
                desc = f"答案已填写（{len(lv.answer)} 题）"
            elif kind == "choice":
                desc = "答案已填写"
            else:
                text = str(lv.answer)
                desc = f"答案 {len(text)} 字符" if "\n" in text else f"答案 {text[:30]}"
            log(f"  {i:>2}. {lv.name:<32} [{kind:<4}] {desc}")
