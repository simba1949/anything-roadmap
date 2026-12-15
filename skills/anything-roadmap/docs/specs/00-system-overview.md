# 系统架构与 MVP 范围

版本：ACTIVE（正式基线）。本文件负责产品边界、职责、目录、规范索引和系统范围。

## 规范索引

| 规范文档 | 职责范围 |
| --- | --- |
| [00-system-overview.md](00-system-overview.md) | 系统架构、九角色职责、目录布局与规范总览 |
| [01-workflow-and-state-machine.md](01-workflow-and-state-machine.md) | 图谱生产工作流、运行状态机、脚本入口与阶段成果复用 |
| [02-quality-gates-and-scoring.md](02-quality-gates-and-scoring.md) | G1–G4 质量门禁、九维评分权重、独立评审与校准策略 2.0 |
| [03-data-contracts-and-file-protocols.md](03-data-contracts-and-file-protocols.md) | JSON Schema 清单、跨文件不变量 C01–C19 与交接协议 |
| [04-research-evidence-and-claims.md](04-research-evidence-and-claims.md) | 研究资料、原始来源复访、Claim 对齐与抽样边界 |
| [05-learning-map-schema.md](05-learning-map-schema.md) | `learning-map.md` Front Matter、节点围栏与 Claim 块语法 |
| [06-security-and-platform-adapters.md](06-security-and-platform-adapters.md) | 状态迁移守卫、单写者提交恢复、评审包与宿主能力接口 |
| [07-html-build-and-export.md](07-html-build-and-export.md) | H01–H11 功能合同、发布目录约束、派生导出与安全规范 |
| [08-testing-and-acceptance.md](08-testing-and-acceptance.md) | 确定性回归测试集、独立复验协议与交付报告要求 |
| [09-deep-sharded-review.md](09-deep-sharded-review.md) | Deep 分片双盲评审、精确有理数聚合、OS 锁与双恢复状态机 |
| [10-learning-map-page-design.md](10-learning-map-page-design.md) | 离线工作台信息架构、交互可达性、响应式设计与浏览器回归 |

## 1. 产品边界

系统接受领域、主题或知识点，以及学习者背景、目标、范围、版本、深度和时间约束，生产可追溯的学习图谱。交付包括 `learning-map.md`、由它构建的发布版本根目录 `<案例名称>系统化学习图谱.html` 和必要的研究、证据、架构、评审与验收记录。Sidecar 仅保存来源、评审和哈希上下文。

建设工作流负责开发九个 Skills 及工具；图谱生产工作流负责每次用户学习需求。使用图谱生产功能时不重新执行工程审计。静态图谱负责提供可核查的学习目标、诊断/练习任务、评分依据、补救路由与来源证据；个人浏览器「已学」标记仅作本地记录，不构成掌握评价、Claim 验证或 G4 通过，初期不建设服务端教学运行时、个人掌握数据库、账号系统或云平台。

MVP 的目标是支持一个小范围、低风险图谱的完整生产，并通过固定离线示例验证工具闭环。固定材料验证与真实联网研究、真实独立评审分别报告；夹具报告不能充当真实评审通过证明。

## 2. 三层职责与依赖

```mermaid
flowchart TB
  User[用户需求与确认] --> Product[产品层：九个独立 Skill]
  Product --> Quality[质量层：契约、证据、门禁、评审、版本绑定]
  Quality --> Platform[平台层：文件、脚本、Skill 发现与可用工具]
  Platform --> Artifacts[Markdown、HTML 与可追溯记录]
```

| 层 | 负责什么 | 主要边界 | 验证方式 |
|---|---|---|---|
| 产品层 | 理解需求、研究、验证、架构、编写、评审、构建、验收和编排 | Skill 输出不能自行构成门禁通过或宿主能力证明 | 角色交接演练、输入输出与责任检查 |
| 质量层 | JSON/Markdown 契约、节点/Claim/范围关系、门禁、评审绑定、原子登记与哈希 | 确定性脚本不判断知识语义正确性或 Reviewer 是否诚实 | 正反合同测试与独立语义评审分开执行 |
| 平台层 | 调用当前宿主已有的文件、执行、发现、搜索和评审上下文能力 | 只有实测或官方文档确认的范围才记录为已验证；隔离另验 | Skill 实际加载、运行记录、隔离与浏览器实测 |

依赖保持单向：产品角色使用质量检查和宿主工具；平台适配不决定研究结论或质量阈值。MVP 使用现有 Python、文件系统和单写者串行登记，不引入数据库或并发协调层。

## 3. 九个独立 Skill 的职责矩阵

九个文件保留独立入口，同一执行者可以串行加载生产角色；证据验证和评分的独立性仍按质量规范单独满足。

