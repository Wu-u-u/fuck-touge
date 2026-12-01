// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";
import { findVideo } from "../../src/sites/zhihuishu/page";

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
