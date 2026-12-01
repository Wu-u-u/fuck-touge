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

  it("accepts full-width AI practice options (972px), not just compact ones", () => {
    document.body.innerHTML = `
      <div class="el-overlay-dialog" role="dialog">
        <div class="el-dialog ai-class-exercise-dialog">
          <div class="ques-list"><div class="item">
            <span class="type">1. [判断题] </span>认识论和美学追求的都是客观普遍性
            <div class="option"><span class="class-question-select">A</span><span class="answer">对</span></div>
            <div class="option"><span class="class-question-select">B</span><span class="answer">错</span></div>
          </div></div>
        </div>
      </div>`;
    const modal = document.querySelector<HTMLElement>(".el-dialog")!;
    rectAt(modal, 300, 250, 1042, 400);
    document.querySelectorAll(".ques-list,.item,.option,.type,.answer,.class-question-select")
      .forEach((el) => rectAt(el, 347, 430, 972, 28));
    const found = findQuiz()!;
    expect(found).toBeTruthy();
    expect(optionsOf(found).length).toBe(2);
  });

  it("finds the new AI class exercise dialog by its stable class", () => {
    document.body.innerHTML = `
      <div class="el-dialog ai-class-exercise-dialog">
        <div class="type">判断题</div>
        <div class="option"><div class="prefix">A</div><div class="text">对</div></div>
        <div class="option"><div class="prefix">B</div><div class="text">错</div></div>
      </div>`;
    const modal = document.querySelector<HTMLElement>(".ai-class-exercise-dialog")!;
    rectAt(modal, 100, 100, 900, 500);
    document.querySelectorAll(".type,.option,.prefix,.text")
      .forEach((el) => rectAt(el, 120, 140, 800, 40));
    expect(findQuiz()?.className).toContain("ai-class-exercise-dialog");
  });

  it("finds the AI practice modal from the visible A/B options alone", () => {
    document.body.innerHTML = `
      <div class="page-layout">
        <div class="modal">
          <div class="type">单选题</div>
          <div class="question-title">生殖性克隆属于无性生殖，不发生基因交换。</div>
          <div class="option"><div class="prefix">A</div><div class="text">是</div></div>
          <div class="option"><div class="prefix">B</div><div class="text">否</div></div>
        </div>
      </div>`;
    const page = document.querySelector<HTMLElement>(".page-layout")!;
    const modal = document.querySelector<HTMLElement>(".modal")!;
    rectAt(page, 0, 0, 1700, 1200);
    rectAt(modal, 100, 100, 900, 500);
    document.querySelectorAll(".type,.question-title,.option,.prefix,.text")
      .forEach((el) => rectAt(el, 120, 140, 800, 40));
    expect(findQuiz()?.className).toBe("modal");
  });

  it("finds the AI practice modal by its submit button when the title is not in DOM", () => {
    document.body.innerHTML = `
      <div class="page-layout">
        <div class="modal">
          <div class="type">单选题</div>
          <div class="question-title">生殖性克隆属于无性生殖，不发生基因交换。</div>
          <div class="option"><div class="prefix">A</div><div class="text">是</div></div>
          <div class="option"><div class="prefix">B</div><div class="text">否</div></div>
          <div class="operate-btn">提交作答</div>
        </div>
      </div>`;
    const page = document.querySelector<HTMLElement>(".page-layout")!;
    const modal = document.querySelector<HTMLElement>(".modal")!;
    rectAt(page, 0, 0, 1700, 1200);
    rectAt(modal, 100, 100, 900, 500);
    document.querySelectorAll(".type,.question-title,.option,.prefix,.text")
      .forEach((el) => rectAt(el, 120, 140, 800, 40));
    rectAt(document.querySelector(".operate-btn")!, 120, 500, 200, 40);
    expect(findQuiz()?.className).toBe("modal");
  });

  it("does not climb from the page layout that contains the AI title", () => {
    document.body.innerHTML = `
      <div class="page-layout">
        <div class="modal">
          <h2>AI随堂练习</h2>
          <div class="type">单选题</div>
          <div class="option"><div class="prefix">A</div><div class="text">是</div></div>
          <div class="option"><div class="prefix">B</div><div class="text">否</div></div>
        </div>
      </div>`;
    const page = document.querySelector<HTMLElement>(".page-layout")!;
    const modal = document.querySelector<HTMLElement>(".modal")!;
    rectAt(page, 0, 0, 1700, 1200);
    rectAt(modal, 100, 100, 900, 500);
    document.querySelectorAll("h2,.type,.option,.prefix,.text").forEach((el) => rectAt(el, 120, 140, 800, 40));
    expect(findQuiz()?.className).toBe("modal");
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
