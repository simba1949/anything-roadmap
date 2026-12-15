# 核心数据合同与文件协议

版本：ACTIVE（schema_version 1.0）。Schema 位于 [shared/schemas](../../shared/schemas/)，采用 JSON Schema Draft 2020-12，通过本地 Registry 解析 `$ref`，不联网获取 Schema。

## 1. 合同边界与权威顺序

Schema 负责类型、必填字段、枚举、数值包络、格式、重复数组成员和条件字段；跨文件引用、按 ID 唯一、评分求和、哈希、合法迁移及权限由 `scripts/contract_validator.py` 与 `scripts/check_gate.py` 等生产校验器执行。Schema 中 `x-semantic-checks` 指向本文件第 4 节；它是检查清单，普通 Schema 引擎不会自动执行这些附加检查。

修改已批准合同必须评估向后兼容性，不能静默改变已冻结历史周期的校验结论。

## 2. 文件生产者与消费者

以下路径相对某个 Release Cycle。已确认的需求、策略和内容只有对应正本；临时草稿、解析投影和报告不是新的正本。

| 文件 | 位置 | 事实生产者 | 主要消费者 | 受控写入 |
|---|---|---|---|---|
| requirements.json | `00-requirements/` | Intake 整理，用户确认 | 全角色及门禁 | 初始化时登记；范围变更走新确认 |
| quality-policy.json | 周期根 | Intake 建议，用户确认 | 所有门禁、评审、构建和验收 | 初始化冻结，MVP 不原地修改 |
| 研究资料 | `01-research/` | Researcher | Verifier、Architect、Author | 登记来源路径与字节哈希 |
| evidence-ledger.json | `02-evidence/` | Researcher 填来源；Verifier 填验证结论 | Architect、Author、Reviewer、门禁 | 串行交接，验证字段不可由 Author 改写 |
| claims-registry.json | `02-evidence/` | 研究候选；Author 对齐最终正文；Verifier 验新/变命题 | Author、Reviewer、校验器 | 文本变化重新验证 |
| research-gap-register.json | `02-evidence/` | Researcher/Verifier | Architect、Intake、Reviewer | 未验证候选退出最终 Registry |
| scope-disposition.json | `03-architecture/` | Architect 映射，Intake 取得变更确认 | Author、Reviewer、门禁 | 延期/移除/缺口须绑定确认 |
| learning-architecture.json | `03-architecture/` | Architect | Author、Reviewer、Builder、校验器 | 批准绑定哈希，改动失效下游批准 |
| learning-map.md | `04-learning-map/` | Author | Reviewer、Builder、Validator | 正文唯一正本 |
| 请求、包与评审报告 | `05-review/<request-id>/` | 主控准备请求；Reviewer 只写指定输出 | 主控、门禁；Closure Audit 读取明确允许的修复材料 | 接纳登记前核验输入、身份和版本 |
| 正式 HTML 与构建 Sidecar | 发布版本根 `<案例名称>系统化学习图谱.html`（正式交付）及 `06-web/learning-map.metadata.json`（元数据，可保留原始副本） | Builder | Validator、用户 | 只派生 G3 批准的正文 |
| 验收结果 | `07-validation/` | Web Validator | 主控、用户 | 不覆盖旧请求的记录 |
| workflow-state.json / manifest.json | 周期根 | 运行受控入口 | 主控及恢复过程 | 唯一写入者、原子替换、提交协议 |

`project.json` 和 `releases/index.json` 的小型定义放在 common Schema 的 `project` / `cycle_index`，供初始化使用。终态周期只读；活动索引可以登记新周期，不重写旧周期的状态或产物。

## 3. Schema 清单、ID 与路径

