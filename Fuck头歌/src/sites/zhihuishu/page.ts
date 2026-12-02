/** 智慧树页面定位：顶层文档 + 同源 iframe，深度有限，避免跨域异常无限递归。 */
import { textOf, visible } from "./quiz-dom";
import { textIndicatesCompleted } from "./types";

export const findVideo = (doc: Document = document, depth = 2): HTMLVideoElement | null => {
  // 新版 video.js 页面可能先渲染一个隐藏的占位 video，不能只看第一个。
  for (const direct of doc.querySelectorAll<HTMLVideoElement>("video")) {
    if (visible(direct)) return direct;
  }
  if (depth <= 0) return null;
  for (const iframe of doc.querySelectorAll("iframe")) {
    try {
      const nested = iframe.contentDocument;
      if (!nested) continue;
      const found = findVideo(nested, depth - 1);
      if (found) return found;
    } catch (e) {}
  }
  return null;
};

/** 只处理课程学习页；首页/学堂页不启动计时和播放监控。 */
export const isStudyPage = (href: string): boolean => {
  try {
    const path = new URL(href).pathname.replace(/\/+$/, "");
    return path === "/stuStudy" || path === "/study/index";
  } catch (e) {
    return false;
  }
};

/** 目录行进度：新版 aria-valuenow，旧版 .progressbar 宽度 / “已学习 70%” 文本。 */
export const lessonPercent = (item: Element | null): number | null => {
  if (!item) return null;
  if (item.querySelector(".finish-icon, .time_icofinish")) return 100;
  if (textIndicatesCompleted(textOf(item))) return 100;
  const bar = item.querySelector<HTMLElement>("[role='progressbar'], .progressbar");
  if (bar) {
    const now = Number(bar.getAttribute("aria-valuenow"));
    if (Number.isFinite(now)) return Math.min(100, Math.max(0, now));
    const width = parseFloat(bar.style.width || "");
    if (Number.isFinite(width)) return Math.min(100, Math.max(0, width > 1 ? width : width * 100));
  }
  const m = textOf(item).match(/(\d{1,3})\s*%/);
  return m ? Math.min(100, Number(m[1])) : null;
};

/** 目录行是否已完成：新版 finish-icon / 旧版 time_icofinish / 进度 100。 */
export const itemCompleted = (item: HTMLElement): boolean => lessonPercent(item) === 100;
