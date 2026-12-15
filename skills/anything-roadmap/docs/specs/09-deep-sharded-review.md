# Deep 分片双盲评审、精确聚合与恢复协议

版本：P5-Deep-1.0（依据 `SCOPE_PROPOSAL_REV36`）。本文件规范 `DEEP_SHARDED_DUAL_REVIEW` 的分片计划、终稿冻结、A/B/C/D 评审分支、精确有理数聚合、三层门槛、八步 G3 检查、OS 文件锁以及两类崩溃恢复状态机（`S0–S10/X` 与 `B0–B7/BX`）。

共享 Schema 位于 [deep-shard-plan.schema.json](../../shared/schemas/deep-shard-plan.schema.json)、[deep-final-text-freeze.schema.json](../../shared/schemas/deep-final-text-freeze.schema.json)、[review-request.schema.json](../../shared/schemas/review-request.schema.json)、[review-report.schema.json](../../shared/schemas/review-report.schema.json) 与 [quality-policy.schema.json](../../shared/schemas/quality-policy.schema.json)；默认策略模板位于 [quality-policy.deep.json](../../shared/templates/quality-policy.deep.json)。其余通用规则见 [质量门禁](02-quality-gates-and-scoring.md) 与 [核心数据合同](03-data-contracts-and-file-protocols.md)。

## 1. 评审分支矩阵（A–F）

| 分支 | 条件 | `scores` | `scope_scores` / `scope_score` | `integration_checks` | 特殊约束 |
|---|---|---|---|---|---|
| A | `DEEP_SHARDED_DUAL_REVIEW` + `BLIND_REVIEW` + `review_scope.kind=SHARD` | `null` | 4 维每维 `0..100` 归一化分（权重 `knowledge_accuracy` 18、`depth_explanation` 12、`teaching_practice` 12、`evidence_traceability` 6；分母 48）；`scope_score` 必填 | 禁止 | `shard_id` 与 `review_scope.shard_id` 必填；`package_payload_sha256` 必填；`acceptance` 双摘要 |
| B | `DEEP_SHARDED_DUAL_REVIEW` + `BLIND_REVIEW` + `review_scope.kind=GLOBAL` | `null` | 5 维每维 `0..100` 归一化分（权重 `knowledge_completeness` 18、`architecture_dependencies` 14、`learner_fit` 10、`feasibility` 6、`ai_maintainability` 4；分母 52）；`scope_score` 必填 | 5 项固定检查全填且全 `PASS` | `shard_id` 与 `review_scope.shard_id` 禁止；`checked_node_ids` 覆盖全图；`acceptance` 双摘要 |
| C | `DEEP_SHARDED_DUAL_REVIEW` + `ARCHITECTURE_REVIEW` | 允许 `null` 或 9 维（`0..策略权重`） | 禁止 | 禁止 | 正文尚未生成时 `learning_map_sha256` 允许 `null`；正文存在后必须等于当前字节摘要；可先于计划与冻结接纳 |
| D | `DEEP_SHARDED_DUAL_REVIEW` + `CLOSURE_AUDIT` | `null` | 禁止 | 禁止 | 禁用 `review_scope`/`shard_id`/`scope_scores`/`scope_score`/`integration_checks`/`package_payload_sha256`；沿用既有 Closure Audit 合同（`closure_results` + `verdict` + `request_id` 登记核验） |
| E | `LITE_SINGLE_REVIEW` / `STANDARD_DUAL_REVIEW` 的三种类型 | 原合同（`BLIND_REVIEW` 必填 9 维 `0..策略权重`，`total=Σ`） | 禁止 | 禁止 | `ARCHITECTURE_REVIEW` 与 `BLIND_REVIEW` 报告 `scores:null` 仍触发 `G3_SCORES_REQUIRED` |
| F | 缺失 `review_profile` 的历史冻结文件 | 原字节只读 | — | — | 不进入 Deep G3 |

## 2. 入口时序、冻结与换版边界

