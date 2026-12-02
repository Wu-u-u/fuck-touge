/** 智慧树视频页：观察 DOM，点击交给 background 的 debugger 真输入。 */
import {
  DEFAULT_ZHS_CONFIG,
  MAX_ZHS_LOGS,
  ZHS_CONFIG_KEY,
  ZHS_LOGS_KEY,
  ZHS_STATUS_KEY,
  ZHS_WATCH_KEY,
  addZhsWatch,
  answerOptionIndexes,
  isCompletedState,
  mergeZhsLogs,
  normalizeZhsConfig,
  normalizeZhsLogs,
  normalizeZhsStatus,
  normalizeZhsWatch,
  parseCorrectAnswer,
  textIndicatesCompleted,
  type ZhsConfig,
  type ZhsLog,
  type ZhsState,
  type ZhsStatus,
  type ZhsWatch,
} from "./types";
import { correctOptionIndexes, findClose, findQuiz, findSubmit, normalizeQuizTitle, optionsOf, textOf, visible } from "./quiz-dom";
import { findVideo, isStudyPage, itemCompleted, lessonPercent } from "./page";
import { isVideoAtEnd, shouldAdvanceOnComplete, shouldRestartReview } from "./review";
import { bestQualityIndex, qualityRank } from "./quality";
import { watchAdvanced } from "./watch";
import { toast } from "../../ui/toast";

const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

const optionTexts = (options: HTMLElement[]): string[] =>
  options.map((option) => textOf(option).replace(/^[A-Ha-h][.、．:：]\s*/, ""));

const selected = (option: HTMLElement): boolean => {
  if (option instanceof HTMLLabelElement || option.querySelector("input")) {
    const input = option.querySelector("input") as HTMLInputElement | null;
    if (input) return input.checked;
  }
  if (option.querySelector(".prefix.is-checked, .is-checked, .selected, .checked")) return true;
  return /(^|\s)(active|selected|checked|is-checked|topic-item-active)(\s|$)/.test(option.className);
};

const topPoint = (el: Element): { x: number; y: number } => {
  el.scrollIntoView({ block: "center", inline: "center" });
  const rect = el.getBoundingClientRect();
  let x = rect.left + rect.width / 2;
  let y = rect.top + rect.height / 2;
  let win: Window | null = window;
  for (let depth = 0; win && win !== win.top && depth < 8; depth++) {
    try {
      const frame: Element | null = win.frameElement;
      if (!frame) break;
      const frameRect = frame.getBoundingClientRect();
      x += frameRect.left;
      y += frameRect.top;
      win = frame.ownerDocument.defaultView;
    } catch (e) {
      break;
    }
  }
  return { x, y };
};

const isBlockedPage = (): boolean =>
  !!(document.querySelector("#yidun_popup, .yidun_popup, [id^='tcaptcha_transform'], .tcaptcha") &&
    visible(document.querySelector("#yidun_popup, .yidun_popup, [id^='tcaptcha_transform'], .tcaptcha")));

let config: ZhsConfig = { ...DEFAULT_ZHS_CONFIG };
let timer = 0;
let busy = false;
let busyAt = 0;
let started = false;
let statusKey = "";
let logs: ZhsLog[] = [];
let quizKey = "";
let quizStage = 0;
let quizAt = 0;
let quizAttempts = 0;
let closeRetries = 0;
let reviewLessonKey = "";
let lastNextAt = 0;
let lastNextLabel = "";
let lastChapter = "";
let lastLesson = "";
let quizDiagAt = 0;
let quizLesson = "";
const staleQuizzes = new WeakSet<Element>();
let replayKey = "";
let replayCount = 0;
let qualityApplied = false;
let speedUiApplied = false;
let lastSpeedAttempt = 0;
let speedWarned = false;
let lastQualityAttempt = 0;
let qualityWarned = false;
let nextHumanPauseAt = 0;
let humanPauseUntil = 0;
let nextMouseMoveAt = 0;
let videoSeen = false;
let watch: ZhsWatch = normalizeZhsWatch(null);
let lastWatchAt = 0;
let lastVideoTime = 0;
let lastWatchSave = 0;

// 新版课程页用 .chapter-item.current，旧版 /stuStudy 用 .current_play。
const currentItem = (): Element | null =>
  document.querySelector(".chapter-item.current")
  || document.querySelector(".chapter-content-second.current")
  || document.querySelector(".current_play, [class*='current_play']");

const chapterText = (): string => textOf(currentItem()).slice(0, 120);

// 新版播放器是 video.js；旧版播放器控件直接在页面上。控件查询必须限定在各自的根内。
const playerRoot = (): HTMLElement | null => document.querySelector<HTMLElement>(".video-js");
const playerQuery = <T extends HTMLElement>(selector: string): T | null =>
  (playerRoot() || document).querySelector<T>(selector);