| Skill | 输入与前置条件 | 主要输出与事实责任 | 禁止越权 | 交给谁 |
|---|---|---|---|---|
| `anything-roadmap` | 用户任务、当前周期状态、已登记产物、门禁结果 | 唯一编排；调用受控入口初始化、登记产物/评审、迁移状态；处理回退、恢复与通知 | 不代替 Reviewer 评分，不手改受控运行文件，不绕过门禁 | 按状态分派其他八个角色 |
| `anything-roadmap-intake` | 用户输入、背景、目标和约束 | 需求摘要、规模/保证等级建议、成本估计、真实确认记录及需求/策略初始草案 | 确认前不启动正式研究，不自行删必含范围 | 主控执行 G1 与初始化 |
| `anything-roadmap-evidence-researcher` | 已确认需求；第二轮还需批准架构和缺口 | 研究资料、原始来源记录、候选命题、研究缺口；按成熟体系、横向、纵向、前沿、批判、溯源组织研究 | 不把搜索片段当验证，不改架构，不伪造证据状态 | Verifier；结构问题反馈 Architect |
| `anything-roadmap-evidence-verifier` | 原始来源、待验证命题、目标版本和范围 | 独立复访记录、Evidence/Claim 验证结论、冲突说明与两轮验证报告 | 不只检查摘要，不写正文，不把无法访问标为 VERIFIED | 主控判断 G2；缺口退 Researcher |
| `anything-roadmap-architect` | 确认需求、已核查研究及范围约束 | `learning-architecture.json`、节点/依赖/范围映射、架构审查输入和反馈处置 | 不写完整知识正文，不改用户范围，不批准自己未验证的事实 | 主控组织架构基线审查，再交 Researcher/Author |
| `anything-roadmap-map-author` | 批准架构、已验证证据与 Claim、合法范围处置 | `learning-map.md`、正文 Claim 与 Registry 的文本/成员对齐、修复记录 | 不改架构、质量阈值或验证结论，不评分、不自关 P0/P1 | 主控机器检查与 Reviewer |
| `anything-roadmap-map-reviewer` | 请求专属、绑定哈希的允许输入；明确 Review Profile | 评分理由、Finding、逐节点 Claim Coverage Audit；独立请求下执行 Architecture Review 或 Closure Audit | 不改正文；盲评不读 Author 过程和其他评分；Closure Audit 不评分、不计盲评轮次 | 主控登记，按责任回退或判断 G3 |
| `anything-roadmap-web-builder` | 当前哈希已通过 G3 的 Markdown、批准结构及构建配置 | 派生 HTML、适用 Sidecar、构建绑定与导出原始字节 | 不改变知识正文，不从 DOM 反写 Markdown，不跳过 G3 | Web Validator |
| `anything-roadmap-web-validator` | 正式 HTML、原始 Markdown、批准结构和验收策略 | `07-validation/render-verification.json`、`export-verification.json`、浏览器执行证据与用户验收摘要 | 不直接修正文，不把静态标记当交互通过，不隐瞒未执行项 | 主控判断 G4 与最终交付 |

角色责任是业务约束，尚不构成宿主级访问控制。不同角色共用文件时按字段职责顺序交接，单写者登记，不让多个角色并发改权威文件；字段归属与登记规则由 [数据合同规范](03-data-contracts-and-file-protocols.md) 固化。

## 4. 单一事实来源与写入责任

| 数据对象 | 权威产物 | 内容责任与受控登记 |
|---|---|---|
| 用户需求 | `requirements.json` | Intake 整理；真实用户确认后由初始化/受控登记入口保存 |
| 质量参数 | `quality-policy.json` | Intake 提议，用户确认后冻结；主控不能为通过门禁改值 |
| 批准结构 | `learning-architecture.json` | Architect 负责结构；审查结果与哈希绑定 |
| 学习正文 | `learning-map.md` | Author 唯一内容作者；Builder/Reviewer 不修改 |
| 来源与验证 | `evidence-ledger.json` | Researcher 负责来源事实，Verifier 负责验证结论；字段交接避免覆盖 |
| 正文可验证命题 | `claims-registry.json` | 候选阶段可登记研究命题；Author 对齐最终正文，Verifier 对新/变命题重新验证；G3 前移走未进入正文的候选 |
| 缺口 | `research-gap-register.json` | Researcher/Verifier 记录；未验证候选不能伪装为正文确定事实 |
| 用户必含范围处置 | `scope-disposition.json` | Architect 映射节点；延期、移除、披露缺口由 Intake 取得重新确认；不能替代有效证据 |
| 图谱运行与产物版本 | 每周期 `workflow-state.json`、`manifest.json` | 只由运行受控入口更新；主控是唯一协调者 |
| 页面及元数据 | 发布版本根目录 `<案例名称>系统化学习图谱.html`、周期内 `06-web/learning-map.metadata.json` | Builder 派生，Validator 复核；不是正文正本；版本根正式页面是唯一交付位置，sidecar 绑定其相对路径与 SHA-256 |
| 工程设计决策 | `docs/design-log/DESIGN-LOG-0.0.1.md` | 仅记录工程建设与设计决策，不写入图谱周期状态 |

Claim 正文是最终断言，Registry 用于索引和验证。两者文本必须按批准的规范对齐；不是让 Registry 成为另一套独立可编辑正文。架构调整、Claim 变化和正文修复均需重新计算受影响版本与门禁。