1. **G1 冻结**：周期根目录 `quality-policy.json` 与 `00-requirements/requirements.json` 的 `confirmation` 共同冻结策略版本、字节摘要与三层门槛布尔开关（`deep_report_scope_min_enabled` 默认 `true`；`deep_scope_consensus_min_enabled` 默认 `false`）。旁路目录中的同名 `quality-policy.json` 一律忽略。
2. **架构批准（C）派生规则（CLI 与 G3 共享）**：在已接纳 `ARCHITECTURE_REVIEW` 记录中，按 `(accepted_at, request_id)` 升序取最新一条，校验 `report_verdict=PASS` 且 `architecture_sha256` / `scope_sha256` 匹配当前磁盘字节；最新记录为 `FAIL` 时直接阻断，禁止回退到更早的 `PASS` 记录，禁止依赖文件 `mtime`。
3. **正文冻结（`freeze-final-text`）**：生成 `05-review/final-text.freeze.json`（`status=FROZEN`、`learning_map_sha256`、`learning_map_bytes`）。正文未变时幂等返回；仅正文变化且周期内尚无已接纳 A/B 盲评时，可用 `--replace` 归档旧冻结并原子写入新冻结（无需重批 C）。
4. **分片计划（`prepare-deep-shards`）**：生成唯一规范路径 `05-review/deep-shard-plan.json`（`schema_version=1.5`，`SHARD_PLAN` 类型）：
   - 3–8 个分片，覆盖全部架构节点且无重叠；
   - `knowledge_point_count`（`n_i`）**只统计 `type=knowledge_point` 节点**（不含 `module`/`topic` 结构节点）；
   - `risk_factor` 为十进制字符串（`0.1`–`1.0`，最多 6 位小数）；
   - `weight_numerator = n_i × int(Decimal(risk_factor) × 10^6)`（原始整数严格相等，不做约分或浮点近似）；`weight_denominator = Σ weight_numerator`；
   - 绑定当前 `input_hashes`（6 项）、`g1_binding` 与最新 C `approval_hashes`。
   - 周期内尚无已接纳 A/B 盲评时允许 `--replace --reason` 换版（旧计划归档至 `05-review/deep-shard-plan-history/<sha[:12]>.json`）；**任一 A/B 盲评一经接纳，`prepare-deep-shards --replace` 与 `freeze-final-text --replace` 均触发 `DEEP_PLAN_REPLACEMENT_LOCKED`**（C 接纳不触发此锁）。
5. **不可变评审包（`prepare-review`）**：路径固定为 `05-review/deep-packages/<scope-key>/<plan_sha256[:12]>/package.json`，载荷确定性生成（不含易变时间戳），同 scope 同计划多请求复用同一包字节；若现有包字节与重算结果不同则拒绝（`DEEP_PACKAGE_IMMUTABLE`）。全局包附带 `coverage-matrix.json`，每请求独立记录 `access/<request_id>.json`。

## 3. 精确有理数聚合与三层门槛

所有评分与门槛比较均使用精确有理数（`fractions.Fraction`），禁止先舍入再比较，禁止浮点容差，禁止引入未加引号浮点字面量或 `NaN`/`Infinity`。

- **评分尺度区别**：Lite / Standard 盲评使用 `scores`（每维 `0..策略权重`，九维相加等于 `total`）；Deep A/B 分片与全局盲评将 `scores` 设为 `null`，改用 `scope_scores`（每维均为 `0..100` 归一化分，按该块各维权重加权后除以块分母 48 或 52 得到 `scope_score`）。
- **范围归一分（0–100）**：
  - 分片 A：`scope_score_i = (Σ_{d∈SHARD} W_d × s_{i,d}) / 48`
  - 全局 B：`scope_score_G = (Σ_{d∈GLOBAL} W_d × g_d) / 52`
- **发布总分（0–100）**：
  - `final = (48/100) × (Σ_i weight_numerator_i × scope_score_i / weight_denominator) + (52/100) × scope_score_G`
  - 缺片或任一 scope 报告不足 2 份 → `INCOMPLETE`，权重不重分配。