const playerQueryAll = (selector: string): HTMLElement[] =>
  [...(playerRoot() || document).querySelectorAll<HTMLElement>(selector)];

const lessonKey = (video: HTMLVideoElement): string => {
  const chapter = chapterText()
    .replace(/已完成|未完成|已学完|学习中|播放中/g, "")
    .replace(/\s+/g, " ")
    .trim();
  return chapter || video.currentSrc || video.src || "";
};

const writeStatus = (state: ZhsState, message: string): void => {
  const status: ZhsStatus = {
    updatedAt: Date.now(),
    state,
    chapter: chapterText(),
    message: message.slice(0, 300),
  };
  const key = `${status.state}|${status.chapter}|${status.message}`;
  if (key === statusKey) return;
  statusKey = key;
  try {
    void chrome.storage.local.set({ [ZHS_STATUS_KEY]: status });
  } catch (e) {}
};

const pushLog = (level: string, text: string): void => {
  const entry: ZhsLog = { at: Date.now(), level, text: text.slice(0, 300) };
  logs = mergeZhsLogs(logs, [entry], MAX_ZHS_LOGS);
  try {
    void chrome.storage.local.set({ [ZHS_LOGS_KEY]: logs });
  } catch (e) {}
};

const send = (message: unknown, timeout = 4000): Promise<any> => {
  const request = (() => {
    try {
      return (chrome.runtime.sendMessage(message) as Promise<any>).catch(() => null);
    } catch (e) {
      return Promise.resolve(null);
    }
  })();
  // debugger attach/detach 偶尔会卡住；不能让 click 永久挂起 busy。
  return Promise.race([
    request,
    new Promise((resolve) => setTimeout(() => resolve(null), timeout)),
  ]);
};

const click = async (el: HTMLElement, label: string): Promise<boolean> => {
  if (!visible(el)) return false;
  const { x, y } = topPoint(el);
  const res = await send({ type: "zhs:click", x, y, label });
  if (!res?.ok) {
    pushLog("error", `${label}点击失败：${res?.error || "真实点击未启用"}`);
    writeStatus("error", `真实点击失败：${res?.error || "请重新加载扩展"}`);
    return false;
  }
  await sleep(120);
  return true;
};

const move = async (el: HTMLElement): Promise<void> => {
  if (!visible(el)) return;
  const { x, y } = topPoint(el);
  await send({ type: "zhs:move", x, y });
  await sleep(180);
};

const applyAnswer = async (dialog: HTMLElement, answer: string[], options: HTMLElement[]): Promise<boolean> => {
  const indexes = answerOptionIndexes(answer, optionTexts(options));
  if (!indexes.length) return false;
  const wanted = new Set(indexes);
  for (let i = 0; i < options.length; i++) {
    const want = wanted.has(i);
    if (selected(options[i]) !== want) {
      if (!(await click(options[i], `选项 ${i + 1}`))) return false;
      await sleep(160);
    }
  }
  return true;
};

/** 关闭弹题：从题目根节点向上找按钮，点击后用 Esc 兜底；AI 小智只有底部「关闭」。 */
const closeQuiz = async (dialog: HTMLElement, attempts: number): Promise<boolean> => {
  for (let i = 0; i < attempts; i++) {
    const still = findQuiz();
    if (!still) return true;
    const close = findClose(still);
    if (!close) {
      if (i === 0) pushLog("warn", "未找到弹题关闭按钮");
      break;
    }
    if (!(await click(close, "关闭弹题"))) break;
    await sleep(360);
    if (!findQuiz()) return true;
  }
  if (findQuiz()) {
    const pressed = await send({ type: "zhs:key", key: "Escape" });
    if (pressed?.ok) {
      await sleep(320);
      if (!findQuiz()) {
        pushLog("info", "已用 Esc 关闭弹题");
        return true;
      }
    }
  }
  return !findQuiz();
};

const finishQuiz = async (dialog: HTMLElement, note: string): Promise<void> => {
  const submit = findSubmit(dialog);
  if (submit && (await click(submit, "提交答案"))) {
    // 平台登记作答需要时间；过早关弹窗会被当成“未作答”拒绝，然后死循环。
    await sleep(900);
  }
  const closed = await closeQuiz(dialog, 2);
  if (closed) {
    pushLog("info", note);
  } else {
    pushLog("warn", `${note}，但弹题仍未关闭，继续重试`);
    writeStatus("quiz", "已作答，正在重试关闭弹题");
  }
  quizStage = 3;
  quizAt = Date.now();
  closeRetries = 0;
  const video = findVideo();
  if (video) void video.play().catch(() => {});
};

