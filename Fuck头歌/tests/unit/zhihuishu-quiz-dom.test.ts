// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";
import { correctOptionIndexes, findClose, findQuiz, findSubmit, normalizeQuizTitle, optionsOf } from "../../src/sites/zhihuishu/quiz-dom";

const rectAt = (el: Element, left: number, top: number, width: number, height: number): void => {
  el.getBoundingClientRect = () => ({
    x: left, y: top, left, top, right: left + width, bottom: top + height,
    width, height, toJSON: () => ({}),
  }) as DOMRect;
};

const layout = (el: Element): void => {
  el.getBoundingClientRect = () => ({
    x: 0, y: 0, left: 0, top: 0, right: 120, bottom: 24,
    width: 120, height: 24, toJSON: () => ({}),
  }) as DOMRect;
};

afterEach(() => {
  document.body.innerHTML = "";
});

describe("zhihuishu quiz DOM", () => {
  it("finds the close button outside the narrow AI quiz root", () => {
    document.body.innerHTML = `
      <div class="ai-card">
        <div class="ai-content">
          <div class="ai-title">AI助教小智给你出题啦！学习过程中有问题，随时点我</div>
          <div class="question">【单选题】戴维孙—革末实验证明了（ ）</div>
          <label class="option"><input type="radio" name="q"> A. 电子的粒子性</label>
          <label class="option"><input type="radio" name="q"> B. 电子的波动性</label>
          <div class="answer">正确答案：B</div>
        </div>
        <button class="close-btn">关闭</button>
      </div>`;
    document.querySelectorAll("*:not(.ai-card)").forEach(layout);
    const dialog = findQuiz();
    expect(dialog).not.toBeNull();
    expect(dialog?.className).toBe("ai-content");
    const close = findClose(dialog!);
    expect(close?.textContent?.trim()).toBe("关闭");
  });

  it("normalizes the quiz title when the platform appends the answer", () => {
    const before = normalizeQuizTitle("AI助教小智 单选题 A. 一 B. 二 C. 三");
    const after = normalizeQuizTitle("AI助教小智 单选题 A. 一 B. 二 C. 三 正确答案：B");
    expect(after).toBe(before);
    expect(normalizeQuizTitle("  题目  正确答案：A  ")).toBe("题目");
  });

  it("finds the new AI随堂练习 dialog without radio inputs", () => {
    document.body.innerHTML = `
      <div class="ai-practice">
        <div class="ai-title">AI随堂练习</div>
        <div class="ai-sub">以下所有内容均由AI生成请注意甄别</div>
        <div class="question"><div class="question-title">克隆具有从父母双方获得的遗传性状。</div>
          <div class="options">
            <div class="option"><div class="prefix">A</div><div class="text">是</div></div>
            <div class="option"><div class="prefix is-right">B</div><div class="text">否</div></div>
          </div>
        </div>
        <div class="submit-btn">提交作答</div>
      </div>`;
    document.querySelectorAll("*").forEach(layout);
    const dialog = findQuiz();
    expect(dialog).not.toBeNull();
    expect(optionsOf(dialog!).map((el) => el.textContent?.trim())).toEqual(["A是", "B否"]);
    expect(findSubmit(dialog!)?.textContent?.trim()).toBe("提交作答");
    expect(correctOptionIndexes(dialog!)).toEqual([1]);
  });

  it("finds a text-only close button and ignores the whole dialog wrapper", () => {
    document.body.innerHTML = `
      <div class="topic-dialog">
        <div class="topic-title">【单选题】测试题</div>
        <label><input type="radio"> A</label>
        <div class="topic-footer"><span class="close">关闭</span></div>
      </div>`;
    document.querySelectorAll("*").forEach(layout);
    const dialog = findQuiz();
    expect(dialog).not.toBeNull();
    const close = findClose(dialog!);
    expect(close?.className).toBe("close");
  });

  it("finds an unlabeled X at the modal top-right", () => {
    document.body.innerHTML = `
      <div class="modal">
        <div class="question-card">
          <div class="q">AI随堂练习</div>
          <label><input type="radio"> A</label>
          <label><input type="radio"> B</label>
        </div>
        <div id="x">×</div>
      </div>`;
    const modal = document.querySelector(".modal")!;
    const card = document.querySelector<HTMLElement>(".question-card")!;
    const x = document.querySelector<HTMLElement>("#x")!;
    rectAt(modal, 100, 100, 900, 500);
    rectAt(card, 140, 160, 800, 300);
    rectAt(x, 960, 110, 24, 24);
    document.querySelectorAll("input,label,.q").forEach((el) => rectAt(el, 150, 170, 80, 24));
    expect(findClose(card)?.id).toBe("x");
  });
});