- **收敛与裁决**：
  - 两份 `PASS` 报告总分差 ≤ 5 → `MEAN`；差 > 5 → 必须引入第三份独立盲评（缺第三份 → `G3_DEEP_THIRD_ROUND_INCOMPLETE`）；
  - 三份 `PASS` 报告同时满足 `max − min ≤ 10` 且 `max |R_i − median| ≤ 5` → 逐维精确中位数 `MEDIAN`；否则必须人工裁决（`G3_DEEP_HUMAN_ADJUDICATION_REQUIRED`）；
  - 跨报告按 `sha256(node_id + "|" + normalize(claim_text) + "|" + category)` 检测 P0/P1 分歧（含漏报或降级为 P2），未裁决 → `G3_DEEP_P0_P1_UNRESOLVED`；
  - `register-adjudication`（Deep HUMAN 路由）写入规范路径 `05-review/deep-adjudications/<scope-key>/<plan_sha256[:12]>.json`，`--scores-file` 须通过两轮零浮点校验（先 `parse_float`/`parse_constant` 阻断 + 全维度正则格式检查，再整数十分位交叉相乘校验 `num × 10 × S == den × Σ W_d × t_d`），并以原始字节 SHA-256 绑定至请求身份；HUMAN 裁决分 < 90 在 CLI 拒绝（`DEEP_ADJUDICATION_BELOW_THRESHOLD`）、在 G3 拒绝（`G3_DEEP_HUMAN_ADJUDICATION_REQUIRED`）。
- **三层独立门槛（唯一判定顺序）**：
  1. **D19（单份报告范围门槛，默认开）**：`deep_report_scope_min_enabled=true` 时，每份 A/B 报告 `scope_score` 须 `num ≥ 90 × den`（否则 `G3_DEEP_REPORT_SCOPE_BELOW_THRESHOLD`）；
  2. **范围共识 / HUMAN 下限（90）**；
  3. **D18（逐范围共识门槛，默认关）**：`deep_scope_consensus_min_enabled=true` 时，每个 scope 共识分须 `num ≥ 90 × den`（否则 `G3_DEEP_SCOPE_ELIGIBILITY_BELOW_THRESHOLD`）；
  4. **最终发布总分门槛（90，不可因 HUMAN 通过而跳过）**：`final_num ≥ 90 × final_den`（否则 `G3_DEEP_FINAL_BELOW_THRESHOLD`）；展示值另行 `HALF_UP` 保留 1 位小数（仅用于展示）。

## 4. G3 Deep 八步检查顺序

1. 计划与 manifest（唯一规范 `SHARD_PLAN`、架构节点覆盖、`n_i`、风险系数、整数权重）；
2. 正文冻结（存在、字节长度与 SHA-256 与当前 `learning-map.md` 一致）；
3. G1 绑定（`g1_binding` 与周期根 `quality-policy.json` 字节、`requirements.json` 确认记录与 D18/D19 开关一致）；
4. 接纳、提交链与当前绑定（**4a 首错**：存在未恢复的 Deep 接纳 pending 或普通 binding/root pending 直接返回 `G3_DEEP_ACCEPTANCE_STALE`；4b 核验已接纳 A/B/C 的双摘要与最新 C 批准；4c 校验 `05-review/acceptances/commits/*.json` 合法字段与链连续性，以及 `05-review/acceptances/current-binding.json` 与当前 `manifest.json`/`workflow-state.json` 字节一致）；
5. 评审包与裁决链（包外层与 payload 哈希、裁决唯一性与全链哈希绑定）；
6. 报告分表、资格、校准、覆盖与分歧（`PRODUCTION` + `LEVEL_A` + `ATTESTED_BY_HOST|HOST_LOGGED` + 非空 `run_evidence_ref`、按 Calibration Policy 独立检查匹配的 30+30 校准证据、`checked_node_ids` 知识点 ≥ 2 / 结构节点 ≥ 1 / 全局全图、全局 5 项检查全 PASS、P0/P1 指纹分歧）；
7. 收敛计算与 HUMAN 90 下限；
8. D19 → 共识/HUMAN → D18 → 最终发布总分比较。

## 5. OS 写锁与双恢复状态机