const handleQuiz = async (dialog: HTMLElement): Promise<void> => {
  if (busy) return;
  const body = textOf(dialog);
  const options = optionsOf(dialog);
  if (!options.length) return;
  const scope = dialog.closest(".el-dialog__wrapper, [class*='dialog'], [class*='modal']") as HTMLElement | null
    || dialog;
  const scopeText = () => textOf(scope);
  const title = normalizeQuizTitle(
    textOf(dialog.querySelector(".topic-title, .topic-content, .question-topic, .question-title")) || body,
  );
  const page = textOf(dialog.querySelector(".el-pager .number.active"));
  const key = `${page}|${title}|${optionTexts(options).join("|")}`;
  if (key !== quizKey) {
    quizKey = key;
    quizStage = 0;
    quizAttempts = 0;
    closeRetries = 0;
    pushLog("info", `识别到弹题：${title.slice(0, 40)}（${options.length} 个选项）`);
  }
  if (quizStage >= 3) {
    if (quizStage > 3 || Date.now() - quizAt < 900) return;
    if (closeRetries >= 4) {
      pushLog("error", "弹题多次关闭失败，已忽略该弹题，避免卡住整节课");
      staleQuizzes.add(dialog);
      quizKey = "";
      quizStage = 0;
      quizAttempts = 0;
      closeRetries = 0;
      quizLesson = "";
      return;
    }
    closeRetries++;
    quizAt = Date.now();
    if (await closeQuiz(dialog, 1)) {
      pushLog("info", "弹题重试关闭成功");
      quizStage = 4;
      const video = findVideo();
      if (video) void video.play().catch(() => {});
    } else if (closeRetries >= 4) {
      pushLog("error", "弹题多次关闭失败，请手动关闭");
      writeStatus("quiz", "弹题多次关闭失败，等待人工处理");
    }
    return;
  }
  if (quizAttempts >= 8) {
    await finishQuiz(dialog, "弹题超过重试次数，已关闭");
    return;
  }
  busy = true;
  busyAt = Date.now();
  quizAttempts++;
  try {
    writeStatus("quiz", config.mode === "correct" ? "处理弹题（正确作答）" : "处理弹题（快速作答）");
    const answer = parseCorrectAnswer(scopeText());
    if (config.mode === "quick") {
      if (await click(options[0], "快速选项")) {
        await sleep(250);
        await finishQuiz(dialog, "快速作答完成 😋");
      }
      return;
    }
    if (answer.length) {
      if (await applyAnswer(dialog, answer, options)) {
        await finishQuiz(dialog, `已按正确答案 ${answer.join("")} 作答 😋`);
      } else {
        await finishQuiz(dialog, "答案无法映射到选项，已关闭");
      }
      return;
    }
    if (quizStage === 0) {
      if (await click(options[0], "触发正确答案")) {
        pushLog("info", "已选择随机选项，等待平台回显正确答案");
        quizStage = 1;
        quizAt = Date.now();
      }
      return;
    }
    if (quizStage === 1 && Date.now() - quizAt >= 700) {
      const late = parseCorrectAnswer(scopeText());
      if (late.length && (await applyAnswer(dialog, late, options))) {
        await finishQuiz(dialog, `已按正确答案 ${late.join("")} 修正 😋`);
        return;
      }
      const submit = findSubmit(dialog);
      if (submit && (await click(submit, "提交以显示答案"))) {
        quizAt = Date.now();
        quizStage = 2;
        return;
      }
      // AI 小智弹题没有提交按钮，选择后可能延迟回显答案；保留弹题继续等，不要直接关掉。
      quizAt = Date.now();
      quizStage = 2;
      return;
    }
    if (quizStage === 2 && Date.now() - quizAt >= 1200) {
      const result = dialog.querySelector(".answer-container");
      if (result) {
        const right = correctOptionIndexes(dialog);
        const labels = right.map((index) => optionTexts(options)[index]).filter(Boolean);
        if (result.classList.contains("is-right")) {
          await finishQuiz(dialog, "已提交，平台判定正确 😋");
        } else if (labels.length) {
          pushLog("warn", `已提交，平台判定错误；正确答案：${labels.join(" ")}`);
          await finishQuiz(dialog, "已提交（平台判定错误）😋");
        } else {
          pushLog("warn", "已提交，但未读到正确选项");
          await finishQuiz(dialog, "已提交（结果未知）😋");
        }
        return;
      }
      const late = parseCorrectAnswer(scopeText());
      if (late.length && (await applyAnswer(dialog, late, options))) {
        await finishQuiz(dialog, `已按正确答案 ${late.join("")} 修正 😋`);
      } else {
        // 平台不回显答案时不再干等，随机选项已经选过，直接提示并提交/关闭。
        toast("平台未回显正确答案，已随机选择 😋");
        pushLog("warn", "平台未回显正确答案，已随机选择 😋");
        await finishQuiz(dialog, "未回显答案，已随机选择 😋");
      }
    }
  } finally {
    busy = false;
    busyAt = 0;
  }
};

