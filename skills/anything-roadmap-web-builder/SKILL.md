---
name: anything-roadmap-web-builder
description: 把 G3 通过的 learning-map.md 构建成自包含的离线知识浏览工作台与 sidecar：H01–H11、数据驱动渐进导航、搜索定位、详情焦点恢复、依赖路径、Markdown 原文内嵌导出、CSP 与注入防护；当 Markdown 已批准、需要生成或重建可在浏览器打开的页面时使用；不改正文、不从 DOM 反写内容、不跳过 G3。
---

# Anything Roadmap · Web Builder

## 何时使用

- G3 已通过，需要生成 `<案例名称>系统化学习图谱.html`（发布版本根目录）与 `06-web/learning-map.metadata.json`。
- 正文或结构更新后需要重新构建（必须重新过 G3）。
- 只为离线示例生成演示页面（`--fixture-demo`，不可发布）。

不适用：撰写或修改正文（交给 Author）、评审（交给 Reviewer）、验收与浏览器实测（交给 Validator）。

## 输入

- 当前 G3 批准的 `04-learning-map/learning-map.md` 原始字节。
- `learning-architecture.json`、`requirements.json`、`quality-policy.json`。
- 当前评审请求与报告（构建前重验绑定）。

## 输出

- `<发布版本根目录>/<案例名称>系统化学习图谱.html`：无远程资源的单文件页面，与 `06-web/` 同级；这是唯一交付位置，`06-web/` 只保留构建元数据。案例名称取冻结需求标题在首个分隔符之前的前缀（如 `HTTP 缓存机制`）。
- `06-web/learning-map.metadata.json`：需求/架构/正文/HTML 四键哈希、`html_path`/`html_location`、评审状态、节点与 Claim 数、构建时间；sidecar 记录正式文件的相对路径（`html_path`）、`html_location="release-root"`，其中的 `html_sha256`/`html_bytes` 必须是正式文件的真实字节。
- 页面含独立首页和学习工作台，默认采用深色主题并支持切换浅色主题。首页展示知识主线预览，主按钮打开工作台并默认仅显示领域全景（不纵向堆叠学习内容或学习路径）。工作台右侧一次只显示领域全景、学习路径、依赖关系或当前节点，左侧入口负责切换；「学习路径」不提供下拉展开子菜单，模块目录展开直属主题或直属知识点，切回一级视图时清除原模块选中与展开态。两种页面视图均可导出和切换主题。
- 构建记录：输入与输出的哈希绑定。

## 不可违背

