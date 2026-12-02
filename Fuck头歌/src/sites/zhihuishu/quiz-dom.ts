/** 智慧树弹题 DOM 定位：纯 DOM 逻辑，便于在 jsdom 里回归测试。 */

export const visible = (el: Element | null): el is HTMLElement => {
  if (!el) return false;
  const rect = el.getBoundingClientRect();
  if (rect.width < 2 || rect.height < 2) return false;
  // Element UI 关弹窗时只给外层 wrapper 写 display:none；子元素的 computed style 仍是 visible。
  for (let node = el as HTMLElement | null; node; node = node.parentElement) {
    if (node.style && (node.style.display === "none" || node.style.visibility === "hidden")) return false;
  }
  const style = getComputedStyle(el);
  return style.display !== "none" && style.visibility !== "hidden" && Number(style.opacity || "1") > 0;
};

export const textOf = (el: Element | null): string => (el?.textContent || "").replace(/\s+/g, " ").trim();

const containsOptions = (el: HTMLElement): boolean =>
  !!el.querySelector("input[type='radio'], input[type='checkbox'], .topic-item, .option-item, .choice-item, .answer-option, .option, .answer, [role='radio'], [role='option']");

const OPTION_TEXT = /^[A-H](?![A-Za-z])/;
const OPTION_SELECTOR = [
  "[role='radio']", "[role='option']", ".option-item", ".answer-option", ".choice-item",
  ".option", ".answer", ".choice", "[class*='option']", "[class*='answer']", "li", "label",
].join(",");

/** 新版「AI随堂练习」没有 input，只能按 A/B 文本和行高找选项。 */
export const textOptionsOf = (dialog: HTMLElement): HTMLElement[] => {
  const found = [...dialog.querySelectorAll<HTMLElement>(OPTION_SELECTOR)]
    .filter((el) => visible(el) && OPTION_TEXT.test(textOf(el)));
  const rect = (el: HTMLElement): DOMRect => el.getBoundingClientRect();
  const sized = found.filter((el) => {
    const r = rect(el);
    return r.width >= 40 && r.width <= 1400 && r.height >= 18 && r.height <= 120;
  });
  const leaves = sized.filter((el) => !sized.some((other) => other !== el && el.contains(other)));
  const seen = new Set<string>();
  const out: HTMLElement[] = [];
  for (const el of leaves) {
    const text = textOf(el);
    if (seen.has(text)) continue;
    seen.add(text);
    out.push(el);
  }
  return out;
};

/** 去掉平台回显的答案和尾部空白，避免同一个弹题每秒被当成新题。 */
export const normalizeQuizTitle = (text: string): string =>
  text.replace(/正确答案[\s\S]*$/, "").replace(/\s+/g, " ").trim().slice(0, 120);

