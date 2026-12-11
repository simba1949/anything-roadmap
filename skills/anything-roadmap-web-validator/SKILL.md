---
name: anything-roadmap-web-validator
description: 独立验收 learning-map.html：逐项记录 H01–H11 的 PASS/FAIL/NOT_EXECUTED/NOT_APPLICABLE，核验节点/边/Claim/正文覆盖、依赖路径、响应式断点、原文导出字节一致与安全约束，并如实记录浏览器执行证据；当 G4 之前需要页面验收、或页面改动后需要复验时使用；不修正文、不把静态标记当作交互通过、不隐瞒未执行的检查。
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
2. H06/H07/H10 需要真实浏览器交互与断点观察；没有浏览器证据时必须保留该限制，不得声称已验证。浏览器证据必须是绑定当前页面的 JSON：含 `checked_at`、`html_sha256` 等于当前 HTML 哈希、`features` 只含合法取值、H10 判 PASS 还需 `viewports` 覆盖 1440x900 / 1024x768 / 390x844；旧页面或空对象不得复用。证据文件要通过 `--browser-evidence` 交给 `verify_render`，其指针会写入 `render-verification.json` 的 `browser_evidence_file`，G4 会回读核对——只改报告里的 `features` 不放行。
3. **工作台中的批准正文必须真的可见。** 进入工作台后在浏览器检查全部正文容器的可达性。静态检查把 `hidden`、内联 `display:none`/`visibility:hidden` 及 `<template>` 内容排除在覆盖外，按真实嵌套层级判断，错误时报告 `RENDER_NODE_HIDDEN` 或 `RENDER_NODE_BODY_MISSING`。
4. H11 实际下载须与 `learning-map.md` 的大小、SHA-256、BOM、换行风格、末尾换行一致。需求启用的派生下载另按合同核对全量 ID、文件名、ZIP 实际解压结构、正文范围及验证状态。缺项判 FAIL。
5. 依赖图必须与批准结构一致；学习路径若因成环无法生成，判 FAIL 并要求说明，而不是接受空路径。
6. 验收对象是发布版本根目录的 `<案例名称>系统化学习图谱.html`（sidecar 仍在 `06-web/`，记录同一文件的相对路径与真实 SHA-256）。新版正式文件缺失时验收必须失败；历史冻结周期使用旧布局（项目根 `learning-map.html` 或 `06-web/learning-map.html`）时按兼容回退验收，并在结论中注明 `G4_LEGACY_HTML_LOCATION` 的适用范围；不得为了让验收通过而把页面复制回旧位置。
7. 安全项：无远程资源、无事件属性、无 `javascript:` 链接、无未消毒 `innerHTML`、原始 Markdown 不能逃出数据载体；发现即 FAIL。
8. 页面必须由当前 G3 的正文构建；sidecar 的 `review_status` 不是 `G3_PASS` 时不得判 G4 通过。
9. 不修改页面或用「已知问题」掩盖失败；降级必须由用户对具体缺项明确接受。Deep 周期须确认 G3 已按精确有理数与 8 步清单全部通过后再验 G4，独立大图谱性能测量与正式发布证据分开记录（见 `docs/specs/09-deep-sharded-review.md`）。
10. 按 [学习图谱页面设计](../anything-roadmap/docs/specs/10-learning-map-page-design.md) 复核工作台行为：未点击时默认且仅显示领域全景（不纵向堆叠或下拉露出学习内容与学习路径），点击左侧一级入口、模块、主题或直属知识点后右侧只切换一个面板，学习路径没有下拉子菜单；切回一级视图时清除原模块选中与展开态，在子节点或一级视图点选模块时首次点击即展示该模块正文。模块、主题、知识点以及合同允许的顶层节点都必须来自批准数据并可从导航、路径、搜索或深链接到达，详情关闭后焦点回到触发控件，本地“已学”标记没有被当作掌握、Claim 验证或 G4 证据。缺少真实浏览器交互时保留 `NOT_EXECUTED`。

## 工作流

遵循[阶段成果复用协议](../anything-roadmap/docs/specs/01-workflow-and-state-machine.md#7-阶段成果复用协议)。重验正式页时独立执行浏览器、覆盖和下载检查，登记新的实际证据与当前 HTML 哈希。引用历史验证时记录为复用。

1. `python scripts/verify_render.py --cycle <cycle> [--browser-evidence <file>]`，复核其输出。
2. `python scripts/verify_export.py --cycle <cycle>`，确认字节级一致。
3. 在三档视口（1440×900 / 1024×768 / 390×844）执行 [浏览器回归](../anything-roadmap/docs/specs/10-learning-map-page-design.md#7-构建与验收)。在 `temp/` 下的隔离副本运行 [导航浏览器回归](../anything-roadmap/docs/specs/10-learning-map-page-design.md#导航浏览器回归)（所有临时文件与证据统一放 `temp/`，禁止创建 `tmp/`），逐项确认默认深色主题与明暗切换、首页平衡构图、工作台贴底页脚、默认仅显示无空位领域全景网格、右侧单面板、学习路径无下拉子菜单、模块与直属子节点切换、切回一级视图清除模块选中与展开态、详情、搜索与 H11 实际下载。将浏览器执行结果绑定正式页的 `html_sha256`，未实测的项记为 `NOT_EXECUTED`。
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
