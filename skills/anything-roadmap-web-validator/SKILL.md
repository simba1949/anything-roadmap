---
name: anything-roadmap-web-validator
description: 独立验收正式学习图谱 HTML（<案例名称>系统化学习图谱.html）：逐项记录 H01–H11 的 PASS/FAIL/NOT_EXECUTED/NOT_APPLICABLE，核验节点/边/Claim/正文覆盖、依赖路径、响应式断点、原文导出字节一致与安全约束，并如实记录浏览器执行证据；当 G4 之前需要页面验收、或页面改动后需要复验时使用；不修正文、不把静态标记当作交互通过、不隐瞒未执行的检查。
---

# Anything Roadmap · Web Validator

## 何时使用

- G4 之前，对已构建页面做独立验收。
- 页面或正文改动后重新验收（旧报告随哈希失效）。
- 需要判断是否构成发布降级（某项未执行或缺证据）。

不适用：修改正文或页面（交给 Author / Builder）、评分（交给 Reviewer）、推进状态（交给编排角色）。

## 输入

- 发布版本根目录的 `<案例名称>系统化学习图谱.html` 与 `06-web/learning-map.metadata.json`。
- `04-learning-map/learning-map.md`（对照正文与 Claim）、`learning-architecture.json`（节点与依赖）。
- `07-validation/render-verification.json`、`export-verification.json`（构建方给出的自检结果，需复核而非照抄）。
- 浏览器执行证据（可用时）。

## 输出

- `07-validation/render-verification.json` 与 `export-verification.json` 的验收版本（含 `ok`、`html_sha256`、逐项 `features`、文本覆盖率、节点/Claim/边计数、执行方式与 `browser_verified`）。
- 面向用户的验收摘要：每项 PASS / FAIL / NOT_EXECUTED / NOT_APPLICABLE 与理由。

## 不可违背

1. 11 项功能逐项记录，不得合并、不得因标记存在就判 PASS；未实际执行的写 `NOT_EXECUTED`。
2. H06/H07/H10 须实际执行。保留 1440×900、1024×768、390×844、320×720 的 100% 字号会话以及 390×844 的 150% 字号会话。逐次验证 H11 下载字节和哈希。仅列视口名称或缺证时不得宣称通过。
3. **工作台中的批准正文必须真的可见。** 进入工作台后在浏览器检查全部正文容器的可达性。静态检查把 `hidden`、内联 `display:none`/`visibility:hidden` 及 `<template>` 内容排除在覆盖外，按真实嵌套层级判断，错误时报告 `RENDER_NODE_HIDDEN` 或 `RENDER_NODE_BODY_MISSING`。
4. H11 实际下载须与 `learning-map.md` 的大小、SHA-256、BOM、换行风格、末尾换行一致。需求启用的派生下载另按合同核对全量 ID、文件名、ZIP 实际解压结构、正文范围及验证状态。缺项判 FAIL。
5. 依赖图必须与批准结构一致；H08 推荐学习路径须覆盖全部节点、满足先修与父先于子约束，且模块顺序与大纲严格一致（同模块连续、禁止前后颠倒或跨模块穿插）；成环或模块乱序即判 FAIL。
6. 验收对象是发布版本根目录的 `<案例名称>系统化学习图谱.html`（sidecar 仍在 `06-web/`，记录同一文件的相对路径与真实 SHA-256）。新版正式文件缺失时验收必须失败；历史冻结周期使用旧布局（项目根 `learning-map.html` 或 `06-web/learning-map.html`）时按兼容回退验收，并在结论中注明 `G4_LEGACY_HTML_LOCATION` 的适用范围；不得为了让验收通过而把页面复制回旧位置。
7. 安全项：无远程资源、无事件属性、无 `javascript:` 链接、无未消毒 `innerHTML`、原始 Markdown 不能逃出数据载体；发现即 FAIL。
8. 页面必须由当前 G3 的正文构建；sidecar 的 `review_status` 不是 `G3_PASS` 时不得判 G4 通过。
9. 不修改页面或用「已知问题」掩盖失败；降级必须由用户对具体缺项明确接受。Deep 周期须确认 G3 已按精确有理数与 8 步清单全部通过后再验 G4，独立大图谱性能测量与正式发布证据分开记录（见 `docs/specs/09-deep-sharded-review.md`）。
10. 按 [学习图谱页面设计](../anything-roadmap/docs/specs/10-learning-map-page-design.md) 复核首页、主题切换、工作台单面板路由、目录选中/展开态、节点可达性、详情焦点恢复，并确认本地「已学」标记未被当作掌握、Claim 验证或 G4 证据；缺少真实浏览器交互时保留 `NOT_EXECUTED`。

## 工作流

遵循[阶段成果复用协议](../anything-roadmap/docs/specs/01-workflow-and-state-machine.md#7-阶段成果复用协议)。重验正式页时独立执行浏览器、覆盖和下载检查，登记新的实际证据与当前 HTML 哈希。引用历史验证时记录为复用。

1. 在隔离副本上按[导航浏览器回归](../anything-roadmap/docs/specs/10-learning-map-page-design.md#导航浏览器回归)运行 `node scripts/check_navigation.mjs <正式HTML> <Chrome> <证据目录>`。保存标准输出原始 JSON、退出码、截图和实际下载。检查首页、返回、模块切换、搜索、详情、主题、滚动和下载。该步骤会启动本机 Chromium，可能触发 Windows 凭据校验（已观察到一次 4625 事件的进程为 `chrome.exe`，具体触发功能及 `--disable-features` 是否有效尚无对照证据）。须在专用测试账户或隔离测试机上运行，不得使用日常账户；条件不满足时不要运行，改按用户确认的降级处理。报告中不得写“已阻止失败登录”。
2. 活动周期将成功的 JSON 原样放入 `07-validation/browser.json`。运行 `python scripts/verify_render.py --cycle <cycle> --browser-evidence <cycle>/07-validation/browser.json`。冻结版本只在隔离副本或外部验证目录复验，不写回历史文件。
3. 运行 `python scripts/verify_export.py --cycle <cycle>`，核对 Markdown 和派生下载。正式验收读取周期内的报告，报告路径相对项目根，浏览器证据路径相对周期根。
4. 逐项填写 H01–H11 结果与证据位置；汇总未执行项与降级建议。
5. 交编排角色执行 G4：`python scripts/check_gate.py --cycle <cycle> --gate G4`。

## 交接

交给编排角色：验收报告、FAIL 项、未执行项与是否构成降级。交给 Builder：需要修复的页面缺陷（不改正文语义）。

## 参考

- `docs/specs/07-html-build-and-export.md`、`docs/specs/06-security-and-platform-adapters.md`、`docs/specs/09-deep-sharded-review.md`
- `docs/specs/10-learning-map-page-design.md`
- `shared/runtime/roadmap_html.py`（功能标记与载荷约定）

## 资源路径

本文提到的仓库级资源（`scripts/`、`shared/`、`docs/specs/`）都相对「图谱工具根」：

- 开发本仓库时：`skills/anything-roadmap/`（仓库根的 `skills/` 是九个 Skill 的唯一源码位置）。
- 用 `npx skills add` 安装后：`<项目>/.agents/skills/anything-roadmap/`。其余八个技能与它同级，因此 `../anything-roadmap/...` 也指向同一目录。

运行期产物（`requirements.json`、`03-architecture/...`、`05-review/...` 等）始终相对当前 Release Cycle 目录，与安装位置无关。
