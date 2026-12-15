# 受控写入、状态与最小平台接口

版本：ACTIVE（正式基线）。状态枚举和迁移以 [workflow-transitions.json](../../shared/contracts/workflow-transitions.json) 为唯一配置；图谱状态采用 [workflow-state.schema.json](../../shared/schemas/workflow-state.schema.json)。

## 1. 状态迁移与 S01

迁移表保留合同定义的 23 个运行状态。所有未列出的普通边拒绝；守卫失败、旧哈希或未完成门禁均不能推进。PAUSED/BLOCKED 使用记录的动态恢复目标，不能任意恢复到某个看起来合理的阶段。

S01 回退边 `RESEARCH_PHASE2 -> ARCHITECTURE_DESIGN` 与 `EVIDENCE_PHASE2 -> ARCHITECTURE_DESIGN` 已在 `workflow-transitions.json`（`status: ACTIVE`）正式激活。执行回退须具备明确的架构反馈记录，登记受影响节点与原因，并按 `invalidations` 使架构批准、G2-R2、G3、G4 失效后重新审查结构与受影响证据。

workflow 的 `previous_state`、`resume_state` 进入 PAUSED/BLOCKED 时均非 null，并绑定进入前的状态；BLOCKED 还记录 blocked_from_state 与原因。恢复必须核对事件连续、原始入边合法、目标一致、当前产物和门禁仍有效；缺历史则拒绝恢复。恢复到 PAUSED、BLOCKED 或终态不合法。

## 2. 完成周期与 S02

周期内 COMPLETED、COMPLETED_WITH_DEGRADATION、CANCELLED 均没有后续可写边。跨周期修订通过 `cross_cycle_transitions` 启动新请求上下文，不重写旧 `workflow-state.json`。

新请求草稿位于正式周期外，记录父周期和影响分析。用户确认新/复用的需求后，初始化新周期并导入真实确认历史；旧需求确认只有在明确覆盖本次新请求、载荷和策略均一致时才能复用，不能自动沿用。旧周期字节、评审和 manifest 保持不变，索引登记新的周期关系。

同一项目的活动子周期可经 `update_state.py reuse-artifacts` 承接父周期的精确 G2/G3 输入。承接动作通过现有事务登记，G3 引用父周期实际已批准的评审。任务内执行策略和证据见[阶段成果复用协议](01-workflow-and-state-machine.md#7-阶段成果复用协议)。

## 3. 核心生产入口的最小操作与 S03

以下为已激活的生产入口命令合同。位置参数均显式指向项目/周期（`--cycle` 或 `--project` / `--release-version`）；不以当前目录猜测对象。

| 入口与操作 | 关键输入 | 输出/写入责任 |
|---|---|---|
| contract_validator：validate | Schema 名称、输入 JSON | common script_result；只读 |
| init_project：init / new-cycle | 用户指定路径、已确认需求/策略、真实草稿历史、可选父周期 | 新项目/索引/周期/初始 manifest/workflow；拒绝覆盖 |
| update_state：transition | 周期、事件、目标、当前版本绑定及门禁证据 | 唯一运行状态提交，校验迁移/守卫 |
| update_state：register / prepare-review / accept-review | 产物绑定，或专属请求/包/报告 | 校验后登记 manifest 和请求/评审，不让 Reviewer 改共享文件 |
| update_state：recover | 周期、待提交事务、实际文件 | 只按已保存候选恢复一致状态；不猜测、不重新生成确认 |
| validate_architecture / validate_map / validate_claims | 对应正本及其引用文件 | common script_result；拒绝图/节点/正文/Claim 错配 |
| check_gate：G1 / G2-R1 / G2-R2 / G2 / G3 / G4 | 周期/草稿、项目策略、当前绑定和允许的报告 | 门禁结果及逐项条件；覆盖证据、范围、评审合同等必要职责 |
| build_html | 周期、批准 Markdown 和结构、策略 | 重验 G3 后生成派生物，不推进共享状态 |
| verify_render / verify_export | HTML、批准 Markdown、结构和策略 | 覆盖/字节校验结果；不修改正文 |

精确 CLI flag 名称以各脚本 `--help` 为准，不得削弱前置条件。机器外层返回 common `script_result`，业务细节放 `data`；错误应定位文件、字段、Node/Claim 或失败条件。冻结策略不支持原地更新，变更必须重新确认并生成新版本/周期。

## 4. 单写者提交与 S04

系统使用进程级单写者约束与 OS 文件锁（`09-deep-sharded-review.md`）。更新顺序：取得独占写入标记；验证旧状态/manifest 字节哈希；保存待提交记录；原子替换已验证产物；写新 manifest；最后写 workflow-state，记录该 `manifest_sha256` 和同一 `transaction_id`；完成后才清理待提交记录和写入标记。

manifest 记录内容、策略、请求、报告和派生产物，不收录自己和 workflow-state，避免控制文件互相哈希。workflow-state 绑定 manifest 的实际字节。不同文件的 os.replace 不构成整体原子事务，不能承诺断电或并发恢复安全。

中断后如果 manifest 与 workflow 绑定不符，禁止继续业务迁移。恢复入口依据待提交记录、旧版本和候选文件核对已完成步骤；只有候选完整且条件仍有效才向前完成提交。缺少记录、哈希冲突或写入者身份不明时阻塞并请求人工处置，不删除未知进程的锁、不编造中间事件。

单写者提交器与中断恢复已由 `update_state.py` 实现并持续通过故障注入测试，验证不一致检测与恢复不能绕过过期门禁或覆盖终态周期。

## 5. 评审包与最小平台接口

prepare-review 在新 request-id 下从允许清单复制所需版本并冻结字节哈希。盲评包只含需求、策略、批准架构、最终正文、必要 Evidence/Claims/范围与当前请求；不含 Author 过程、前轮分数或其他 Reviewer 报告。Closure Audit 使用独立请求，可读指定缺陷、新旧文件、diff 和修复证据，但不评分。检查不只靠文件名，必须核对来源类别、白名单和全部实际包成员。

accept-review 检查请求 ID、Profile、节点覆盖、输入哈希、当前版本、评分/Closure 条件和实际独立性，不仅检查 JSON 是否合法。Schema 允许表达失败和降级状态，不代表它们满足 G3。

平台接口只定义真正需要的三个能力：发现/加载指定仓库 Skill、运行请求专属的独立评审上下文、打开页面并记录浏览器结果。每次返回 VERIFIED/UNVERIFIED/UNSUPPORTED/UNKNOWN、实际证据引用和限制；独立评审另外返回独立性、运行证明和隔离三个维度。没有 API 时返回真实状态，不创建虚假 run ID；不为了适配先做通用插件框架。

宿主实际隔离与可用能力以当次运行的实测证据为准，不凭抽象接口声明替代实测记录。