const progressOf = (video: HTMLVideoElement): number => {
  if (!Number.isFinite(video.duration) || video.duration <= 0) return 0;
  return Math.min(1, Math.max(0, video.currentTime / video.duration));
};

const completed = (video: HTMLVideoElement): boolean => {
  const bar = document.querySelector(".current_play .progressbar, .progressbar");
  let barProgress = 0;
  if (bar instanceof HTMLElement) {
    const width = parseFloat(bar.style.width || "0");
    if (Number.isFinite(width)) barProgress = width > 1 ? width / 100 : width;
  }
  const current = document.querySelector(".current_play");
  const completedText = !!current && textIndicatesCompleted(textOf(current));
  return isCompletedState({
    ended: video.ended,
    completed: completedText,
    progress: Math.max(progressOf(video), barProgress),
  });
};

type NextChoice = { el: HTMLElement; completed: boolean };

const findNext = (allowCompleted: boolean): NextChoice | null => {
  // 新版目录有两种行：展开章节里的 .chapter-content-second，和扁平章节（如 8.1-8.4）的 .chapter-item。
  const modernRoots = [...document.querySelectorAll<HTMLElement>("[class*='chapter-content-sec'], .chapter-item")]
    .filter((el) => visible(el) && /^\d+(?:[.．]\d+){1,}/.test(textOf(el)));
  const modern = modernRoots
    .filter((el) => !modernRoots.some((other) => other !== el && el.contains(other)))
    .filter((el, index, all) => all.findIndex((other) => textOf(other) === textOf(el)) === index);
  const legacy = [...document.querySelectorAll<HTMLElement>(".clearfix.video, [class*='video-item']")]
    .filter(visible);
  const items = modern.length ? modern : legacy;
  if (items.length) {
    let current = items.findIndex((item) => /(^|\s)(active|current|selected|is-active|is-current|playing)(\s|$)/.test(item.className));
    if (current < 0) {
      const active = currentItem();
      if (active) current = items.findIndex((item) => active.contains(item) || item.contains(active));
    }
    if (current < 0) {
      const chapter = chapterText().replace(/已完成|未完成|已学完|学习中|播放中/g, "").trim();
      if (chapter) current = items.findIndex((item) => textOf(item).includes(chapter.slice(0, 12)));
    }
    // 不环绕：章末只往后找，避免 8.4 播完又跳回 8.1。
    const ordered = current >= 0 ? items.slice(current + 1) : items.slice();
    const incomplete = ordered.find((item) => !itemCompleted(item));
    if (incomplete) return { el: incomplete, completed: false };
    if (allowCompleted) {
      const review = ordered.find((item) => itemCompleted(item))
        || items[current >= 0 ? current : 0];
      if (review) return { el: review, completed: true };
    }
  }
  const buttons = [...document.querySelectorAll<HTMLElement>(
    "button, [role='button'], a, .next, [class*='next-btn'], [class*='nextBtn'], [class*='next-topic']",
  )].filter(visible);
  const button = buttons.find((item) => /下一节|下一课|下一个/.test(textOf(item)));
  return button ? { el: button, completed: false } : null;
};

const rateOf = (el: HTMLElement): number => {
  const attr = el.getAttribute("rate");
  const raw = attr || textOf(el).replace(/[^0-9.]/g, "");
  return parseFloat(raw);
};

const speedMenuItem = (target: number): HTMLElement | null => {
  const items = playerQueryAll(
    ".speedList [rate], .speedList li, .speedTab15, .speedTab125, [class*='speedTab']",
  ).filter(visible);
  return items.find((item) => {
    const rate = rateOf(item);
    return Number.isFinite(rate) && Math.abs(rate - target) < 0.001;
  }) || null;
};

/**
 * 不直接改 video.playbackRate；先让平台自己的倍速菜单生效，
 * 这样播放器 UI 和内部状态一致，避免“速度变了但界面还是 1.0”的检测点。
 */
