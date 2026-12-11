# 建设与图谱生产工作流

版本：P1-A-1。状态：PROPOSED。职责和布局见 [系统概览](00-system-overview.md)，门禁条件见 [质量规范](02-quality-gates-and-scoring.md)。

运行状态名称和当前合法边以提示词第 7.5 节（历史设计基线）为基线。本文件解释架构、责任和需要在 P2 澄清的缺口，不在 P1 创建第二份机器迁移表。

## 1. 两条工作流与授权域

| 工作流 | 触发 | 状态载体 | 确认点 | 完成代表什么 |
|---|---|---|---|---|
| Skills 工程建设 | 首次建设、升级、维护 | `docs/DEVELOPMENT-STATE.json` | 架构 A、协议 B | 工程当前阶段产物完成；不等于某个图谱已发布 |
| 图谱生产 | 某次学习需求、已发布图谱更新 | 每个 Release Cycle 的 `workflow-state.json` | 需求 G1、范围变更、具体发布降级 | 该周期的内容和页面达到策略要求 |

```mermaid
flowchart LR
  P0[P0 环境审计] --> P1[P1 架构方案]
  P1 --> A{检查点 A}
  A -->|确认架构| P2[P2 核心协议与最小 Schema]
  A -->|调整| P1
  P2 --> B{检查点 B}
  B -->|确认协议| P3[P3 Lite MVP]
  B -->|调整| P2
  P3 -->|MVP 通过且范围确认| P4[P4 Standard]
  P4 -->|按需确认| P5[P5 Deep 增强]
```

未确认 A 时停在 P1；未确认 B 时不生成依赖该协议的正式实现。支持当前交互时记录 `PENDING_CONFIRMATION`，不能把正常等待写成已批准；仅无法等待用户时按提示词第 0.4 节写 `BLOCKED_WAITING_USER`。P0–P5 和检查点状态不进入图谱运行状态。

## 2. 图谱核心生产流程

```mermaid
flowchart TD
  I[Intake：需求摘要与成本] --> U{用户确认 / G1}
  U -->|确认且契约有效| Init[初始化项目与周期]
  Init --> R1[Researcher：探索性研究]
  R1 --> V1[Verifier：原始来源复访 / G2-R1]
  V1 -->|资料不足| R1
  V1 -->|通过| Arch[Architect：结构、粒度、DAG、范围映射]
  Arch --> AR[架构基线审查]
  AR -->|结构修订| Arch
  AR -->|范围实质改变| U
  AR -->|批准| R2[Researcher：架构驱动补研]
  R2 --> V2[Verifier：新增或修改命题 / G2-R2]
  V2 -->|补研| R2
  V2 -->|两轮验证通过| Author[Author：Markdown 与 Claim 对齐]
  Author --> Machine[结构、范围、节点与 Claim 机器检查]
  Machine --> Review[独立 Reviewer：评分与覆盖审计]
  Review -->|需修订| Fix[按责任修复；新哈希重新检查/评审]
  Fix --> Author
  Review --> Gate3{G3}
  Gate3 -->|当前版本满足要求| Notify[通知用户 Markdown 已通过]
  Notify --> Build[Builder：由批准字节构建 HTML]
  Build --> Validate[Web Validator：覆盖、导出、安全与浏览器]
  Validate --> Gate4{G4}
  Gate4 -->|全部满足| Done[COMPLETED]
  Gate4 -->|明确接受具体降级| Degraded[COMPLETED_WITH_DEGRADATION]
```

图为职责流，不是额外允许的状态迁移。任何跳转仍须 `update_state.py` 接受当前状态、目标状态、证据和门禁。图中修复节点同时涵盖按下节责任路由的上游修复，不能把证据或架构问题交给 Author 猜补。

## 3. 运行阶段与责任交接

