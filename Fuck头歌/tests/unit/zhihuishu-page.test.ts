// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";
import { findVideo, itemCompleted, lessonPercent } from "../../src/sites/zhihuishu/page";

const layout = (el: Element): void => {
  el.getBoundingClientRect = () => ({
    x: 0, y: 0, left: 0, top: 0, right: 320, bottom: 180,
    width: 320, height: 180, toJSON: () => ({}),
  }) as DOMRect;
};

afterEach(() => {
  document.body.innerHTML = "";
});

describe("zhihuishu video lookup", () => {
  it("finds a video inside a same-origin iframe", () => {
    const frame = document.createElement("iframe");
    document.body.appendChild(frame);
    const doc = frame.contentDocument!;
    doc.body.innerHTML = '<video id="nested"></video>';
    const video = doc.querySelector("video")!;
    layout(video);
    expect(findVideo()).toBe(video);
  });

  it("skips a hidden first video and finds the playing one", () => {
    document.body.innerHTML = '<video id="hidden" style="display:none"></video><video id="playing"></video>';
    document.querySelectorAll("video").forEach(layout);
    expect(findVideo()?.id).toBe("playing");
  });

  it("prefers a visible top-level video", () => {
    document.body.innerHTML = '<video id="top"></video><iframe></iframe>';
    const top = document.querySelector("video")!;
    layout(top);
    expect(findVideo()?.id).toBe("top");
  });
});

describe("zhihuishu lesson completion", () => {
  it("treats the new finish-icon and 100% progress as completed", () => {
    document.body.innerHTML = `
      <div class="chapter-item"><div class="item-box">
        <img class="finish-icon">8.1 已完成课
      </div></div>
      <div class="chapter-item"><div class="item-box">
        <div class="progress-div"><div role="progressbar" aria-valuenow="100"></div></div>8.2 进度满
      </div></div>
      <div class="chapter-item"><div class="item-box">
        <div class="progress-div"><div role="progressbar" aria-valuenow="42"></div></div>8.3 进行中
      </div></div>`;
    const items = [...document.querySelectorAll<HTMLElement>(".chapter-item")];
    expect(itemCompleted(items[0])).toBe(true);
    expect(itemCompleted(items[1])).toBe(true);
    expect(itemCompleted(items[2])).toBe(false);
    expect(lessonPercent(items[2])).toBe(42);
  });

  it("reads old-player completion and percent text", () => {
    document.body.innerHTML = `
      <li class="clearfix video current_play"><i class="time_icofinish"></i>旧版已完成</li>
      <li class="clearfix video"><span>已学习 70%</span></li>`;
    const items = [...document.querySelectorAll<HTMLElement>(".clearfix.video")];
    expect(itemCompleted(items[0])).toBe(true);
    expect(lessonPercent(items[1])).toBe(70);
    expect(itemCompleted(items[1])).toBe(false);
  });
});