const ensureSpeed = async (video: HTMLVideoElement): Promise<void> => {
  if (speedUiApplied && Math.abs(video.playbackRate - config.speed) > 0.05) speedUiApplied = false;
  if (speedUiApplied) return;
  if (Date.now() - lastSpeedAttempt < 5000) return;
  lastSpeedAttempt = Date.now();
  const root = playerRoot();
  if (root) {
    // 新版 video.js：走播放器自己的 playbackRate API，不碰旧版 .speedBox 菜单。
    const player = (window as any).videojs?.getPlayers?.()[root.id];
    try {
      if (typeof player?.playbackRate === "function") player.playbackRate(config.speed);
      else video.playbackRate = config.speed;
    } catch (e) {
      try { video.playbackRate = config.speed; } catch (err) {}
    }
    await sleep(150);
    if (Math.abs(video.playbackRate - config.speed) < 0.05) {
      speedUiApplied = true;
      pushLog("info", `新版播放器已设置 ${config.speed}x`);
    } else if (!speedWarned) {
      speedWarned = true;
      pushLog("warn", `新版播放器设置 ${config.speed}x 未生效`);
    }
    return;
  }
  let box = playerQuery<HTMLElement>(".speedBox");
  if (!box) {
    if (!speedWarned) {
      speedWarned = true;
      pushLog("warn", "播放器没有倍速菜单，保持原速（不直接改 playbackRate）");
    }
    return;
  }
  if (!visible(box)) await move(video);
  box = playerQuery<HTMLElement>(".speedBox");
  if (!visible(box)) {
    if (!speedWarned) {
      speedWarned = true;
      pushLog("warn", "倍速菜单未显示，保持原速");
    }
    return;
  }
  let list = playerQuery<HTMLElement>(".speedList");
  if (!visible(list)) {
    // 有些播放器是 hover 展开，不是 click 展开；先移动真实鼠标，再必要时点击。
    await move(box);
    await sleep(250);
    list = playerQuery<HTMLElement>(".speedList");
  }
  if (!visible(list)) {
    await click(box, "倍速菜单");
    await sleep(350);
    list = playerQuery<HTMLElement>(".speedList");
  }
  const item = speedMenuItem(config.speed);
  if (!item) {
    if (!speedWarned) {
      speedWarned = true;
      pushLog("warn", `播放器没有 ${config.speed}x 档位，保持原速`);
    }
    return;
  }
  if (await click(item, `倍速 ${config.speed}x`)) {
    await sleep(500);
    if (Math.abs(video.playbackRate - config.speed) < 0.05) {
      speedUiApplied = true;
      pushLog("info", `已通过播放器菜单设置 ${config.speed}x`);
      return;
    }
  }
  if (!speedWarned) {
    speedWarned = true;
    pushLog("warn", "倍速菜单点击后未生效，保持原速");
  }
};

const applyQuality = async (): Promise<void> => {
  if (qualityApplied || config.quality !== "smooth") return;
  if (Date.now() - lastQualityAttempt < 5000) return;
  lastQualityAttempt = Date.now();
  let box = playerQuery<HTMLElement>(".definiBox");
  if (!visible(box)) {
    const video = findVideo();
    if (video) await move(video);
    box = playerQuery<HTMLElement>(".definiBox");
  }
  if (!visible(box)) {
    if (!qualityWarned) {
      qualityWarned = true;
      pushLog("warn", "清晰度菜单未显示，保持默认画质");
    }
    return;
  }
  await move(box);
  await sleep(250);
  if (!visible(playerQuery<HTMLElement>(".line1bq"))) {
    await click(box, "清晰度菜单");
    await sleep(350);
  }
  const menu = box.closest<HTMLElement>("[class*='defini'], [class*='quality']")?.parentElement
    || box.parentElement || document.body;
  const candidates = [...menu.querySelectorAll<HTMLElement>("li, .line1bq, a, div, span")]
    .filter(visible)
    .map((el) => ({ el, label: textOf(el) }))
    .filter(({ el, label }) => label.length <= 16 && qualityRank(label) !== null);
  const best = candidates[bestQualityIndex(candidates.map(({ label }) => label))]?.el;
  if (!best) {
    if (!qualityWarned) {
      qualityWarned = true;
      pushLog("warn", "未找到流畅/清晰度选项，保持默认画质");
    }
    return;
  }
  const label = textOf(best);
  if (await click(best, label === "流畅" ? "流畅画质" : `最低画质 ${label}`)) {
    qualityApplied = true;
    pushLog("info", `已通过播放器菜单设置${label === "流畅" ? "流畅画质" : `最低画质 ${label}`}`);
  }
};

const mouseMoveDelay = (): number => 25_000 + Math.round(Math.random() * 45_000);

const nudgeMouse = (video: HTMLVideoElement): void => {
  try {
    const rect = video.getBoundingClientRect();
    const x = rect.left + rect.width * (0.2 + Math.random() * 0.6);
    const y = rect.top + rect.height * (0.2 + Math.random() * 0.6);
    const target = video.ownerDocument || document;
    target.dispatchEvent(new MouseEvent("mousemove", {
      bubbles: true, cancelable: true, view: window, clientX: x, clientY: y,
    }));
  } catch (e) {}
};

const humanPauseDelay = (): number => 42_000 + Math.round(Math.random() * 78_000);

