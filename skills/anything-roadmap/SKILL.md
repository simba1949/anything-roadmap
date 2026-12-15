---
name: anything-roadmap
description: 编排一个领域的完整学习图谱生产周期（需求确认、研究、证据验证、架构、正文、独立评审、HTML 构建与验收），负责状态机、门禁与受控写入；当用户要生成或更新一份可发布的学习图谱、或询问图谱周期为何卡住时使用；不负责代替其他角色研究、写作、评分或验收。
---

# Anything Roadmap · 编排与状态

## 何时使用

- 用户要求为一个领域/主题/知识点生成完整学习图谱（Markdown + HTML）。
- 用户要求继续、恢复、阻塞处理或变更某个已有图谱周期。
- 用户要求复用、按阶段或角色重跑、全量重建已有图谱。
- 用户要求审计一个周期为什么没有通过门禁、为什么不能发布。

不适用：只写一段解释、只调研一个事实、只改一页 HTML 外观（这些不构成图谱周期）。

## 输入

- 用户的学习目标、范围、深度、时间预算、语言、版本。
- 项目目录：`<project>/project.json`、`<project>/releases/index.json`、`<project>/releases/<cycle>/`。
- 共享合同：`shared/schemas/*.schema.json`、`shared/contracts/workflow-transitions.json`、`shared/templates/quality-policy.lite.json`、`shared/templates/quality-policy.standard.json`、`shared/templates/quality-policy.deep.json`。

## 输出

- `workflow-state.json` 与 `manifest.json` 的唯一受控更新（只经 `scripts/init_project.py`、`scripts/update_state.py`）。
- 门禁结果（`scripts/check_gate.py`）、交接记录、周期总结。
- 用户可见的阶段进度与阻塞原因。

## 不可违背

1. 图谱周期状态只写该周期的 `workflow-state.json`，不得混入工具开发进度。
2. 状态只能经 `scripts/update_state.py` 变化；不得手改 `workflow-state.json`，不得跳过门禁，不得用自报的 `--gate NAME=PASS` 代替真实门禁（入口会重新执行已实现的检查）。
3. 未过 G1 不得初始化项目；未过 G2 不得进入写作；未过 G3 不得构建可发布页面；未过 G4 不得宣布发布。
4. 已完成的周期不可覆盖：变更走 `CHANGE_TRIAGE` → 新请求上下文，旧周期字节与评审保留。
5. 每个动作先核对输入哈希与当前版本；哈希过期就重做受影响阶段，不沿用旧结论。
6. 你不代替 Reviewer 打分，不代替 Verifier 判定来源，不手改正文或证据。
7. 评审包与接纳记录只能由 `prepare-review` / `accept-review` 生成；不得手工拼装请求包、覆盖报告或补写 `acceptance.json`。
8. 写入前入口会检查独占锁、未决事务与 state/manifest 绑定；出现 `PENDING_TRANSACTION_UNRESOLVED` 或 `WRITE_LOCK_HELD` 时先 `update_state.py recover`（Deep 接纳 pending 走 `recover-acceptance`，普通事务 binding pending 走 `recover-binding`），不得删锁、删待提交记录或另写一份状态绕过。`recover` 会在写锁内重验全部产物字节、候选合同/历史与原迁移守卫；输入已过期时它拒绝提交并保留 pending，此时必须按失败原因重做受影响阶段，不能手工补写状态。
9. Deep 周期采用 `DEEP_SHARDED_DUAL_REVIEW`：正文定稿后须 `freeze-final-text` 冻结字节并 `prepare-deep-shards` 生成唯一规范分片计划（绑定最新已接纳 `PASS` 架构评审 C 与周期根 `quality-policy.json`）；任一 A/B 盲评一经接纳，禁止同周期计划换版或终稿冻结替换。详细协议见 `docs/specs/09-deep-sharded-review.md`。

## 工作流