export const findQuiz = (doc: Document = document): HTMLElement | null => {
  const candidates = doc.querySelectorAll<HTMLElement>(
    ".ai-class-exercise-dialog, #playTopic-dialog, [class*='topic-dialog'], .el-dialog__wrapper .el-dialog, [role='dialog']",
  );
  for (const el of candidates) {
    if (!visible(el)) continue;
    const body = textOf(el);
    if (body.length > 2 && /题|正确答案|选择|判断/.test(body)
      && (containsOptions(el) || textOptionsOf(el).length >= 2)) return el;
  }
  // 新版 AI 随堂练习的标题是样式/伪元素，DOM 里没有「AI随堂练习」文字；
  // 先用可见的 A/B 选项反推弹题容器，避免按钮/标题不在同一棵子树里。
  const optionEls = [...doc.querySelectorAll<HTMLElement>(".option")].filter(visible);
  if (optionEls.length >= 2) {
    let root: HTMLElement | null = optionEls[0].parentElement;
    for (let depth = 0; depth < 8 && root && root !== doc.body; depth++) {
      if (visible(root) && root.querySelectorAll(".option").length >= 2
        && /单选题|多选题|判断题|题/.test(textOf(root))) return root;
      root = root.parentElement;
    }
  }
  // 再用「提交作答」按钮反推，兼容选项和按钮不在同一层的弹窗。
  const submits = [...doc.querySelectorAll<HTMLElement>(
    "button, [role='button'], .btn, .operate-btn, [class*='btn'], [class*='submit'], div, span",
  )]
    .filter((el) => {
      if (!visible(el) || textOf(el) !== "提交作答") return false;
      const r = el.getBoundingClientRect();
      return r.width >= 24 && r.width <= 420 && r.height >= 16 && r.height <= 100;
    })
    .sort((a, b) => {
      const ar = a.getBoundingClientRect();
      const br = b.getBoundingClientRect();
      return ar.width * ar.height - br.width * br.height;
    });
  const submit = submits[0];
  if (submit) {
    let root: HTMLElement | null = submit.parentElement;
    for (let depth = 0; depth < 9 && root && root !== doc.body; depth++) {
      if (visible(root) && root.querySelectorAll(".option").length >= 2
        && /单选题|多选题|判断题|题/.test(textOf(root))) return root;
      root = root.parentElement;
    }
  }
  // AI 助教小智弹题经常没有 .el-dialog，只靠标题和单选/多选控件。
  // 不能选第一个匹配的祖先容器：整页 layout 的 textContent 也包含标题，会从 body 上找不到根。
  const titles = [...doc.querySelectorAll<HTMLElement>("div,span,h1,h2,h3")]
    .filter((el) => visible(el) && /AI助教小智给你出题|AI助教.*出题|AI随堂练习|AI随堂/.test(textOf(el)))
    .sort((a, b) => textOf(a).length - textOf(b).length);
  const direct = titles.find((el) => [...el.childNodes].some(
    (node) => node.nodeType === Node.TEXT_NODE && /AI随堂|AI助教/.test(node.textContent || ""),
  ));
  const title = direct || titles[0];
  if (!title) return null;
  let root: HTMLElement | null = title;
  for (let depth = 0; depth < 9 && root && root !== doc.body; depth++) {
    const rect = root.getBoundingClientRect();
    if (visible(root) && rect.width < 1600 && rect.height < 1200
      && /题|选择|判断|正确答案|提交作答/.test(textOf(root))
      && (containsOptions(root) || textOptionsOf(root).length >= 2)) {
      return root;
    }
    root = root.parentElement;
  }
  return null;
};

export const optionsOf = (dialog: HTMLElement): HTMLElement[] => {
  const selectors = [
    ".topic-item", ".option-item", ".choice-item", ".answer-option", ".topic .radio ul > li",
  ];
  for (const selector of selectors) {
    const found = [...dialog.querySelectorAll<HTMLElement>(selector)].filter(visible);
    if (found.length) return found;
  }
  const inputs = [...dialog.querySelectorAll<HTMLInputElement>("input[type='radio'], input[type='checkbox']")]
    .filter((input) => visible(input) || visible((input as Element).closest("label")))
    .map((input) => ((input as Element).closest("label") || input.parentElement || input) as HTMLElement);
  if (inputs.length) return inputs;
  const textOptions = textOptionsOf(dialog);
  if (textOptions.length) return textOptions;
  const fallback = [...dialog.querySelectorAll<HTMLElement>("ul > li")]
    .filter((el) => visible(el) && textOf(el) && !/^\d+$/.test(textOf(el)));
  return fallback;
};

/** 新版 AI 随堂练习提交后，正确选项的 .prefix 会带 is-right。 */
export const correctOptionIndexes = (dialog: HTMLElement): number[] =>
  optionsOf(dialog)
    .map((option, index) => option.querySelector(".prefix.is-right, .is-right") ? index : -1)
    .filter((index) => index >= 0);

export const findSubmit = (dialog: HTMLElement): HTMLElement | null => {
  const buttons = [...dialog.querySelectorAll<HTMLElement>(
    "button, .btn, .topic-btn, .submit-btn, .operate-btn, .confirm, [role='button'], [class*='submit']",
  )].filter(visible);
  return buttons.find((button) => /提交|确定|确认|回答|知道了/.test(textOf(button))) || null;
};

