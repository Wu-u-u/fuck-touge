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

/** 目录行是否已完成：新版用 finish-icon / 进度 100，旧版可能直接写文字。 */
export const itemCompleted = (item: HTMLElement): boolean => {
  if (textIndicatesCompleted(textOf(item))) return true;
  if (item.querySelector(".finish-icon")) return true;
  const bar = item.querySelector<HTMLElement>("[role='progressbar']");
  const now = Number(bar?.getAttribute("aria-valuenow") || "0");
  return Number.isFinite(now) && now >= 100;
};