0. **续做或重跑**：先读[阶段成果复用协议](docs/specs/01-workflow-and-state-machine.md#7-阶段成果复用协议)。启动、恢复、切换阶段、修订或开启新周期时，用 `scripts/check_gate.py --plan-reuse` 按实际版本重验历史成果。默认执行 `AUTO_REUSE`。用户要求重跑时，用 `--rerun` 指定范围，或选 `FULL_REBUILD`，记录用户原话或引用。按 `steps` 调度实际角色，遇到等待依赖的步骤先完成上游并复查。状态仍经原有守卫迁移。
1. **需求**：调用 Intake 产出 `requirements.json` 与 `quality-policy.json` 草案，向用户呈现目标/范围/成本/规模/风险，取得明确确认。
2. **初始化**：`python scripts/init_project.py --project <dir> --slug <slug> --title "..." --requirements <requirements.json> --policy <quality-policy.json>`。传入确认时的两份原文件，核对档位一致。若哈希不符，先找回已确认原件。需求或策略有变更时回到 Intake 重新确认，禁止只改哈希。
3. **探索研究**：按 `RESEARCH_PHASE1 → EVIDENCE_PHASE1` 依次调用 Researcher、Verifier。核对证据、命题和缺口属于当前周期，命题 ID 唯一。运行 `python scripts/check_gate.py --cycle <cycle> --gate G2-R1`。通过后执行 `python scripts/update_state.py transition --cycle <cycle> --to ARCHITECTURE_DESIGN --reason "首轮证据核验通过"`，由守卫重验并登记。
4. **架构**：Architect 按知识点逐级提升、单一顺序学习路径原则完成架构（严禁先修倒挂与学习模块前后颠倒），运行 `scripts/validate_architecture.py` 通过后进入 `ARCHITECTURE_REVIEW`。取得真实批准后才可登记 `ARCHITECTURE_BASELINE_APPROVED=PASS` 并进入 `RESEARCH_PHASE2`。
5. **补研**：按架构补齐证据，进入 `EVIDENCE_PHASE2` 后由 Verifier 复核新增和变更命题、节点归属及非核心抽样。依次运行 `python scripts/check_gate.py --cycle <cycle> --gate G2-R2` 和 `python scripts/check_gate.py --cycle <cycle> --gate G2`。两者通过后执行 `python scripts/update_state.py transition --cycle <cycle> --to AUTHORING --reason "两轮核验完成"`。任一失败时先处理错误，禁止手填 PASS 绕过检查。
6. **写作**：调用 Map Author；`scripts/validate_map.py`、`scripts/validate_claims.py` 必须通过。
7. **评审包**：`python scripts/update_state.py prepare-review --cycle <cycle> --request-id <REQ-ID> --review-type BLIND_REVIEW --assigned-node-ids <ID,ID> --package <允许输入> [--package ...]`；入口会拒绝越界路径、禁止材料（作者过程/前轮分数/其他报告）与未知节点，并冻结 `input_hashes`。最终盲评的 `--assigned-node-ids` 必须是批准架构的全部节点（不得只分配根 Module）。不要手工复制请求包。
8. **盲评与接纳**：把冻结包交给独立 Reviewer；收到报告后用 `python scripts/update_state.py accept-review --cycle <cycle> --request-id <REQ-ID>` 接纳，入口校验请求/报告/哈希/覆盖并写 `acceptance.json`，生产周期缺该记录不得过 G3。
9. **G3**：`python scripts/check_gate.py --cycle <cycle> --gate G3 --request-id <id>`。Standard 按已发出的盲评请求确定最新轮次，整改使用更高的 `--review-round`，同轮请求共用轮号。报告缺失时等待补齐，禁止回用旧轮分数。逐份核对请求、报告、接纳记录及清单，披露运行证明与输入隔离等级。仅当退出码为 0 且 `ok=true` 才能批准。只认最终同哈希的独立 `BLIND_REVIEW` 评分，且必须覆盖全部架构节点（`G3_REVIEW_COVERAGE_NOT_FULL`）；`CLOSURE_AUDIT` 与 `ARCHITECTURE_REVIEW` 不能替代最终盲评。P0/P1 关闭须由合法、独立、已请求、已接纳且绑定当前正文的 Closure Audit 证明，任意 JSON 里的 `closure_results` 不算证据。PASS 才能执行 `python scripts/update_state.py transition --cycle <cycle> --to MARKDOWN_APPROVED --reason "G3 复核通过"`，并向用户通报即将构建页面。
10. **构建**：页面信息架构只从批准结构投影。Web Builder 先按 `docs/specs/10-learning-map-page-design.md` 核对页面设计与交互合同，再执行 `scripts/build_html.py --cycle <cycle>`，随后运行 `scripts/verify_render.py`、`scripts/verify_export.py` 与 `scripts/check_navigation.mjs`（启动本机 Chromium 时须在专用测试账户或隔离测试机上运行，不得使用日常账户；条件不满足时不要运行并按 G4 降级确认处理，报告中不得写“已阻止失败登录”）。不得为视觉效果改写正文、节点、依赖或证据状态。
11. **G4**：Web Validator 在 `temp/` 下的隔离副本独立执行 `scripts/check_navigation.mjs` 与 H01–H11 核验（所有临时副本与证据统一放入 `temp/`，禁止新建 `tmp/`；浏览器步骤会启动本机 Chromium，须在专用测试账户或隔离测试机上运行，不得使用日常账户，条件不满足时不要运行并走下述降级确认；报告中不得写“已阻止失败登录”），再由编排角色执行 `python scripts/check_gate.py --cycle <cycle> --gate G4`；H06/H07/H10 无真实浏览器执行即 `NOT_EXECUTED`，策略为 `REQUIRED` 时直接拒绝。浏览器结论只能来自绑定当前 `html_sha256` 的执行证据文件（`verify_render --browser-evidence`，保留五次实测、源码哈希、下载结果、运行错误和远程请求记录，直接使用导航脚本的 JSON），G4 会回读该文件核对，只改 `render-verification.json` 的标签不会放行；降级必须提交 `07-validation/degradation-confirmation.json` 且由用户确认。PASS 后 `transition --to COMPLETED`，否则修复或记录降级并取得用户明确接受。

## 门禁速查

| 门禁 | 何时 | 关键条件 |
|---|---|---|
| G1 | 初始化前 | 用户确认需求摘要；需求/策略合同合法；确认哈希绑定当前字节 |
| G2-R1 | 探索研究后 | 原始来源复访；核心命题有支持；矛盾与缺口已记录 |
| G2-R2 | 架构驱动补研后 | 新增/变化的核心命题重新验证；抽样计划与范围处置完整 |
| G2 | 进入写作前 | R1 与 R2 都已记录；非核心命题有实际完成的复验样本（不是只填计划）；范围处置可核 |
| G3 | 评审后 | 需求/架构/策略/正文版本一致；节点/依赖/Claim/范围合法；最终同哈希的独立 BLIND_REVIEW 评分 PASS 且覆盖完整；P0/P1 关闭须有 Closure Audit；生产周期须已接纳报告 |
| G4 | 发布前 | HTML 对应当前 G3；节点/边/Claim/逐节点正文齐全；导出字节一致；H06/H07/H10 有真实浏览器证据，否则按策略拒绝或要求用户确认降级 |

> 快捷全流程诊断：可用 `python scripts/check_gate.py --cycle <cycle> --preflight` 一次只读核对 G1–G4 就绪状态与首个阻塞项。

## 交接

对下游角色使用 `common.handoff` 结构：项目/周期/任务 ID、发送与接收 Skill、输入路径与 SHA-256、预期输出、适用门禁、失败责任。任何角色都不修改别人的授权文件。

随交接附任务内的复用计划及有效批准引用。历史成果用 `REUSED`，本次实际执行用 `EXECUTED` 或 `REEXECUTED`。重新评审需要新的请求 ID、独立运行证据和接纳，重新验收需要实际浏览器及下载证据。

## 参考

- `docs/specs/01-workflow-and-state-machine.md`、`docs/specs/02-quality-gates-and-scoring.md`、`docs/specs/06-security-and-platform-adapters.md`、`docs/specs/09-deep-sharded-review.md`、`docs/specs/10-learning-map-page-design.md`
- `shared/contracts/workflow-transitions.json`、`shared/schemas/common.schema.json`

## 资源路径

本文提到的仓库级资源（`scripts/`、`shared/`、`docs/specs/`）都相对「图谱工具根」：

- 开发本仓库时：`skills/anything-roadmap/`（仓库根的 `skills/` 是九个 Skill 的唯一源码位置；PowerShell 下使用 `.\scripts\dev-python.ps1` 运行 Python）。
- 用 `npx skills add` 安装后：`<项目>/.agents/skills/anything-roadmap/`。命令示例中的 `scripts/...` 需从该图谱工具根执行或补齐前缀。其余八个技能与它同级，因此 `../anything-roadmap/...` 也指向同一目录。

运行期产物（`requirements.json`、`03-architecture/...`、`05-review/...` 等）始终相对当前 Release Cycle 目录，与安装位置无关。

运行期从当前周期读取 `workflow-state.json` 和 `manifest.json`。

## 校准职责

校准策略 2.0 的默认配置与强制规则以 `docs/specs/02-quality-gates-and-scoring.md` 为准。主控执行职责如下：

- 在开发、发布、升级与模型或规则变更时按质量规范预热。
- `prepare-review` 在盲审前自动查找、验签并在必要时尝试校准，并将请求中的 `calibration` 原样传给审查官。
- 禁止向学习者索取样本、Gold Labels、工具、结果包或要求修复环境；最终报告逐项披露策略、模型、运行状态、原因、证据、可信度限制、评审结论及正式验收资格。

### 原生校准调度

先复用匹配证据。普通保证优先使用已获额度授权的 Codex 或 Claude Code 原生独立会话，无需外部签名服务。E1 仅供诊断，E2 回查原始宿主会话，E3 为高保证必需的签名证据。不得把父会话中自行作答或转述的结果当独立运行。最终披露实际等级、门槛与未完成原因。诊断和重放都不得绕过调用授权。
