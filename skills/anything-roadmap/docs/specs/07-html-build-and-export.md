# HTML 构建、覆盖和导出合同

版本：ACTIVE（正式基线）。功能语义及安全要求沿用 [质量规范](02-quality-gates-and-scoring.md)，页面信息架构、渐进披露、焦点恢复和导出语义见 [学习图谱页面设计](10-learning-map-page-design.md)。

## 0. H01–H11 功能合同速查

| 编号 | 功能 | 验收类型 | 关键判定 |
|---|---|---|---|
| H01 | 独立首页与进入工作台入口 | 静态 + 浏览器 | 存在独立首页与进入工作台主按钮 |
| H02 | 领域总览统计与核心指标 | 静态 + 浏览器 | 统计数字源自批准结构与正文，非硬编码 |
| H03 | 模块导航与展开切换 | 静态 + 浏览器 | 覆盖全部批准模块并可切换单面板 |
| H04 | 主题导航与层级呈现 | 静态 + 浏览器 | 覆盖全部批准主题与父子层级 |
| H05 | 知识点正文、学习结果、命题与溯源展示 | 静态 + 浏览器 | 正文覆盖率达标、无隐藏正文、Claim 完整 |
| H06 | 离线全文搜索 | 必须真实浏览器执行 | 实时过滤并高亮命中项 |
| H07 | 搜索结果定位与层级展开 | 必须真实浏览器执行 | 点击结果定位节点、展开祖先并同步 URL Hash |
| H08 | 依赖拓扑学习路径 | 静态 + 浏览器 | 单一逐级提升顺序覆盖全部节点、满足先修与父先于子约束，且模块顺序与大纲一致、同模块连续、无前后颠倒或跨模块穿插 |
| H09 | 先修与相关依赖展示 | 静态 + 浏览器 | 全部依赖边一致，成环时报错并文本替代 |
| H10 | 响应式布局与缩放无横向溢出 | 必须真实浏览器执行 | 5 组实测视口/字号无横向溢出与遮挡 |
| H11 | Markdown 原文精确字节导出 | 静态 + 浏览器 | Base64 还原下载字节与 `learning-map.md` SHA-256 一致 |

## 1. 构建绑定

构建输入是当前 G3 批准的 Markdown 原始字节、匹配的批准结构、需求和质量策略。Builder 在构建前重新校验绑定，拒绝报告过期、缺独立评审、未关闭缺陷或批准后改正文。构建记录保存全部输入及输出字节哈希，后续 G4 再核对。

项目与案例目录遵守 AGENTS.md 的发布版本布局：案例根目录下 `releases/index.json` 记录 `active_cycle_id` 与各版本条目，每次交付位于 `releases/releases-<版本号>/`，版本目录即周期目录。案例版本与 Skill 仓库分支分别管理；构建与验收入口用 `--project` + `--release-version`（或 `--cycle`）解析到同一个版本目录。

交付位置固定为**发布版本根目录**：正式文件名为 `<已确认案例名称>系统化学习图谱.html`，案例名称取冻结需求标题在首个分隔符（`（`/`(`/`：`/`:`/` - `/`—`/`｜`/`|`）之前的前缀。sidecar 仍在 `<cycle>/06-web/learning-map.metadata.json`，记录正式文件相对生成项目根的实际路径（`html_path`）、`html_location="release-root"`、字节数与 SHA-256，以及 `06-web/` 原始副本的路径、字节数与 SHA-256。构建器原子替换正式文件；`06-web/learning-map.html` 的原始副本缺失时写一份，已存在时**逐字节保留**，字节与正式文件不同则记录 `RAW_HTML_DIFFERS_FROM_FORMAL` 警告。项目根 `learning-map.html` 等旧布局页面不删除，只记录 `LEGACY_HTML_PRESERVED`。

`--html-out` 只能指向该版本的正式文件：指向子目录或其它版本时拒绝（`BUILD_HTML_OUT_SIDE_CHANNEL`），落在发布版本根之外时拒绝（`BUILD_HTML_OUTSIDE_RELEASE_ROOT`）；`--sidecar-out` 只能指向该版本的 canonical sidecar（`BUILD_SIDECAR_OUT_SIDE_CHANNEL`）。验收证据以正式文件的实际相对路径与 SHA-256 为准。

冻结保护：发布索引中状态非 `ACTIVE` 的版本、以及历史布局（项目无 `release_layout=versioned` 声明）的周期，其字节为只读证据。`build_html` 对这类周期直接 `BUILD_REFUSED` + `BUILD_HTML_CYCLE_FROZEN`，不写任何文件。`verify_render`/`verify_export` 仍可读取其正式页，但默认报告路径改为生成项目根的 `verification/<release_version 或周期名>/<report>.json`，显式 `--report` 的冻结判定以**实际写入目标所属的发布版本**为准，而不是只看输入周期的状态：发布版本布局下目标位于 `releases/` 内、且不属于当前 `ACTIVE` 版本目录时拒绝（`REPORT_PATH_FROZEN`，含用活动版本覆写已归档版本的 `07-validation` 报告、写发布索引或其它版本目录）；历史布局下目标位于生成项目根内、且不在 `<项目根>/verification/` 下时同样拒绝（含项目根 `learning-map.html`、周期目录、`06-web/` 与 `07-validation/`）。报告目标属于另一个生成项目时，冻结判定跟随目标所属项目的交付树：仅该项目根 `verification/` 下可写，写入其发布版本目录、历史交付周期或项目根 `learning-map.html` 同样拒绝（`REPORT_PATH_FROZEN`）。允许目录必须本身不是目录联接/符号链接：`<项目根>/verification/` 或其版本子目录被联接重定向进冻结树时，写入同样拒绝（`REPORT_PATH_FROZEN`）。冻结版本的默认外置报告与显式 `--report` 一样，在写入前按解析后的真实落点校验。合法目标是活动版本自己的 `<cycle>/07-validation/`、项目根 `verification/<版本或周期名>/` 以及项目外路径。活动版本的默认报告路径仍是 `<cycle>/07-validation/`。sidecar 的 `raw_html_path` 使用生成项目根相对路径，并同时记录 `raw_html_bytes` 与 `raw_html_sha256`。verify_render、verify_export 与 G4 只读取**当前版本根目录的正式 HTML**。若 sidecar 或项目声明为发布版本布局、而正式文件缺失，即使 `06-web/` 仍有原始副本，也必须失败并指出缺失的正式路径（`RENDER_HTML_MISSING` / `EXPORT_HTML_MISSING` / `G4_HTML_MISSING`）。历史冻结周期（无发布版本声明）按既有布局只读兼容：先项目根 `learning-map.html`，再 `06-web/learning-map.html`，并记录 `G4_LEGACY_HTML_LOCATION` 警告；不得为通过验收把页面复制回旧位置。发布新版本不得改写既有版本目录的交付物与冻结证据字节。