const CLOSE_TEXT = /^(关闭|关闭弹窗|知道了|继续学习|确定|完成)$/;
const CLOSE_SELECTOR = [
  ".header-icon", ".close-box", ".close-btn", ".topic-close", ".el-dialog__close", ".el-dialog__headerbtn",
  "[aria-label*='关闭']", "[title*='关闭']", "[class*='close']",
].join(",");

const closeSized = (el: HTMLElement): boolean => {
  const rect = el.getBoundingClientRect();
  return rect.width >= 8 && rect.width <= 420 && rect.height >= 8 && rect.height <= 100
    && getComputedStyle(el).pointerEvents !== "none";
};

const modalOf = (dialog: HTMLElement): HTMLElement | null => {
  const rect = dialog.getBoundingClientRect();
  let node = dialog.parentElement;
  for (let i = 0; node && node !== dialog.ownerDocument.body && i < 8; i++, node = node.parentElement) {
    const r = node.getBoundingClientRect();
    if (r.width > rect.width + 40 && r.height > rect.height + 40
      && r.width < window.innerWidth * 0.98 && r.height < window.innerHeight * 0.98) return node;
  }
  return null;
};

/** 新版 AI 随堂练习的 X 可能没有 class/文字；用弹题弹窗右上角小元素兜底。 */
const findCornerClose = (dialog: HTMLElement): HTMLElement | null => {
  const modal = modalOf(dialog);
  if (!modal) return null;
  const box = modal.getBoundingClientRect();
  const candidates = [...modal.querySelectorAll<HTMLElement>("*")]
    .filter((el) => {
      const r = el.getBoundingClientRect();
      return visible(el) && r.width > 0 && r.width <= 56 && r.height > 0 && r.height <= 56
        && r.right > box.right - 90 && r.top < box.top + 90
        && !/AI随堂练习|正确答案|提交作答|已提交|回答正确|回答错误/.test(textOf(el));
    });
  return candidates
    .map((el) => {
      const r = el.getBoundingClientRect();
      return { el, d: (r.right - box.right) ** 2 + (r.top - box.top) ** 2 };
    })
    .sort((a, b) => a.d - b.d)[0]?.el || null;
};

/** 从弹题根节点向上逐层找关闭控件；AI 小智的按钮常在题目内容根节点的兄弟/父节点里。 */
export const findClose = (dialog: HTMLElement): HTMLElement | null => {
  const doc = dialog.ownerDocument;
  const scopes: HTMLElement[] = [];
  let node: HTMLElement | null = dialog;
  while (node && node !== doc.body) {
    scopes.push(node);
    node = node.parentElement;
  }
  if (doc.body) scopes.push(doc.body);

  const center = (): { x: number; y: number } => {
    const rect = dialog.getBoundingClientRect();
    return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
  };
  const pickNearest = (items: HTMLElement[]): HTMLElement | null => {
    if (!items.length) return null;
    const target = center();
    return items
      .map((el) => {
        const rect = el.getBoundingClientRect();
        const dx = rect.left + rect.width / 2 - target.x;
        const dy = rect.top + rect.height / 2 - target.y;
        return { el, d: dx * dx + dy * dy };
      })
      .sort((a, b) => a.d - b.d)[0].el;
  };

  for (const scope of scopes) {
    const explicit = [...scope.querySelectorAll<HTMLElement>(CLOSE_SELECTOR)]
      .filter((el) => visible(el) && closeSized(el));
    if (explicit.length) return pickNearest(explicit);

    const textMatches = [...scope.querySelectorAll<HTMLElement>(
      "button, [role='button'], a, .btn, .topic-btn, div, span",
    )]
      .filter((el) => visible(el) && closeSized(el) && CLOSE_TEXT.test(textOf(el)));
    // 去掉包含同名子节点的外层容器，避免点到整块弹题。
    const leaves = textMatches.filter((el) => !textMatches.some((other) => other !== el && el.contains(other)));
    if (leaves.length) return pickNearest(leaves);
  }
  return findCornerClose(dialog);
};
