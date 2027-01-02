# Fuck 头歌 · 头歌 + 智慧树学习工具箱

一个只在本机运行的 **Edge 学习辅助扩展 + 头歌答题脚本**。扩展现在按站点隔离：头歌页面加载头歌模块，智慧树视频页加载智慧树模块，互不 import、互不共享 UI。

| 组件 | 形态 | 作用 |
|---|---|---|
| **Fuck头歌** | Edge / Chromium 浏览器扩展（MV3，TypeScript + esbuild） | 头歌：粘贴/复制、自动下一关、编辑器美化、壁纸；智慧树：1.25x、自动连播、课中弹题（使用 `debugger` 真实点击） |
| **头歌答题脚本** | Python 半自动答题器（只用标准库 CDP） | 按「标准答案档案」自动填答案、点评测；接口优先读取进度，失败回退 DOM；支持代码题/选择题/填空题、多账号档案槽 |

脚本还提供 DeepSeek AI 自动补空答案（run --ai，直接写档案并评测）、Textual TUI、本地只读状态面板、popup 状态/日志。

仅供学习交流，**请遵守[非商业许可](LICENSE)**。使用本工具产生的一切后果由使用者自负。

---

## 技术栈

| 部分 | 语言 / 工具 | 说明 |
|---|---|---|
| 头歌答题脚本 | **Python 3**（标准库） | 直接用 CDP 连调试端口 |
| Fuck头歌 | **TypeScript 5** + esbuild + Vitest | MV3 浏览器扩展；`dist/` 是构建产物，不入库 |
| 站点隔离 | 独立 content/popup/service worker | `sites/educoder` 与 `sites/zhihuishu` 业务代码不互相引用 |
| 答案档案 | TOML / JSON | 按课程存放标准答案、选题答案与运行状态 |
| 文档 | Markdown / 纯文本 | 使用教程、实现档案、更新记录 |

---

## 目录结构

```
.
├── Fuck头歌/          # 扩展源码（TypeScript + esbuild）与构建脚本
│   ├── src/          # 源码：content / features / shared / ui / popup / options / api
│   ├── tests/unit/   # Vitest 单测
│   ├── build.mjs     # 构建脚本（输出 dist/，不入库）
│   └── dist/         # 构建产物（Edge 加载这个文件夹）
├── 头歌答题脚本/       # Python 自动答题器
│   ├── 答题.py         # CLI 入口（browser / harvest / run）
│   ├── eduauto/       # 逻辑模块：后端接口 / 配置 / 浏览器 / 关卡 / 编辑器 / 答案 / 流程
│   ├── cdp.py         # 零依赖 CDP 客户端（默认后端）
│   ├── config.toml    # 配置
│   ├── answers.toml   # 标准答案档案（章节顺序 + 每关答案）
│   ├── 使用教程.txt    # 面向使用者的终端教程
│   ├── 脚本详细.md     # 开发者文档
│   └── 更新记录.md     # 改动日志
└── 项目详细/           # 扩展开发者文档（项目详解 + 更新记录）
```

## 快速开始

### 一、浏览器扩展（Fuck头歌）

1. 构建（需要 Node.js ≥ 20）：`cd Fuck头歌 && npm ci && npm run build`，产物在 `Fuck头歌/dist/`；
   也可以直接下载 **Releases** 里的 `FuckTouge-v2.8.15.zip`（已构建好，解压即用）。
2. Edge → 扩展 → 管理扩展 → 打开「开发人员选项」→「加载解压缩的扩展」→ 选择 `Fuck头歌/dist` 文件夹
   （用 zip 的话，选择解压后的 `Fuck头歌` 文件夹）；
3. 打开头歌页面刷新即生效。

> 2.8.15 是正式版：头歌答题页开启自定义壁纸/半透明面板时，填空题输入框、Ant/Element 输入框与代码块也跟随面板透明度，不再一块块实色；智慧树部分保持 v2.8.14 的自动重播与弹题修复。需要 Edge 的 `debugger` 权限，详见下方权限说明。

头歌功能：解除粘贴/复制限制、拦截头歌往剪贴板写空格、答对自动点「下一关/最后一关/完成」、Catppuccin / GitHub 高对比主题、Maple Mono 字体、光标动画、页面皮肤（选择题等无编辑器页面也保持深色）、多壁纸与 GPU 过渡、Material You 动态配色、popup 脚本状态/日志。

### 智慧树基础版

1. 在 Edge 打开智慧树**视频学习页**（`studyvideoh5` / `studywisdomh5` 等）；
2. 点扩展图标，popup 会自动切换为「Fuck 智慧树」；
3. 启用自动化，选择「正确作答」或「快速作答」；AI 助教小智弹题的「关闭」按钮也能识别；
4. 1.25x、自动下一集、流畅画质默认可开关；自动下一集下可再开「观看已完成课程」，全部看完后继续重播补时长；
5. popup 显示今日本地观看计时（页面可见 + 视频实际推进才累计，1.25x 不加成）；平台真正的「学习时长」以次日成绩分析为准，见下方 25 分钟说明；
6. 每次切下一集随机等待 1.031–2.5 秒；播放中偶尔随机暂停约 3 秒，模仿人工动作；
7. 播放中偶尔在当前视频区域内模拟一次 `mousemove`，保持页面有活动迹象；
8. `debugger` 只在真实点击发生时短暂 attach，约 1.5 秒后自动 detach，尽量避免调试条长期停留；
9. 检测到安全验证会停手等待人工。