### 5.1 稳定零字节 OS 写锁

- 锁文件固定为 `<cycle_root>/.write-lock`（0 字节，一经创建永不删除、不改名、不写 owner 内容）；
- 诊断信息另存 `<cycle_root>/.write-lock.owner.json`，仅在成功取得 OS 独占锁（Windows `msvcrt.locking` / POSIX `fcntl.flock`）并通过接管检查后写入；
- 每次持久化前执行 `fstat`/`stat` `(st_dev, st_ino)`、链接/目录联接与 owner token 核对，失配即拒绝（`DEEP_RECOVERY_REJECTED`，detail `LOCK_OWNERSHIP_LOST`）；
- 同主机活进程持锁时自动与 `--force-lock` 一律拒绝（detail `LOCK_HELD`）；跨主机过期锁（>900s）或遗留 `.write-lock.d/` 仅在同时取得 OS 锁且提供明确理由时接管（普通写入口须 `--force-lock --lock-reason <text>`，恢复入口须 `--force-lock --reason <text>`；业务 `--reason` 永不充当锁接管理由）；
- 只读预检拒绝、`S10`/`B7` 幂等命中与 `--dry-run` 严格零写入，不创建或修改锁文件与 owner。

### 5.2 Deep 接纳登记恢复（`S0–S10/X`，`recover-acceptance`）

- Deep A/B/C 接纳按确定性顺序持久化：`acceptance.json` → `05-review/acceptances/.acceptance.pending.json` → `05-review/acceptances/commits/<seq>-<request_id>.json` → `manifest.json` → `workflow-state.json`（仅刷新 `manifest_sha256` 等基础设施绑定，不改业务状态或 `state_history`）→ `05-review/acceptances/current-binding.json` → 全链复算 → 删除 pending（`S10`）；
- commit payload 严格禁止携带 manifest/workflow 全文件目标哈希或自身条目摘要，避免哈希环；
- `accept-review` 遇到 `S1–S9` 一律返回 `DEEP_RECOVERY_REQUIRED` 且零写入；仅 `S10` 同字节重试幂等返回 0；`recover-acceptance` 覆盖 `S1–S10` 恢复并拒绝非法组合（`X`）或普通 pending 误入。

### 5.3 普通事务绑定恢复（`B0–B7/BX`，`recover-binding` 与同 ID 重跑）

- 普通写事务（Deep HUMAN `register-adjudication`、Deep Closure `accept-review`、`transition`）在写入任何业务文件前，先落盘 `05-review/acceptances/.binding.pending.json`（`INTENT_WRITTEN`）及根 `pending-update.json`，随后依次推进 `BUSINESS_WRITTEN` → `MANIFEST_REPLACED` → `WORKFLOW_REPLACED` → `GLOBAL_FILES_WRITTEN`（同目录临时文件 + `fsync` + `os.replace` 原子持久化），全链复算通过后严格按「先删根 `pending-update.json`，再删 `.binding.pending.json`」清理至 `B7`；
- 显式支持 4 处 journal 滞后断点（`B1c`/`B2b`/`B3b`/`B4b`）以及 `B5`/`B6` 清理续写；根 pending 缺失但 stage 非 `GLOBAL_FILES_WRITTEN` 时进入 `BX` 拒绝（`DEEP_CURRENT_BINDING_FAILED`）；
- journal 嵌套字段先于身份核对逐项校验（`kind`/`stage` 先检查字符串类型再检查枚举、`created_at` 验证日历与受限时区偏移、支持合法条件 `null` 与 `STATE_TRANSITION` 空 `business=[]`）；
- `--abort` 仅在业务与三份全局文件全部处于事务前状态时允许，并按先根 pending、后 journal 顺序清理；
- 普通写入口支持显式 `--transaction-id` 与 journal ID 自动复用，按规范化请求身份（`args_canonical` + `request_sha256`）在生成新 ID 前核对一致性，参数或 ID 冲突零写入拒绝（`DEEP_RECOVERY_REJECTED`，detail `TRANSACTION_CONFLICT`）。
