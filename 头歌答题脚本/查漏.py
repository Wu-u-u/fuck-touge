#!/usr/bin/env python3
"""查漏：扫描指定槽位所有课程的未完成作业，打印到终端。

用法：python3 查漏.py [槽位号，默认 1]
"""
import sys, time, json, re, subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from eduauto.browser import ensure_browser
from eduauto.config import apply_current_profile, load_config, load_state

slot = sys.argv[1] if len(sys.argv) > 1 else '1'
cfg = load_config(HERE / 'config.toml')

# 1) 先切槽位（子进程只改 state.json），再按新槽位刷新 cfg 里的档案路径
try:
    r = subprocess.run([sys.executable, '答题.py', 'browser', slot],
                       cwd=str(HERE), capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        cur = str(load_state().get('current') or '')
        if cur != slot:
            print('! 切换槽位失败：')
            print((r.stdout or '')[-400:])
            print((r.stderr or '')[-400:])
            sys.exit(1)
        print('! 切槽子进程返回非 0，但 state 已是目标槽位，继续')
except subprocess.TimeoutExpired:
    print('! 切换槽位超时（可能需要人工登录），改用当前浏览器')
except Exception as e:
    print(f'! 切换槽位异常：{e}，改用当前浏览器')

cur = apply_current_profile(cfg)
if str(cur) != str(slot):
    print(f'! 当前档案槽为 {cur!r}，与请求的 {slot} 不一致，已停止（防止扫错账号）')
    sys.exit(1)

b = ensure_browser(cfg)
who = (load_state().get('names') or {}).get(slot, '')
print(f'══ 槽位 {slot}{"（" + who + "）" if who else ""} 未完成检查（{time.strftime("%Y-%m-%d %H:%M")}）══', flush=True)

answers_dir = Path(str(cfg["run"].get("answers_dir") or "answers"))
if not answers_dir.is_absolute():
    answers_dir = HERE / answers_dir

courses = []
for f in sorted(answers_dir.glob('*.toml')):
    if f.name.endswith('-subjective.toml'):
        continue
    m = re.match(r'(.+)-([A-Za-z0-9]+)\.toml$', f.name)
    if m:
        courses.append({'name': m.group(1), 'id': m.group(2)})
print(f'课程数：{len(courses)}（按答案档案推导）', flush=True)
if not courses:
    print('! 没找到任何课程档案，检查 answers_dir 配置')
    sys.exit(1)


def open_list(cid, kind):
    """返回 (target, ws, cards, err)。"""
    url = f'https://www.educoder.net/classrooms/{cid}/{kind}'
    t = b.create_target(url)
    ws = b.attach(t)
    body = ''
    n = 0
    for _ in range(40):
        time.sleep(0.5)
        body = ws.eval("document.body.innerText") or ''
        if '登录/注册' in body or '请先登录' in body:
            ws.close()
            b.close_target(t['id'])
            return None, None, [], '未登录'
        n = ws.eval("document.querySelectorAll('[class*=\"listItem\"],[class*=\"listContainer\"]').length")
        if n:
            break
    if not n:
        empty = any(k in body for k in ('暂时还没有', '暂无数据', '没有相关数据', '暂无作业'))
        ws.close()
        b.close_target(t['id'])
        return None, None, [], ('EMPTY' if empty else '列表未加载（无卡片，可能无权限或改版）')
    time.sleep(1.0)
    return t, ws, None, ''


def collect(ws, sel):
    out, seen = [], set()
    last_first = ''
    for _ in range(30):
        cards = ws.eval_json(r"""JSON.stringify([...document.querySelectorAll('[class*="%s"]')].map(e=>{const a=e.querySelector('a[href*="common_homework"]');return (e.innerText||'').replace(/\n/g,' | ')+'\u0001'+((a&&a.getAttribute('href'))||'')}))""" % sel)
        first = cards[0] if cards else ''
        if cards and first == last_first and out:
            time.sleep(1.0)      # 还没换页，再等一次
            cards = ws.eval_json(r"""JSON.stringify([...document.querySelectorAll('[class*="%s"]')].map(e=>(e.innerText||'').replace(/\n/g,' | ')))""" % sel)
        for c in cards:
            if c not in seen:
                seen.add(c); out.append(c)
        last_first = (cards[0] if cards else '')
        nxt = ws.eval("(function(){const e=document.querySelector('.ant-pagination-next');"
                      "if(!e||String(e.className).includes('disabled'))return false;e.click();return true})()")
        if not nxt:
            break
        time.sleep(2.5)
    return out


def pairs(card):
    """卡片里所有 x/y（要求 x<=y，防日期误判）。"""
    out = []
    for a, b2 in re.findall(r'(\d{1,3})\s*/\s*(\d{1,3})', card):
        a, b2 = int(a), int(b2)
        if a <= b2:
            out.append((a, b2))
    return out



def check_subjective(cid):
    """按 <课程>-subjective.toml 逐条打开详情页，读“作品状态”。

    返回 [(状态, 文本)]：只返回未按时提交/已批阅的条目。
    """
    import tomllib
    out = []
    f = None
    for cand in answers_dir.glob('*-subjective.toml'):
        if f'-{cid}-subjective.toml' in cand.name:
            f = cand; break
    if f is None:
        return None
    try:
        data = tomllib.load(open(f, 'rb'))
    except Exception:
        return None
    attempts = (load_state().get('subjective_attempts') or {})
    for e in data.get('subjective', []):
        url = str(e.get('post_url') or '')
        if not url:
            continue
        key = f"{cid}:{e.get('homework_id')}"
        if key in attempts:
            continue          # 脚本提交过，直接算已交
        detail = url.replace('/post', '/detail')
        td = wsd = None
        try:
            td = b.create_target(detail); wsd = b.attach(td)
            body = ''
            for _ in range(10):
                time.sleep(2)
                body = wsd.eval("document.body.innerText") or ''
                if '作品状态' in body:
                    break
            if '按时提交' in body or '已批阅' in body or '已提交' in body:
                continue
            if '作品状态' not in body:
                out.append(('检查失败', f"{e.get('name','')} | 详情页未加载 | {detail}"))
                continue
            state = '未提交' if ('未提交' in body or '提交作品' in body) else '状态未知'
            out.append((state, f"{e.get('name','')} | 截止/状态见详情 | {detail}"))
        except Exception:
            out.append(('检查失败', f"{e.get('name','')} | {detail}"))
        finally:
            if wsd is not None:
                try: wsd.close()
                except Exception: pass
            if td is not None:
                try: b.close_target(td['id'])
                except Exception: pass
    return out

todo = 0
fail = 0
skip = 0
for c in courses:
    cid, name = c['id'], c['name']
    lines = []
    subj = check_subjective(cid)
    if subj is not None:
        for state, text in subj:
            if state == '检查失败':
                fail += 1
                print(f'\n【{name}】{cid}\n  · [错误] 作业：{text}')
                continue
            lines.append(('作业/' + state, text))
        subj = [] if subj is not None else None
    for sel, kind in (('listItem', '实训'), ('listContainer', '作业')):
        if kind == '作业' and subj is not None:
            continue
        t = ws = None
        try:
            t, ws, _, err = open_list(cid, 'shixun_homework' if sel == 'listItem' else 'common_homework')
            if err == 'EMPTY':
                continue
            if err:
                fail += 1
                print(f'\n【{name}】{cid}\n  · [错误] {kind}：{err}')
                continue
            for card in collect(ws, sel):
                if sel == 'listItem':
                    p = pairs(card)
                    if not p:
                        skip += 1
                        continue
                    if all(a >= b2 for a, b2 in p):
                        continue
                    lines.append((kind, card))
                else:
                    text = card
                    if '补交中' in text or '已开启补交' in text:
                        lines.append((kind + '/可补交', text))
                    elif '提交中' in text:
                        lines.append((kind + '/窗口内(提交状态未知)', text))
                    elif '已截止' in text and '查看作品' not in text:
                        lines.append((kind + '/已截止', text))
        except Exception as e:
            fail += 1
            print(f'\n【{name}】\n  · [错误] {kind}：{type(e).__name__}: {e}')
        finally:
            if ws is not None:
                try:
                    ws.close()
                except Exception:
                    pass
            if t is not None:
                try:
                    b.close_target(t['id'])
                except Exception:
                    pass
    if lines:
        print(f'\n【{name}】{cid}')
        for kind, card in lines:
            todo += 1
            # 保留末尾截止时间，超长从中间截
            text = card if len(card) <= 160 else card[:110] + ' … ' + card[-40:]
            print(f'  · [{kind}] {text}')

print(f'\n未完成/待确认：{todo}；扫描失败：{fail}；无进度信息未判定：{skip}')