## 5. 源码、文档与项目实例布局

路径均相对仓库根目录。

| 位置 | 职责 | 说明 |
|---|---|---|
| `docs/design-log/` | 工程设计决策与变更理由 | 仅记录仓库级设计演进，不写入图谱周期状态 |
| `skills/<skill>/SKILL.md` | 九个 Skill 的唯一源码与安装来源（主 Skill 为 `skills/anything-roadmap/`） | 唯一维护来源；不维护第二份副本 |
| 各 Skill 下必要的 `references/` | 该角色专有细节 | 实际需要才创建，共享规则引用 `docs/specs/` |
| `skills/anything-roadmap/shared/schemas/`、`shared/templates/` | 运行需要的 Schema 和默认策略模板 | 由本地 Registry 离线解析 |
| `skills/anything-roadmap/shared/runtime/` | 共享校验、原子写入、哈希、Markdown 解析与 HTML 渲染函数 | 供入口脚本统一调用 |
| `skills/anything-roadmap/scripts/` | 运行时校验、状态迁移、HTML 构建与验收脚本入口 | 随 `anything-roadmap` 一并分发，路径由 `validate_skill_dist.py` 显式清单校验 |
| `<项目>/.agents/skills/` | 安装到目标项目后的宿主布局（由 `npx skills add` 写入） | 安装产物，不是本仓库的源码 |
| `tests/` | 常驻确定性回归测试集 | 覆盖 Schema、状态恢复、校准、HTML 渲染与分发构建校验 |
| `examples/<档位>/<案例目录>/` | 仓库内正式交付案例目录 | Lite、Standard、Deep 各案例独立管理发布版本 |
| 用户指定的仓库外 `<project-slug>/releases/<cycle>/` | 每个真实图谱项目及独立 Release Cycle | G1 确认后初始化；已完成周期不可覆盖 |

仓库根 `skills/` 是九个 Skill 的唯一源码与安装来源：它符合 [Agent Skills 规范](https://agentskills.io/) 与 [skills.sh](https://www.skills.sh/) 的目录约定，`npx skills add <仓库快照>` 可以只复制这九个 Skill；它们运行所需的 `scripts/`、`shared/`、`docs/specs/` 一起放在 `skills/anything-roadmap/` 目录内，因此安装副本自带工具链。`.agents/skills/` 仅在安装到目标项目后作为宿主布局存在。

发布时须使用完整 `skills/` 分发树作为加载单元；单独复制一个 Skill 目录不会带走共享合同和工具。官方说明不能代替新文件实际加载验收。

## 6. 档位与能力矩阵

| 能力 | Lite | Standard | Deep |
|---|---|---|---|
| 九个 Skill、G1、结构/Claim/范围一致性 | 全部保留 | 保留 | 保留 |
| 研究与来源核查 | 小范围研究；两轮验证；核心证据标准不降 | 六方向完整覆盖、更强证据审计 | 分片研究与跨领域整合 |
| Markdown 评审 | `LITE_SINGLE_REVIEW`；独立评分与 P0/P1 Closure Audit | `STANDARD_DUAL_REVIEW` 与分差仲裁 | `DEEP_SHARDED_DUAL_REVIEW` 与全局集成 |
| 页面 | 轻量、离线、完整内容；搜索/导航/依赖文本/原文导出；H01–H11 逐项登记 | 完整 H01–H11 功能和更强覆盖检查 | 大图谱性能及浏览器自动化 |
| 平台保证 | 记录真实独立性、运行证明和隔离等级；不足时阻止相应发布 | 按平台能力增强 | 高保证项目需要宿主证明/强制隔离或认可的外部独立审查 |
| 工程增强 | 单写者；基本原子写入和 SHA-256 | 按需审计、离线打包 | 分片、OS 稳定写锁、双恢复状态机与精确有理数门禁（见 [Deep 分片评审规范](09-deep-sharded-review.md)） |

Lite 是轻量档位，不是对复杂领域强制裁剪。完整领域、高风险或跨版本复杂任务若超过当前能力，应说明限制并提议缩小范围或提升档位；须经用户确认，不能把大任务直接宣称为 Lite 已覆盖。

脚本入口的职责归属在 [流程规范第 5 节](01-workflow-and-state-machine.md#5-核心脚本与受控写入边界)。独立评审、证据真实性、P0/P1 修复、内容覆盖、安全与字节导出均由对应门禁与脚本强校验，不因流程简化而省略。

## 7. 验收边界

正式图谱生产要求完成需求确认、研究资料、两轮证据处理、批准架构、Markdown、机器校验、独立评审、G3、HTML、覆盖与导出校验、G4 及最终报告。可重复的确定性夹具负责验证工具链；真实独立评审负责语义判断，二者分别保留结果。

发布须同时满足质量规范和所选保证等级。没有可核查的独立 Reviewer 时，可验证确定性工具闭环，但独立评审和正式发布保持未完成；不能把同一 Author 切换身份当作独立评分。没有浏览器时按质量规范请求本次发布的具体降级确认。