| 提示词中的状态段 | 执行与权威输入 | 允许推进的依据 | 失败处理 |
|---|---|---|---|
| `DRAFT_INTAKE` → `AWAITING_CONFIRMATION` → `REQUIREMENT_CONFIRMED` | Intake 汇总需求与策略建议 | 真实用户确认及 G1 契约检查 | 缺关键输入停留/阻塞；不能把工程 A 当作需求确认 |
| `PROJECT_INITIALIZED` | 主控调用初始化入口 | 项目路径、首周期、初始状态和 manifest 建立 | 重复初始化、冲突路径、覆盖旧周期时拒绝 |
| `RESEARCH_PHASE1` → `EVIDENCE_PHASE1` | Researcher → Verifier | G2-R1：来源复访、版本与支持性检查 | 回第一轮研究或 BLOCKED |
| `ARCHITECTURE_DESIGN` → `ARCHITECTURE_REVIEW` | Architect，主控组织审查 | 结构检查、范围映射及架构基线记录；必要时独立 Architecture Review | 结构退 Architect；范围改变走需求重新确认 |
| `RESEARCH_PHASE2` → `EVIDENCE_PHASE2` | 架构驱动 Researcher → Verifier | G2-R2；两轮验证合计满足 G2 | 补研/需求重确认/阻塞；架构回退缺口见第 6 节 |
| `AUTHORING` → `REVIEWING` | Author → 机器检查 → 独立 Reviewer | 节点/Claim/范围一致，允许输入包和真实评审结果 | 文本退 Author；结构退 Architect；事实退 Researcher/Verifier |
| `MARKDOWN_APPROVED` → `HTML_BUILDING` | 主控通知后交 Builder | 当前输入仍绑定 G3 批准哈希 | 过期批准、缺报告或哈希变化阻断构建 |
| `HTML_VALIDATING` → 完成状态 | Web Validator → 主控 | G4 结果与必要的用户降级确认 | 页面错误回 Builder；正文错误使相应批准失效并回上游 |
| `CHANGE_TRIAGE` / `AWAITING_REQUIREMENT_RECONFIRMATION` | 主控、Intake、对应内容角色 | 变更影响分析与真实新需求确认 | 保留旧周期，不能借旧报告批准新哈希 |

G1 前的摘要与确认记录保存在任务草稿上下文，不创建正式图谱项目。初始化时导入真实已发生的 Intake 记录并校验前置条件；不能伪造确认事件。草稿持久化和初始迁移导入的精确合同由 P2 确认。

角色交接必须携带当前项目/周期、任务目标、允许输入路径与哈希、预期产物、适用门禁、责任角色及失败去向。这里只确认交接内容类别，字段和序列化结构待 B。

## 4. 失败、变更与恢复

| 问题 | 责任处理 | 对批准的影响 |
|---|---|---|
| 无法访问原始来源、版本不符、关键命题无支持 | Verifier 记录实际状态，Researcher 补充；必要时形成研究缺口 | 未满足核心证据要求不得通过 G2；用户坚持无证据结论时 BLOCKED |
| 架构节点缺失、粒度错误或依赖成环 | Architect 修订结构 | 重新检查结构与受影响范围，触发对应内容和评审失效 |
| 必含范围延期、移除或改为缺口 | Intake 提交需求变更并等待用户确认 | 不能仅由 scope-disposition 记录掩盖原需求未覆盖 |
| Markdown 与结构/Claim 不一致、正文质量缺陷 | Author 修复；实际命题变化重新交 Verifier | 新 Markdown 哈希重新机器检查和独立评分，旧报告不能沿用 |
| 评审缺 P0/P1 Closure Audit、身份不独立或输入哈希过期 | 主控拒绝登记/拒绝通过；重新组织合格评审 | 不能进入 MARKDOWN_APPROVED |
| HTML 缺内容、注入风险、下载字节变化 | Builder 修复派生物，Validator 重验 | 保持 G4 未通过；若改动源内容则 G3 也须重新满足 |

暂停与阻塞各自保存 `previous_state`、`resume_state`；技术/证据/质量阻塞另记 `blocked_from_state` 与原因。恢复先验证文件、策略和门禁是否仍有效，再校验恢复目标是否合法；缺历史字段或凭对话猜测时拒绝恢复。`BLOCKED_WAITING_USER` 在图谱中只用于需求或需求变更等待，不能用于建设 A/B。

执行次数和停滞条件从质量策略读取；达到上限或连续无改善时停止无效循环并说明阻塞。恢复和修复不能改变评分阈值来消除失败。

完成周期保持只读。新请求先作影响分析，新周期保留稳定 ID 和父周期关联，重新登记变化证据与内容；不覆盖已发布周期。跨周期的逻辑迁移需要 P2 明确记录位置，见第 6 节。

## 5. MVP 脚本与受控写入边界

入口名单采用提示词第 12.0 节的十个 MVP 脚本。以下为职责分配提案，不是已实现命令；具体参数、子命令、输入字段和跨文件写入策略交 B 确认。