| Schema | 约束对象与关键字段 |
|---|---|
| requirements | 对象、学习者、目标、必含范围、版本/日期、语言、投入、规模、执行模式、确认 |
| quality-policy | 第 6.0 节要求的质量参数；核心验证率固定 1.0，档位与 Review Profile 条件匹配 |
| learning-architecture | requirements 哈希、结构版本、稳定节点与引用 |
| learning-map | 从 Markdown 解析的 Front Matter、节点、Claim 块和源文件绑定；不保存第二份正文 |
| evidence-ledger | 原始来源、版本、访问与内容哈希、验证状态、独立来源组 |
| claims-registry | 纯文本命题、Node/Evidence、验证模式与复访记录；VERIFIED 的附加字段必需 |
| research-gap-register | 未解决候选、原因、范围、节点、来源与处置关系 |
| scope-disposition | 必含项的覆盖或批准处置；覆盖须有节点，非覆盖变更须有确认 |
| workflow-state | 运行状态、前态、恢复态、历史、最后事件、事务与 manifest 绑定 |
| development-state | P0–P5、A/B、真实授权、产物与恢复入口；拒绝运行状态字段 |
| manifest | 周期相对路径、实际字节、SHA-256、生产角色和事务版本 |
| review-request | 请求类型、Profile、分配节点、允许输入、禁止类别和当前输入绑定（含 Deep `review_scope`/`shard_id`/`shard_plan_sha256` 条件分支） |
| review-report | 评审维度、Finding、覆盖、证明等级、校准、仲裁和 Closure Audit 条件（含 Deep `scope_scores`/`scope_score`/`integration_checks`/`package_payload_sha256`） |
| acceptance | 评审接纳记录：`request_id`、`decision`、`report_sha256`、`verdict`、`scores_total`、`input_hashes` 与 Deep 事务绑定字段 |
| deep-shard-plan | Deep v1.5 分片计划：3–8 分片、`knowledge_point_count`（仅知识点）、整数权重比、`global_review`、6 项 `input_hashes`、`g1_binding`、`approval_hashes` 与 `aggregation` |
| deep-final-text-freeze | Deep 终稿冻结记录：`learning_map_sha256`、`learning_map_bytes`、`frozen_at`、`frozen_by`、`status=FROZEN` |
| learning-map-metadata | HTML 构建 sidecar：`release_cycle_id`、需求/架构/正文/HTML 哈希与字节、`html_path`、`html_location`、`raw_html_*`、`review_status` 与构建绑定 |
| render-verification | HTML 渲染验收报告：`html_sha256`、H01–H11 状态、`text_coverage`、`markdown_render_counts`、`csp_contract`、注入违规项与浏览器证据绑定 |
| export-verification | Markdown 原文导出校验报告：`source_sha256`/`exported_sha256`、字节数、BOM、换行、末尾换行与 `derived_exports` 核验结果 |
| degradation-confirmation | 周期降级用户确认记录：`decision`、`confirmed_by`、`html_sha256` 与明确接受的降级功能集合 |
| common | 被上述合同实际引用的字段、Node、确认、交接、结果包络、项目/索引、有理数对象及待提交记录定义 |

业务 ID 只含字母、数字、点、下划线、连字符；标题变化不更换身份。Node ID 的具体层级样式不强制固定课程模板。对象数组的 ID 唯一性必须另查，`uniqueItems` 只能检测完整数组项重复。

机器文件为 UTF-8 JSON/JSONL，新文件无 BOM；严格解析应拒绝重复键、NaN/Infinity 和错误类型。路径使用 `/`、相对约定根目录，禁止绝对路径、盘符、反斜杠和 `.`/`..` 段；运行时还须检查解析后的绝对路径和链接目标，Schema 不证明符号链接安全。

Schema `$id` 使用 `urn:anything-roadmap:schema:<name>:1.0`，所有 `$ref` 从本地已登记集合解析。合同中字符串 `schema_version=1.0` 与文档提案编号不同。实例用 `scope_tier=Lite`，Markdown Front Matter 采用 `scope_level=lite`，通过明确的小写转换对应，不能生成两套独立规模配置。

## 4. 跨文件不变量与执行责任

| ID | 必须检查 | 承担入口 |
|---|---|---|
| C01_CONFIRMATION_HASH | 确认绑定需求载荷与策略；范围/降级确认绑定具体内容；不伪造消息或批准 | init_project / check_gate |
| C02_SCOPE_IDS | Scope ID 唯一、已知、必含项有合法映射或处置 | validate_architecture / check_gate |
| C03_POLICY_VALUES | 权重总和、分档连续、参数边界、档位/风险与已授权策略一致 | contract_validator / check_gate |
| C04_NODE_GRAPH | Node ID、父子双向对应、引用存在、类型层级、依赖和层级无环、先修与大纲逐级提升顺序一致（禁止 `C04_PREREQUISITE_ORDER_REVERSED` 与 `C04_MODULE_ORDER_REVERSED`） | validate_architecture |
| C05_MAP_ALIGNMENT | 解析节点与批准结构一致，Front Matter 绑定当前需求和结构 | validate_map |
| C06_CLAIM_ALIGNMENT | Registry/正文/节点集合和文本对应，每条恰好一次，无孤立项 | validate_claims |
| C07_HASH_BINDINGS | 实际文件字节、长度、需求/结构/策略/正文哈希与所需版本一致 | 所有受控入口、verify_export |
| C08_EVIDENCE_SUPPORT | 核心逐条 VERIFIED、复访来源对应、来源存在与支持结论、抽样及冲突处置 | Verifier + validate_claims / check_gate |
| C09_FIXTURE_BOUNDARY | 合同夹具不得冒充真实授权、联网验证或正式评审；生产中拒绝 FIXTURE 记录 | init_project / check_gate |
| C10_SCOPE_DISPOSITION | 必含项不得被无授权延期、删除或改为缺口；处置不替代证据 | check_gate |
| C11_STATE_HISTORY | 事件连续、最后状态一致、迁移/守卫合法、暂停阻塞恢复字段真实可用 | update_state |
| C12_CHECKPOINT_AUTHORIZATION | 建设 A/B 与图谱 G1 分离，确认有来源和范围，历史不可冒充新授权 | 建设入口，与运行入口分开 |
| C13_CONTROLLED_WRITES | 单写者、提交一致、无受控文件哈希环，终态不可覆盖 | init_project / update_state |
| C14_REVIEW_PACKAGE | 请求输入白名单、实际包路径与哈希、禁止输入、请求/报告关联 | check_gate / update_state |
| C15_REVIEW_SCORE | 维度在批准权重内，总分准确，Profile 和有效轮次/分差仲裁合法 | check_gate |
| C16_REVIEW_COVERAGE | 分配节点与覆盖一致，逐节点检查未登记核心声明 | Reviewer + check_gate |
| C17_REVIEW_INDEPENDENCE | 真独立上下文、证明和隔离分开记录；P0/P1 独立关闭；不让 Author 自评 | 主控组织，独立 Reviewer，check_gate |
| C18_DEEP_SHARD_PLAN | Deep 唯一规范 `SHARD_PLAN` 覆盖全架构节点、`n_i` 仅计知识点、整数权重严格相等、不可变包与提交链一致（见 [Deep 分片评审规范](09-deep-sharded-review.md)） | contract_validator / update_state / check_gate |
| C19_DEEP_G1_BINDING | Deep `g1_binding` 与周期根 `quality-policy.json` 原始字节、D18/D19 开关及 `requirements.json` 确认记录一致 | contract_validator / check_gate |