// 当前小节所在章的下一个折叠章节。7.4 这种章末课要先把第八章展开，才能看到 8.1。
const nextChapterHeader = (): HTMLElement | null => {
  const chapters = [...document.querySelectorAll<HTMLElement>(".el-collapse-item")];
  const root = currentItem()?.closest<HTMLElement>(".el-collapse-item") || null;
  const start = root ? chapters.indexOf(root) + 1 : 0;
  for (const chapter of chapters.slice(start)) {
    const header = chapter.querySelector<HTMLElement>(".el-collapse-item__header");
    if (header && visible(header) && header.getAttribute("aria-expanded") !== "true") return header;
  }
  return null;
};

const goNext = async (): Promise<void> => {
  if (busy) return;
  const next = findNext(config.reviewCompleted);
  if (!next) {
    const header = nextChapterHeader();
    if (header) {
      busy = true;
      busyAt = Date.now();
      try {
        writeStatus("next", "展开下一章");
        if (await click(header, "展开下一章")) {
          pushLog("info", `展开下一章：${textOf(header).slice(0, 60)}`);
          lastNextAt = 0;
        }
        // 折叠展开有动画；等布局稳定后下一 tick 再找小节，避免点到旧坐标。
        await sleep(1500);
      } finally {
        busy = false;
        busyAt = 0;
      }
      return;
    }
    writeStatus("done", config.reviewCompleted ? "没有可复习的已完成课程" : "没有下一节");
    return;
  }
  const label = textOf(next.el).slice(0, 100);
  if (label === lastNextLabel && Date.now() - lastNextAt < 60_000) {
    writeStatus("next", "已点击下一节，但页面还没切换");
    return;
  }
  if (Date.now() - lastNextAt < 8000) return;
  busy = true;
  busyAt = Date.now();
  lastWatchAt = 0;
  lastNextAt = Date.now();
  lastNextLabel = label;
  try {
    writeStatus("next", next.completed ? "复习已完成课程" : "准备下一节");
    // 每次切换前随机停顿 1.031–2.5s，避免机械连点。
    await sleep(1031 + Math.round(Math.random() * 1469));
    // 平滑滚动/折叠动画会让坐标在点击前变化；先滚到中间再等一拍。
    next.el.scrollIntoView({ block: "center" });
    await sleep(500);
    if (!next.el.isConnected || !visible(next.el)) {
      lastNextAt = 0;
      lastNextLabel = "";
      writeStatus("next", "下一节位置变化，稍后重试");
      return;
    }
    const beforeLesson = chapterText();
    const ok = await click(next.el, next.completed ? "复习已完成课程" : "下一节");
    if (ok) {
      await sleep(2000);
      const afterLesson = chapterText();
      if (!afterLesson || afterLesson === beforeLesson) {
        pushLog("warn", "点击下一节后页面未切换，稍后重试");
        lastNextAt = 0;
        lastNextLabel = "";
        writeStatus("next", "点击后未切换，稍后重试");
        return;
      }
      pushLog("info", `${next.completed ? "复习" : "切换到"}：${label.slice(0, 80)}`);
      qualityApplied = false;
      speedUiApplied = false;
      speedWarned = false;
      qualityWarned = false;
      lastSpeedAttempt = 0;
      lastQualityAttempt = 0;
      nextMouseMoveAt = Date.now() + mouseMoveDelay();
      lastVideoTime = 0;
      await sleep(1200);
      const video = findVideo();
      if (video) {
        await ensureSpeed(video);
        void video.play().catch(() => {});
      }
    }
  } finally {
    busy = false;
    busyAt = 0;
  }
};

const saveWatch = (force = false): void => {
  const now = Date.now();
  if (!force && now - lastWatchSave < 2000) return;
  lastWatchSave = now;
  try {
    void chrome.storage.local.set({ [ZHS_WATCH_KEY]: watch });
  } catch (e) {}
};

const accumulateWatch = (video: HTMLVideoElement | null): void => {
  const now = Date.now();
  const current = video?.currentTime || 0;
  const active = !!video && watchAdvanced({
    paused: video.paused,
    readyState: video.readyState,
    visible: document.visibilityState === "visible",
    current,
    last: lastVideoTime,
  });
  lastVideoTime = current;
  if (!active) {
    lastWatchAt = 0;
    return;
  }
  if (lastWatchAt > 0) {
    watch = addZhsWatch(watch, (now - lastWatchAt) / 1000, now);
    saveWatch();
  }
  lastWatchAt = now;
};