| 入口 | MVP 职责 | 主要调用者与检验点 |
|---|---|---|
| `contract_validator.py` | 校验实际用到的 JSON 契约 | 所有受控入口；拒绝缺字段、错误类型、非法枚举 |
| `init_project.py` | G1 后创建项目/新周期并登记初始策略、状态、manifest | 主控；拒绝路径逃逸、冲突或旧周期覆盖 |
| `update_state.py` | 唯一运行状态更新入口；MVP 同时承接串行产物/已校验评审登记与 manifest 更新 | 主控；只接受合法事件与目标，写入前验证哈希和门禁 |
| `validate_architecture.py` | 节点、父子关系、引用、范围映射与 DAG | Architect/主控；重复 ID、悬空、自依赖、环均失败 |
| `validate_map.py` | 确定语法的 Front Matter、节点元数据、节点集和必需结构 | Author/主控；结构集须匹配批准架构 |
| `validate_claims.py` | Claim 块、Registry、Node/Evidence 引用、核心状态及最终成员对应 | Author/Verifier/主控；拒绝缺失、重复、文本不一致和未验证核心命题 |
| `check_gate.py` | 组合 G1–G4 检查及有效性判定；MVP 容纳证据覆盖、范围处置与评审合同检查 | 主控/Builder；不接受 Agent 自报 PASS 替代实际检查 |
| `build_html.py` | 重验 G3 后安全构建、嵌入原始字节和记录输入绑定 | Builder；未批准哈希必须失败 |
| `verify_render.py` | 对照结构/Markdown 检查 DOM 节点、边、Claim、正文覆盖和 H01–H11 标记 | Validator；不以 Builder 自报哈希代替解析 |
| `verify_export.py` | 还原嵌入字节，与源 Markdown 比较长度、BOM、换行、末尾换行和 SHA-256 | Validator；任何字节差异均失败 |

运行入口共享必要的验证/原子写入函数，减少复制，不生成通用存储接口。每次受控写入先验证输入与允许路径，再同目录临时写入和原子替换；MVP 限单写者。多个文件不自动获得事务性：中断时按登记版本检测不一致并阻止推进，P2 明确提交顺序和恢复规则。

Intake 可准备未冻结草案；初始化之后的 `workflow-state.json`、`manifest.json`、冻结策略和已接纳评审只能走受控入口。Reviewer 只写请求指定的独立输出，不直接改共享状态。MVP 不支持已冻结策略原地修改；如确需修改，先取得用户确认，创建新版本/周期并重新评估门禁。

P4 可把成熟职责提取成 `update_manifest.py`、`validate_evidence.py`、`validate_scope_disposition.py`、`create_review_package.py`、`record_review_result.py` 和 `validate_skill_sync.py`。暂不独立建入口不等于省略它们保障的必要条件；MVP 的评审包按请求组装、校验后冻结哈希，并如实记录隔离能力。

## 6. 留给 P2/B 的明确合同问题

| ID | 规范缺口或待细化点 | 推荐处理与边界 |
|---|---|---|
| S01 | 第 3.5 节要求第二轮研究可反馈 Architect，但第 7.5 表未直接给出 R2 研究/验证回架构设计的边 | B 方案中显式提出 `RESEARCH_PHASE2`、`EVIDENCE_PHASE2` 到 `ARCHITECTURE_DESIGN` 的受控补边及失效条件；未获 B 批准前按现表进入 BLOCKED，不擅加合法边 |
| S02 | 完成周期不能覆盖，但表含 COMPLETED → CHANGE_TRIAGE | 将它解释为项目级新请求到新周期的逻辑交接，保留旧周期文件不变；P2 明确草稿、初始化和新周期历史的记录规则 |
| S03 | MVP 入口较少，仍须受控登记评审、manifest 和范围/证据检查 | P2 定义已有入口内的最小职责和校验顺序，不借脚本数量裁剪核心质量 |
| S04 | 跨文件原子替换不等于整体事务 | 明确单写者提交、完整性复核和中断恢复；不增加未经验证的事务保证 |

上述内容是架构已识别的问题和推荐方向，不代表提前批准数据协议、改变状态定义或豁免门禁。

## 7. 阶段成果复用协议

主控在启动、阶段切换、中断恢复、修订、重建及新周期之前运行 `scripts/check_gate.py --plan-reuse`。四个阶段及其可指定角色如下。

| 阶段 | `--rerun` 可选值 | 复用时核查的批准 |
| --- | --- | --- |
| G1 需求 | `G1`、`intake` | 已确认的需求载荷与质量策略哈希 |
| G2 研究与架构 | `G2`、`research`、`verify-evidence`、`architecture` | 两轮验证、批准架构、范围处置与核心 Claims |
| G3 内容生产与评审 | `G3`、`author`、`review` | 批准 Markdown、实际独立评审、覆盖与缺陷关闭 |
| G4 构建与发布 | `G4`、`build-html`、`validate-html` | 正式 HTML、源字节、实际浏览器及导出验收 |

### 任务策略和记录

