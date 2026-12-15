---
name: anything-roadmap-map-reviewer
description: 以独立上下文对冻结的正文包做盲评或 Closure Audit：按九个维度打分、记录带等级与证据的 Finding、核验 Claim 覆盖与独立性，产出可被门禁校验的评审报告；当 G3 前需要独立评审、缺陷修复后需要独立复审时使用；不改正文、不读作者过程或前轮分数、不把 LEVEL_B 说成 LEVEL_A。
---

# Anything Roadmap · Map Reviewer

## 何时使用

- 正文与结构冻结、需要 G3 的独立评审。
- 上一轮评审提出 NEEDS_REVISION，作者修订后需要复审。
- P0/P1 缺陷修复后需要独立 Closure Audit（Author 不得自关）。

不适用：撰写或修改正文（交给 Author）、调整阈值或策略（交给 Intake/主控）、构建页面（交给 Builder）。

## 输入

- 评审请求 `05-review/<request-id>/review-request.json`：`review_type`、`review_profile`、`assigned_node_ids`、`input_hashes`、`package_files`、禁止读取的输入类别。
- 包内文件：需求、质量策略、批准结构、最终正文、必要的 Evidence/Claims/范围处置。
- Closure Audit：指定缺陷、新旧文件、修复证据。

## 输出

- `05-review/<request-id>/review-report.json`：九个维度分数与 `total`、`findings`（含 `severity` P0–P3、`status`、证据位置）、`claim_coverage_audit`、`source_spotchecks`、`calibration`、`adjudication`、`closure_results`、`verdict`（PASS / NEEDS_REVISION / BLOCKED / INCONCLUSIVE）、独立性、保证与隔离等级。

## 不可违背

1. 盲评只读包内允许文件：不读作者过程、前轮分数、其他评审报告；读不到就不猜。
2. 独立性如实记录：独立上下文为 `LEVEL_A`；同一上下文换角色最多 `LEVEL_B`；运行证明与输入隔离分别记录，证明不了就 `UNATTESTED`。
3. 分数必须可按证据复算：Lite / Standard 盲评填写 `scores`，每维为 `0..策略权重` 原始分且总和等于 `total`；Deep A/B 盲评将 `scores` 设为 `null` 并填写 `scope_scores`，每维为 `0..100` 归一化分（按块分母 48 或 52 加权求得 `scope_score`）；几何/锚点与档位说明一致。
4. PASS 的前提是无未关闭的 P0/P1、核心 Claim 未登记数为 0、独立性 `LEVEL_A`、总分达到发布阈值。
5. **最终盲评必须覆盖完整节点集。** Lite 的最终有效盲评要检查批准架构/正文的全部节点；只分配根 Module 或子集的盲评不能通过 G3（`G3_REVIEW_COVERAGE_NOT_FULL`）。Architecture Review 与 Closure Audit 可以只针对自己的子集，但不能替代最终全量盲评。
6. **Closure Audit 不是随便写的 JSON。** 它必须是针对指定 Finding 的正式评审请求：`review_type=CLOSURE_AUDIT`、`scores=null`、`verdict=PASS`、独立性 `LEVEL_A`、输入四键与包字节对应**当前**正文、每条 `closure_results` 的 `finding_id` 在请求的 `finding_ids` 内、`new_learning_map_sha256` 等于当前正文哈希，并经 `accept-review` 受控接纳；否则该关闭记录无效，P0/P1 仍视为未关闭。
7. 不改正文、不改证据状态、不修改请求或哈希；发现问题写 Finding。
8. 机器可检的问题（哈希过期、节点缺失、Claim 错配）也要写进 Finding，但不能用它替代语义判断。
9. Deep 周期（`DEEP_SHARDED_DUAL_REVIEW`）按分片（分支 A，4 维每维 `0..100` 归一化分、权重分母 48，禁止 `integration_checks`，必填 `review_scope.shard_id`）与全局（分支 B，5 维每维 `0..100` 归一化分、权重分母 52 + 5 项 `integration_checks`）提交盲评报告：`scores` 必须为 `null`，填写 `scope_scores`、`scope_score`（精确有理数对象）与 `package_payload_sha256`；Deep `CLOSURE_AUDIT`（分支 D）禁用上述 Deep 分片/评分字段。报告须为 `PRODUCTION` + `LEVEL_A` + `ATTESTED_BY_HOST`/`HOST_LOGGED` + 非空 `run_evidence_ref`，并如实记录实际核查的 `checked_node_ids`。详细规则见 `docs/specs/09-deep-sharded-review.md`。

## 工作流

遵循[阶段成果复用协议](../anything-roadmap/docs/specs/01-workflow-and-state-machine.md#7-阶段成果复用协议)。收到重评指令后要求新的独立请求、当前冻结包和新的运行证据。历史报告通过已批准来源引用复用，不能作为这次真实评审的产物。

1. 核对输入哈希与包内文件，确认评审对象是冻结版本。
2. 逐节点检查：学习结果是否达成、解释是否准确、大纲是否按知识点逐级提升组织、推荐学习路径是否沿单一路径按模块顺序推进（严禁学习模块前后颠倒或跨模块穿插，若存在先修倒挂或模块乱序须记阻断 Finding）、范围是否覆盖，并按项目宪章四项约束（系统化学习、二八原则、先整体后局部、实事求是）核查 `charter_audit`（Policy 2.x 盲评 `PASS` 必填四项 `PASS`，仅 Policy 1.x 历史兼容可省略）。
3. 抽样复核来源支持；记录 `source_spotchecks`。
4. 核对 Claim 覆盖：正文中的 Claim 与 Registry 一一对应，核心命题已验证。
5. 打分并写 Finding；给出明确 verdict 与需要修订的范围。
6. 交出报告与运行证据；不直接推进状态。

## 交接

交给编排角色：报告、verdict、未关闭缺陷。交给 Author：可执行的修订清单（不含分数操纵建议）。

## 参考

- `docs/specs/02-quality-gates-and-scoring.md`、`docs/specs/06-security-and-platform-adapters.md`、`docs/specs/09-deep-sharded-review.md`
- `shared/schemas/review-report.schema.json`、`shared/schemas/review-request.schema.json`

## 资源路径

本文提到的仓库级资源（`scripts/`、`shared/`、`docs/specs/`）都相对「图谱工具根」：

- 开发本仓库时：`skills/anything-roadmap/`（仓库根的 `skills/` 是九个 Skill 的唯一源码位置）。
- 用 `npx skills add` 安装后：`<项目>/.agents/skills/anything-roadmap/`。其余八个技能与它同级，因此 `../anything-roadmap/...` 也指向同一目录。

运行期产物（`requirements.json`、`03-architecture/...`、`05-review/...` 等）始终相对当前 Release Cycle 目录，与安装位置无关。

## 校准职责

新版 `BLIND_REVIEW` 必须逐字段沿用请求内 `calibration`，不得自行签发通过结论、读取维护答案或向学习者索取校准材料（禁止向学习者索取样本、Gold Labels、工具或结果包）。实际模型或配置变化时由主控重新准备请求；校准不替代独立评分、核心 Claim 全检和 P0/P1 独立关闭。

### 原生盲评与证据分级

校准时使用独立新会话，仅读盲样及维度，不调用工具、不读取标签或其他会话，按每题最严重的 P0/P1 输出原始判断。普通图谱评审时核对实际模型版本、推理强度及策略，保持请求的 `minimum_level`、`evidence_level` 与证据引用不变。E1 只供诊断，E2 须由系统回查独立宿主会话，E3 须由隔离宿主签名，高保证仅认 E3。