const tick = async (): Promise<void> => {
  // 真实点击依赖后台消息；扩展重载/页面冻结时可能永远不返回，busy 卡死会停掉全部处理。
  if (busy && busyAt && Date.now() - busyAt > 20_000) {
    busy = false;
    busyAt = 0;
    pushLog("warn", "上一轮操作超过 20 秒未结束，已强制恢复");
  }
  if (!config.enabled || busy) return;
  const chapter = chapterText();
  if (chapter !== lastChapter) {
    lastChapter = chapter;
    lastNextLabel = "";
  }
  if (isBlockedPage()) {
    lastWatchAt = 0;
    writeStatus("blocked", "检测到安全验证，已暂停，请手动完成");
    return;
  }
  if (!isStudyPage(location.href)) {
    lastWatchAt = 0;
    writeStatus("idle", "等待进入课程页");
    return;
  }
  // 平台可能已经切到下一节，但上一节的弹窗还残留在 DOM 里；先判课再判弹题。
  const lessonVideo = findVideo();
  const lessonNow = lessonVideo ? chapterText() : "";
  if (lessonNow && quizLesson && lessonNow !== quizLesson) {
    const stale = findQuiz();
    if (stale) staleQuizzes.add(stale);
    quizKey = "";
    quizStage = 0;
    quizAttempts = 0;
    closeRetries = 0;
    quizLesson = "";
    pushLog("info", "课程已切换，丢弃上一节残留弹题");
  }
  const quiz = findQuiz();
  if (!quiz) {
    const dialogs = document.querySelectorAll(".ai-class-exercise-dialog").length;
    const options = document.querySelectorAll(".option").length;
    if ((dialogs || options >= 2) && Date.now() - quizDiagAt > 5000) {
      quizDiagAt = Date.now();
      pushLog("warn", `findQuiz 未命中：dialog=${dialogs} option=${options}`);
    }
  }
  if (quiz && !staleQuizzes.has(quiz)) {
    if (!quizLesson) quizLesson = lessonNow || (lessonVideo ? lessonKey(lessonVideo) : "");
    if (busy && Date.now() - quizDiagAt > 5000) {
      quizDiagAt = Date.now();
      pushLog("warn", "弹题已出现，但上一轮处理还没结束（busy）");
    }
    lastWatchAt = 0;
    await handleQuiz(quiz);
    return;
  }
  if (!quiz && quizLesson && !document.querySelector(".ai-class-exercise-dialog")) quizLesson = "";
  if (quizStage === 3) {
    quizKey = "";
    quizStage = 0;
    quizAttempts = 0;
  }
  const video = findVideo();
  if (!video) {
    lastWatchAt = 0;
    writeStatus("waiting", "等待视频加载");
    return;
  }
  const currentLesson = lessonKey(video);
  if (currentLesson && currentLesson !== lastLesson) {
    lastLesson = currentLesson;
    replayKey = "";
    replayCount = 0;
    quizKey = "";
    quizStage = 0;
    quizAttempts = 0;
    closeRetries = 0;
    quizLesson = "";
    speedUiApplied = false;
    qualityApplied = false;
    speedWarned = false;
    qualityWarned = false;
    lastSpeedAttempt = 0;
    lastQualityAttempt = 0;
    lastWatchAt = 0;
    lastVideoTime = 0;
    lastNextLabel = "";
    pushLog("info", `检测到课程切换：${currentLesson.slice(0, 50)}`);
  }
  if (!videoSeen) {
    videoSeen = true;
    nextHumanPauseAt = Date.now() + humanPauseDelay();
    nextMouseMoveAt = Date.now() + mouseMoveDelay();
    pushLog("info", "已识别视频，开始播放监控");
  }
  const now = Date.now();
  if (humanPauseUntil > 0) {
    if (now < humanPauseUntil) {
      lastWatchAt = 0;
      writeStatus("paused", "模拟人工动作，暂停约 3 秒");
      return;
    }
    humanPauseUntil = 0;
    nextHumanPauseAt = now + humanPauseDelay();
    void video.play().catch(() => {});
  } else if (!video.paused && now >= nextHumanPauseAt) {
    humanPauseUntil = now + 3000;
    nextHumanPauseAt = now + humanPauseDelay();
    lastWatchAt = 0;
    try { video.pause(); } catch (e) {}
    writeStatus("paused", "模拟人工动作，暂停约 3 秒");
    return;
  }
  if (!video.paused && now >= nextMouseMoveAt) {
    nudgeMouse(video);
    nextMouseMoveAt = now + mouseMoveDelay();
  }
  await ensureSpeed(video);
  accumulateWatch(video);
  if (config.quality === "smooth" && !qualityApplied && !video.paused) {
    void applyQuality();
  }
  const lesson = lessonKey(video);
  const platformCompleted = completed(video);
  if (shouldRestartReview({
    reviewCompleted: config.reviewCompleted,
    autoNext: config.autoNext,
    platformCompleted,
    lessonKey: lesson,
    restartedKey: reviewLessonKey,
  })) {
    reviewLessonKey = lesson;
    lastWatchAt = 0;
    lastVideoTime = 0;
    try { video.currentTime = 0; } catch (e) {}
    void video.play().catch(() => {});
    writeStatus("playing", "复习已完成课程 · 从头播放");
    pushLog("info", "已完成课程从头播放");
    return;
  }
  if (!platformCompleted && lesson && lesson !== reviewLessonKey) reviewLessonKey = lesson;
  if (platformCompleted && shouldAdvanceOnComplete(
    config.reviewCompleted, lesson, reviewLessonKey, isVideoAtEnd(video.currentTime, video.duration, video.ended),
  )) {
    // 视频到结尾但目录只有 70%~90%：多半是随堂练习没登记，平台不给完成。
    // 真实点击视频（ended 状态会原生从 0 重播），把这一节重新走完；最多 2 次，避免死循环。
    if (config.autoNext && video.ended) {
      await sleep(800);
      const percent = lessonPercent(currentItem());
      if (percent !== null && percent < 100) {
        const key = chapterText() || lesson;
        if (replayKey !== key) {
          replayKey = key;
          replayCount = 0;
        }
        if (replayCount < 2) {
          replayCount++;
          if (await click(video, "重播未完成课程")) {
            lastWatchAt = 0;
            lastVideoTime = 0;
            pushLog("warn", `本节仅 ${Math.round(percent)}%，重播第 ${replayCount} 次`);
            writeStatus("playing", `本节未完成（${Math.round(percent)}%），从头重播`);
            return;
          }
        } else {
          pushLog("warn", `本节重播 ${replayCount} 次仍未完成，继续下一节`);
        }
      } else {
        replayKey = "";
        replayCount = 0;
      }
    }
    if (config.autoNext) {
      await goNext();
    } else {
      writeStatus("done", "本节已完成");
    }
    return;
  }
  if (video.paused) {
    writeStatus("paused", "视频已暂停，尝试恢复播放");
    void video.play().catch(() => writeStatus("paused", "浏览器阻止自动播放，请手动点播放"));
  } else {
    const actual = Number.isFinite(video.playbackRate) ? video.playbackRate : 1;
    const applied = Math.abs(actual - config.speed) < 0.05;
    writeStatus(
      "playing",
      applied ? `播放中 · ${actual}x` : `播放中 · 原速 ${actual}x（${config.speed}x 菜单未生效）`,
    );
  }
};