- `AUTO_REUSE` 是缺省策略，直接复用仍有效的历史批准。一次性 `FORCE_RERUN` 可重复写 `--rerun` 指定多个范围，`FULL_REBUILD` 从 Intake 和真实需求确认开始。工作阶段内的同名角色仍独立加载。
- 守卫与安全要求优先。已确认策略可选 `stage_reuse`，其 `strategy` 为三种策略之一，`FORCE_RERUN` 另带 `rerun` 数组。任务层的用户要求优先，`--strategy AUTO_REUSE` 可覆盖质量策略中的默认重跑。再次运行新的任务时重新选策略。
- `--baseline` 可与当前 `--cycle` 同时使用，比较同一项目的新旧输入。`--invalid-evidence` 接收已知撤销或不再适用的证据 ID，显示受影响 Claim 和节点。新发现的内容、安全等缺陷可用 `--invalidated G2|G3|G4` 及 `--directive` 记录。没有给定失效信息时，主控仍须核实材料是否适用于需求的版本和时间范围。此命令不访问来源，也没有通用的来源有效期。
- 输出分开记录 `REUSABLE / PARTIALLY_REUSABLE / INVALIDATED / NOT_AVAILABLE` 与 `REUSE / PARTIAL_RERUN / FORCE_RERUN / EXECUTE`。强制重跑仍有效历史成果时，保留历史有效性。`wait_for` 列出上游待执行项，完成后才继续依赖它的步骤。
- 决策沿用 `script_result`。用唯一文件名保存，可在活动周期内通过 `update_state.py register` 登记为 `OTHER`，完成周期将记录保存在周期之外。新守卫通过时在现有事件 `input_hashes` 中记录输入指纹。旧事件须能用清单和当前门禁还原，必要时核对已批准评审包的逐文件绑定。
- 用 `--after-plan <文件>` 保留本次任务的策略和初始指纹，`--executed <角色>=<周期相对证据路径>` 仅登记本次实际运行。登记项须来自对应角色，文件哈希与登记一致、时间晚于任务起点。评审另需新请求和匹配的接纳记录。执行可能已结束但尚待批准，依赖方仍须等门禁。历史报告记录为 `REUSED`，本次真实执行才记 `EXECUTED` 或 `REEXECUTED`。

### 调度与跨周期

- “需求保持不变，重新搜索资料”路由 `--rerun research`，随后真实运行 Evidence Verifier。“保留研究，重新设计架构”路由 `--rerun architecture`。结构和证据仍经 G2。“保留 Markdown，重新评审”路由 `--rerun review`，给 Reviewer 当前原文和新冻结包，按当前 Profile 接纳。不向评审员提供旧分数作为工作输入。
- “保留 Markdown，重新构建 HTML”路由 `--rerun build-html`，运行 Builder 及 Validator。“只重新验收 HTML”路由 `--rerun validate-html`，使用现有正式页，生成新的验证证据。正文变动以新字节重新检查 G3，证据与架构可按实际影响复用。上游动作结束后比较新旧指纹，完全一致且批准仍适用的下游可继续复用。
- 已完成或合法路径无法回到指定阶段时，新开子周期。保留需求时复用真正覆盖本次请求的确认；需求或策略变更时取得新的 G1。使用 `init_project.py --parent-cycle` 建立实际关联。
- 对同项目且需求与策略逐字节相同的活动子周期，可在 `PROJECT_INITIALIZED` 调用 `update_state.py reuse-artifacts --from-cycle <父周期> --through G2|G3 --directive <引用>`。使用原有注册事务承接批准输入，登记父周期及哈希。`--through G2 --keep map` 用于重评，`--through G3 --keep html` 用于重验。初始空账本允许替换，业务成果和历史周期受原有写入保护。
- 继承后仍逐个经过合法边及原本守卫。阶段名在状态历史中表示当前检查点，迁移理由及 `01-research/stage-reuse-source.json` 表示相关角色成果来源。G3 复用时回读父周期批准和独立评审，再核对当前精确输入。创建当前正文评审请求后使用本周期接纳。子周期的 G4 使用当前正式页及实际验收记录。
- 如原件及验收条件完全一致且本次允许复用，`--through G4` 承接已完成且无降级父周期的正式页、验证报告和浏览器证据。保留原验收时间和证据字节，只调整子周期路径和来源字段，由当前 G4 重验。仅重验时使用 `--through G3 --keep html`。即使旧验收证据已经过期，只要正式页仍与已批准的 G3 和 sidecar 哈希绑定，就能沿用页面字节并生成新的实际验收证据。子周期重评后如果通过 G3 且所有输入字节一致，同两种承接方式也可以在 `MARKDOWN_APPROVED` 或 `HTML_BUILDING` 仅承接网页成果。
- 同字节 Deep 审批以只读来源引用复用，包括仍绑定原计划的分片批准。变更终稿、分片计划、架构审查或策略后，按 Deep 既有全局约束重新冻结和评审。跨变化计划的分片批准自动迁移目前未实现。