确定性检查覆盖本表全部家族的正反合同回归；现实来源支持、隐含声明、身份/隔离真实性仍需语义或宿主证据。

## 5. 确认、哈希与最小交接

需求确认使用 `confirmation`：类型 USER/FIXTURE、决定、真实操作者、原文、时间、来源及所批准输入的哈希。需求载荷哈希按去掉根 `confirmation` 后的 JSON，`ensure_ascii=False`、`sort_keys=True`、分隔符 `,`/`:`、UTF-8 计算；所有其他文件绑定采用原始字节 SHA-256。这个特定载荷哈希避免确认字段自引用，不能替代正式 requirements 文件字节哈希。

G1 确认必须同时绑定当时需求载荷和质量策略字节；实质变更要求新确认。候选草稿位于任务临时区，确认后 `init_project` 导入真实发生的历史到首个正式周期，不能提前创建项目或补造消息。模板中的 FIXTURE 确认只用于合同检查。

跨角色交接使用 common 的 `handoff`：项目/周期/任务 ID、发送/接收 Skill、目标、实际输入路径和哈希、预期输出、适用门禁与失败责任。接收方先检查绑定，再使用材料；不通过共享对话记忆隐式交接。所有脚本结果使用 common `script_result` 的六个必需字段，必要业务数据放 `data`；退出码 0/1/2/3 分别表示通过、检查失败、输入/参数错误、环境缺失。

## 6. 参考、模板与标准引用

质量参数的机器模板包括 [quality-policy.lite.json](../../shared/templates/quality-policy.lite.json)、[quality-policy.standard.json](../../shared/templates/quality-policy.standard.json) 与 [quality-policy.deep.json](../../shared/templates/quality-policy.deep.json)。模板不是已确认项目策略；Intake 对真实需求调整并取得确认后复制到周期根目录 `quality-policy.json`，冻结其字节哈希。`allowed_degradations` 初始为空，表示没有默认批准；需要该能力时在 G1 确认可允许项，G4 仍须针对实际未完成项明确接受。已冻结策略不在 G4 临时改值来放行。

JSON Schema 条件语义和本地引用方式参考 [JSON Schema 官方文档](https://json-schema.org/understanding-json-schema/reference/conditionals) 与 [jsonschema 4.25.0 官方引用文档](https://python-jsonschema.readthedocs.io/en/v4.25.0/referencing/)。

## 评审校准合同

校准策略 2.0 规则以 [质量规范 · 校准策略 2.0](02-quality-gates-and-scoring.md#校准策略-20) 为权威依据。数据字段合同要求如下：

- 新策略使用 `calibration_policy`（`OPTIONAL` / `BEST_EFFORT` / `REQUIRED`），禁止混入旧 `calibration_required_by_tier`。
- 盲审请求、报告与接纳记录的 `calibration` 对象保存 `minimum_level`、`evidence_level`、`policy`、`model`、`status`、`reason`、`limitations`、`calibration_set_version` 和 `evidence_ref`；缺证时后两项为 `null`。
- `accept-review` 只登记报告绑定，G3 按证据等级回查宿主记录或验签，重算后决定正式资格。