const start = (): void => {
  if (started) return;
  started = true;
  humanPauseUntil = 0;
  videoSeen = false;
  nextHumanPauseAt = Date.now() + humanPauseDelay();
  nextMouseMoveAt = Date.now() + mouseMoveDelay();
  writeStatus("waiting", "正在检测视频…");
  pushLog("info", "自动化已启动（首次点击时建立真实输入连接）");
  if (!timer) timer = window.setInterval(() => { void tick(); }, 1000);
  void tick();
};

const stop = (): void => {
  started = false;
  if (timer) {
    clearInterval(timer);
    timer = 0;
  }
  saveWatch(true);
  lastWatchAt = 0;
  humanPauseUntil = 0;
  nextMouseMoveAt = 0;
  lastVideoTime = 0;
  writeStatus("idle", "已停止");
  void send({ type: "zhs:detach" });
};

const load = (): void => {
  try {
    chrome.storage.local.get([ZHS_CONFIG_KEY, ZHS_LOGS_KEY, ZHS_WATCH_KEY], (result) => {
      config = normalizeZhsConfig(result?.[ZHS_CONFIG_KEY]);
      logs = normalizeZhsLogs(result?.[ZHS_LOGS_KEY]);
      watch = normalizeZhsWatch(result?.[ZHS_WATCH_KEY]);
      if (config.enabled) start();
      else writeStatus("idle", "未启动");
    });
  } catch (e) {
    writeStatus("error", "读取配置失败");
  }
};

chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== "local" || !changes[ZHS_CONFIG_KEY]) return;
  const next = normalizeZhsConfig(changes[ZHS_CONFIG_KEY].newValue);
  if (next.speed !== config.speed) {
    speedUiApplied = false;
    speedWarned = false;
    lastSpeedAttempt = 0;
  }
  if (next.quality !== config.quality) {
    qualityApplied = false;
    qualityWarned = false;
    lastQualityAttempt = 0;
  }
  if (next.reviewCompleted !== config.reviewCompleted || next.autoNext !== config.autoNext) {
    reviewLessonKey = "";
  }
  config = next;
  if (config.enabled) start();
  else stop();
});

if (window.top === window.self) {
  load();
  window.addEventListener("pagehide", () => {
    saveWatch(true);
    if (started) void send({ type: "zhs:detach" });
  });
}