DOM 对每个节点只建一个主容器，带 data-node-id；Claim 绑定 data-claim-id 和所属节点；依赖列表记录 source/target 的有向关系。H01–H09 与 H11 的静态功能标记必须唯一；H10 由响应式媒体查询与三档浏览器证据验收，不要求伪造静态标记。任何标记存在都不能用于宣称实际交互通过。浏览器证据必须包含可解析的 ISO-8601 `checked_at`；`verify_render` 与 G4 都会拒绝缺失或无效的时间字段。

## 2. 内容与字节

verify_render 对照独立读取的 Markdown/Architecture 检查节点集合、主容器唯一、依赖边、Claim、标题和正文，文本覆盖阈值只读策略。可见文本的规范化与 Claim 文本对齐遵守不同目标，不能只比较 Builder 自报摘要。

原始 Markdown 字节以非执行数据安全嵌入，例如 Base64 数据载体；导出直接还原字节，不从 DOM 拼装，不在下载时重新格式化。verify_export 对字节数、BOM、换行、末尾换行和 SHA-256 做严格比较。Sidecar 只是上下文，不能改变正文或导出内容。

### 按需派生导出

现有图谱大纲可作为浏览辅助。MasterPath 与知识库资料由 `requirements.json` 的可选 `web_exports` 字段启用，随需求一起确认并绑定哈希。

```json
{
  "web_exports": {
    "masterpath": true,
    "knowledge_base": ["concise", "full"]
  }
}
```

- `masterpath: true` 导出全部知识点。若批准了多套课程，可改为课程对象数组，每项提供 `id`、`title`、`knowledge_point_ids`。生成模块与知识点两级标题，按批准结构保留 ID、模块归属和顺序。无模块归属的知识点进入“顶层知识点”。多套课程启用选择器，下载名带课程 ID。
- 知识库 ZIP 每个实际模块一份 Markdown，全包只有一个解压根目录。无模块归属的知识点另放一份。按现有父子关系保留主题和知识点，直属知识点无需补造主题。
- `concise` 可收录知识点内以独占一行的粗体小标题标记的“概念”“公开契约”“关键原理”“概念与规则讲解”或“概念、公开契约与关键原理”小节。用下一行同类格式的小标题、Claim 或节点边界结束切片。Author 应在正文批准前标明可导出的段落。Builder 不从未标注的正文猜测切片。
- `full` 收录批准知识点内完整的正文、Claim、代码围栏以及已归入该知识点的案例材料。保留原始来源、运行状态和练习标记。关联材料只在批准正文确实提供时收录。
- 课程引用未知知识点、请求导出却无知识点或知识点缺少可定位正文时，构建报出缺项并拒绝写交付页。浏览器下载使用生成时内嵌的确定性文件。`verify_export.py` 从同一批准输入复算派生文件，并继续单独比对 H11 原始字节。

## 3. 交互与呈现

页面是已批准 Markdown 的只读投影：总览与统计、模块/主题导航、节点详情弹框、全文搜索（含 Ctrl/Cmd+K）、依赖与学习路径、明暗主题、学习进度、统一导出弹框（原文导出与派生大纲分开）都属于展示层，不得改写正文文字、节点 ID、依赖关系、评分或任何输入哈希。学习进度与主题只存本地（localStorage），导出弹框的文件名来自全局数据且与实际下载一致；意外状态（空页、缺节点、长串溢出、弹框焦点丢失）按失败处理。窄屏（320/390）、平板与桌面、明暗主题都要可用。

## 4. 安全与浏览器

Markdown 原始 HTML 默认禁用，链接采用协议白名单，页面不加载远程 CDN，不允许未经消毒 innerHTML，脚本与示例代码分开。原始 `</script>` 不能逃出数据载体。CSP 必须按真实部署方式验证，meta CSP 不能提供 frame-ancestors 防护。

安全回归覆盖危险链接、事件属性、恶意 SVG、闭合 script 注入和远程脚本。功能和响应式验收分别报告；真实浏览器测试记录版本、操作与证据，未执行写 NOT_EXECUTED/MANUAL_REQUIRED。Deep 大图谱的性能基线须使用独立 200/250/300 节点确定性性能夹具在 Chrome Headless 三视口分别测量并绑定 SHA-256，不得将合成夹具当作真实发布证据（见 [Deep 分片评审规范](09-deep-sharded-review.md)）。

降级仅在所选策略允许且用户针对本周期实际缺项明确接受后成立；否则不写 COMPLETED_WITH_DEGRADATION。A/B 架构与合同批准不是项目发布降级批准。