**关于 25 分钟**：这是课程「学习习惯」里的单日规则，不是平台统一送分。官方导学写的是“单日视频教程学习时长达到 25 分钟获得当日学习习惯分数”，只算观看教程视频，不含见面课/章测试；部分官方导学明确“重复观看已学视频的时长不记有效学习时长”，拖拽进度条也不计，数据次日上午更新。所以“观看已完成课程”只能算本地计时/保活，不能保证增加平台有效时长；请以课程成绩分析里的学习习惯天数为准。

**限制**：只处理视频页课中弹题，不进入考试/作业；单/多选弹题按“先选一个 → 平台回显正确答案 → 再改选”的流程处理；速度/清晰度优先走播放器原生菜单，菜单不可用时保持原速并提示，不再直接改 `video.playbackRate` 造成 UI 不一致。`debugger` 调试条是 Edge 的安全提示；现在只在真实点击时短暂出现（约 1.5 秒后自动 detach），关闭「启动自动化」会立即消失。真实页面首次使用建议先用一节小课验证。

### 权限与源码

- 项目源码公开（PolyForm Noncommercial 1.0.0），源码可审计；
- `debugger` 权限只用于用户启用智慧树自动化后，在 `*.zhihuishu.com` 视频页发送浏览器认可的鼠标事件，避免被智慧树判定为“异常脚本”；
- 不读取/上传账号、题库、页面内容；停止或离开视频页立即 detach；
- Chrome/Edge 要求 `debugger` 必须在安装时声明（不能做成可选权限），因此所有用户都会看到权限提示；代码中只 attach 智慧树视频页。

### 二、自动答题脚本

```bash
# 可选 Textual TUI 控制台
uv run --with textual python 头歌答题脚本/tui.py

# 传统 CLI
cd 头歌答题脚本
python3 答题.py browser 1          # 启动/切换到 1 号档案（按自己的槽位改）
python3 答题.py cd                 # 列出课程和序号
python3 答题.py cd 1               # 进入课程（也可写课程名片段）
python3 答题.py harvest            # 只处理当前课程：补骨架/采集答案
# 课程答案在 answers/<课程名>-<课程码>.toml，第一次 cd 自动创建
python3 答题.py run -y             # 只处理当前课程：自动跳过已满分关卡
python3 答题.py run -y -b 1 2 3    # 用当前课程，依次在 1/2/3 号槽位跑同一门课
# 章节参数直接跟在命令后，如：run -y 五 七 / harvest 八
```

更多命令与场景（采集已完成答案、多账号档案槽、失败续跑等）见
`头歌答题脚本/使用教程.txt`；实现原理与平台踩坑见 `头歌答题脚本/脚本详细.md`。

## 文档

- 扩展实现档案：[项目详细/项目详解.md](项目详细/项目详解.md)
- 脚本实现档案：[头歌答题脚本/脚本详细.md](头歌答题脚本/脚本详细.md)
- 脚本使用教程：[头歌答题脚本/使用教程.txt](头歌答题脚本/使用教程.txt)
- 更新记录：[项目详细/更新记录.md](项目详细/更新记录.md)、[头歌答题脚本/更新记录.md](头歌答题脚本/更新记录.md)

## 维护者与贡献者

<table>
  <tr>
    <td align="center" width="140">
      <a href="https://github.com/Wu-u-u"><img src="https://avatars.githubusercontent.com/u/245545308?v=4" width="64" alt="Wu-u-u" /><br /><b>Wu-u-u</b></a><br /><sub>项目作者与维护者 / 需求与测试</sub>
    </td>
    <td align="center" width="140">
      <a href="https://github.com/deepseek-ai"><img src="https://avatars.githubusercontent.com/u/148330874?v=4" width="64" alt="DeepSeek" /><br /><b>DeepSeek</b></a><br /><sub>AI 结对开发 / 编码与文档</sub>
    </td>
    <td align="center" width="140">
      <a href="https://openai.com/codex/"><img src="https://github.com/openai.png" width="64" alt="OpenAI Codex" /><br /><b>OpenAI Codex</b></a><br /><sub>AI 维护助手 / 代码审阅与文档</sub>
    </td>
  </tr>
</table>

## 免责声明

- 本项目仅用于学习交流，**请遵守[非商业许可](LICENSE)**；
- 不提供绕过考试监考等功能；请遵守学校与平台的相关规定；
- 平台改版可能导致功能失效，欢迎 Issue 反馈。

## License

自本次许可变更起，项目自有代码采用 [PolyForm Noncommercial 1.0.0](LICENSE)。此前按 MIT 发布的版本仍适用原许可。再分发时须附许可全文或[官方链接](https://polyformproject.org/licenses/noncommercial/1.0.0)，并保留所有 `Required Notice:` 声明。

`Fuck头歌/src/assets/fonts/` 下的 Maple Mono 字体遵循其自身 OFL 协议（构建后位于 `dist/fonts/LICENSE.txt`）。