1. 构建前必须重新执行 G3；报告过期、缺独立评审、存在未关闭 P0/P1、批准后正文被改，一律拒绝构建。
2. 唯一交付路径是发布版本根目录的 `<案例名称>系统化学习图谱.html`；不得写 `06-web/learning-map.html` 或项目根 `learning-map.html` 作为正式交付，也不得把页面放到版本目录之外。原子替换；构建失败不得损坏已有页面。历史冻结周期在旧布局（项目根 `learning-map.html` 或 `06-web/learning-map.html`）的页面仍可被读取（兼容回退，G4 会记 `G4_LEGACY_HTML_LOCATION` 警告），但不得为探测而改写；新版正式文件缺失时验收必须失败。
3. 页面必须满足 11 项功能合同（H01 首页、H02 总览统计、H03 模块导航、H04 主题导航、H05 知识点展示、H06 全文搜索、H07 搜索定位、H08 依赖拓扑学习路径、H09 依赖展示、H10 响应式、H11 Markdown 原文导出）。H01–H09 与 H11 保留唯一可定位标记；H10 由响应式布局和三档浏览器证据验收。标记存在不等于交互通过。
4. 每个节点一个带 `data-node-id` 的主容器；Claim 带 `data-claim-id` 与所属节点；依赖边记录 source/target。
5. Markdown 原文以非执行数据内嵌（Base64），导出直接还原字节；不得从 DOM 重新拼装、不得在下载时重格式化。
6. 安全：默认禁用原始 HTML；链接协议仅 https/http/mailto；禁止 `innerHTML` 注入、事件属性、危险 SVG、远程 CDN、`javascript:`；原始 `</script>` 不能逃出数据载体；CSP 以响应头为准，meta CSP 不能提供 `frame-ancestors`。
7. 不写 `manifest.json`、不推进 `workflow-state.json`；构建成功不等于发布。
8. 依赖图成环时报错并给出文本替代，不生成假路径。
9. 模块、主题、知识点、顶层节点、统计、阶段和案例必须从批准输入投影；不得写死领域规模、固定层级、伪造模块或补造空节点。右侧可以一次只显示当前面板，每个 `article[data-node-id]` 都必须能从左侧入口、路径、搜索或深链接到达。
10. 本地“已学”标记必须明确为个人浏览器记录，不得显示成掌握、Claim 验证或 G4 通过。详情弹框关闭后焦点返回触发控件，搜索和深链接进入时展开所属层级。
11. 仅从已确认需求的 `web_exports` 启用 MasterPath 和知识库资料。按 [导出合同](../anything-roadmap/docs/specs/07-html-build-and-export.md#按需派生导出) 从批准输入生成文件。缺少指定知识点或正文切片时报告 ID 并拒绝构建。H11 仍按原文字节合同独立校验。

## 工作流

遵循[阶段成果复用协议](../anything-roadmap/docs/specs/01-workflow-and-state-machine.md#7-阶段成果复用协议)。重建时直接使用主控交接并经 G3 重验的 Markdown。主控接受仅重验指令时，保留现有正式 HTML，由 Validator 重新执行验收。

1. 按 [学习图谱页面设计](../anything-roadmap/docs/specs/10-learning-map-page-design.md) 实现默认深色主题与浅色切换、垂直平衡首页（实体主按钮、分层统计栏与知识主线卡片）、`100dvh` 贴底工作台、无空位双列领域全景网格、右侧单内容区与统一栏宽、一级视图切换（学习路径无下拉子菜单、切回清除模块选中与展开态）、模块直属子节点切换及稳定的目录选中态。核对批准结构中的实际层级、可选视图和导出范围。
2. `python scripts/build_html.py --cycle <cycle> --request-id <id>`；被拒绝时先修门禁问题，不改构建参数绕过。
3. 构建后运行 `python scripts/verify_render.py --cycle <cycle>` 与 `python scripts/verify_export.py --cycle <cycle>`。涉及首页、主题、视图切换或目录布局时，在 `temp/` 下建立隔离副本并用 [导航浏览器回归](../anything-roadmap/docs/specs/10-learning-map-page-design.md#导航浏览器回归) 自验正式 HTML（禁止使用 `tmp/`）。
4. 覆盖阈值默认 0.98（取策略 `html_text_coverage_threshold`），缺失文本必须补齐而不是调低阈值。
5. 把页面与 sidecar 路径交给 Validator 做 H01–H11 逐项验收。

## 交接

交给 Validator：HTML、sidecar、render/export 报告、已知降级项。交给编排角色：构建哈希与 sidecar 的 `review_status`。

## 参考

- `docs/specs/07-html-build-and-export.md`
- `docs/specs/10-learning-map-page-design.md`
- `shared/runtime/roadmap_html.py`（渲染与载荷约定）

## 资源路径

本文提到的仓库级资源（`scripts/`、`shared/`、`docs/specs/`）都相对「图谱工具根」：

- 开发本仓库时：`skills/anything-roadmap/`（仓库根的 `skills/` 是九个 Skill 的唯一源码位置）。
- 用 `npx skills add` 安装后：`<项目>/.agents/skills/anything-roadmap/`。其余八个技能与它同级，因此 `../anything-roadmap/...` 也指向同一目录。

运行期产物（`requirements.json`、`03-architecture/...`、`05-review/...` 等）始终相对当前 Release Cycle 目录，与安装位置无关。
