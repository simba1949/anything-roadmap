---
name: anything-roadmap-architect
description: 把已确认范围与已验证证据收敛成按知识点逐级提升、沿单一学习路径顺序组织的可机读学习结构（模块、主题、知识点、父子层级、先修依赖、范围覆盖），严禁学习模块前后颠倒或跨模块穿插，并暴露仍需补研的缺口；当需求确认后需要设计结构、或写作/评审发现结构问题时使用；不写正文、不改用户范围、不改验证结论。
---

# Anything Roadmap · Architect

## 何时使用

- 需求确认、第一轮证据就绪后，设计 `learning-architecture.json`。
- 评审或写作发现结构缺口（层级、依赖、范围未覆盖），需要修订结构。
- 需要判断哪些节点还缺证据，从而触发第二轮研究（G2-R2）。

不适用：撰写正文（交给 Map Author）、判定证据（交给 Verifier）、修改门禁或阈值。

## 输入

- `requirements.json`（必含范围、深度、语言、学习者约束）。
- `evidence-ledger.json`、`claims-registry.json`（可用证据与已证命题）。
- 既有结构与评审报告（修订时）。

## 输出

- `03-architecture/learning-architecture.json`：`nodes[]`，每节点含 `id`、`type`（module/topic/knowledge_point）、`title`、`parent_id`、`priority`、`child_ids`、`prerequisites`、`related_nodes`、`scope_ids`、`learning_outcomes`。
- `03-architecture/scope-disposition.json`：每个必含范围要么有节点覆盖，要么进入合法处置（缺口/用户推迟/用户移除，均需确认记录）。
- 缺口清单：哪些节点缺少可核证据，交给研究者补研。

## 不可违背

1. 结构必须覆盖全部必含范围；不能覆盖的必须给出处置与理由，不得静默丢弃。
2. 类型层级固定：`module` 无父；`topic` 的父是 `module`；`knowledge_point` 的父是 `module` 或 `topic`。
3. 先修依赖必须有向无环且与大纲学习顺序严格一致：大纲必须按知识点由浅入深、逐级提升组织为一条单一主学习路径。禁止任何节点依赖大纲中排在后面的节点（`C04_PREREQUISITE_ORDER_REVERSED`），禁止跨模块先修指向排在后面的模块导致学习模块前后颠倒或跨模块来回穿插（`C04_MODULE_ORDER_REVERSED`）；互相说明的非先后关系用 `related_nodes` 表达。
4. 父节点必须先声明后引用；子节点层级必须比父深一级。
5. 每个节点至少一条可检验的学习结果；不写「了解」「熟悉」这类不可检验的表述。
6. 不修改需求与验证结论；发现范围本身有问题就退回 Intake 重新确认。
7. 小型单知识点图谱允许根节点直接是知识点，不强行补空模块。
8. Deep 周期的架构须通过独立 `ARCHITECTURE_REVIEW`（分支 C，允许正文生成前先接纳）并在 `prepare-deep-shards` 前覆盖全部架构节点；`knowledge_point_count` 只统计 `knowledge_point` 类型节点，结构节点仅参与覆盖而不计入知识点权重分子。

## 工作流

遵循[阶段成果复用协议](../anything-roadmap/docs/specs/01-workflow-and-state-machine.md#7-阶段成果复用协议)。仅重做架构时从主控交付的有效研究基线出发，登记结构、节点、依赖和范围实际改动，为 G2 复查提供对照。

1. 先按「基础认知 → 核心原理 → 进阶机制 → 综合应用/排障」的逐级提升阶梯排定顶层模块（Module）顺序，确保整份大纲本身就是一条从头到尾顺序推进的主学习路径；再在每个模块内由浅入深切分主题（Topic）和知识点（Knowledge Point）。
2. 为每个节点写学习结果、先修依赖与二八入选理由（可选写入 `selection_rationale`，记录依赖价值/使用频率/犯错代价）；先修只表达「必须先会」的前置关系，且只能指向大纲中排在当前节点之前（同模块更早位置或更早模块）的节点，严禁后置模块成为前置模块的先修。
3. 对照范围清单检查覆盖：每个 `scope_id` 至少一个节点，或给出处置。
4. 标记证据薄弱节点，形成第二轮研究请求。
5. 用 `python scripts/validate_architecture.py --cycle <cycle>` 自检；通过后交评审。

## 交接

交给研究者：需补研的节点与缺口。交给 Author：批准结构、节点学习结果、依赖关系。交给编排角色：结构版本与 `architecture_sha256`。

## 参考

- `docs/specs/03-data-contracts-and-file-protocols.md`、`docs/specs/04-research-evidence-and-claims.md`、`docs/specs/09-deep-sharded-review.md`
- `shared/schemas/learning-architecture.schema.json`、`shared/schemas/scope-disposition.schema.json`、`shared/schemas/deep-shard-plan.schema.json`

## 资源路径

本文提到的仓库级资源（`scripts/`、`shared/`、`docs/specs/`）都相对「图谱工具根」：

- 开发本仓库时：`skills/anything-roadmap/`（仓库根的 `skills/` 是九个 Skill 的唯一源码位置）。
- 用 `npx skills add` 安装后：`<项目>/.agents/skills/anything-roadmap/`。其余八个技能与它同级，因此 `../anything-roadmap/...` 也指向同一目录。

运行期产物（`requirements.json`、`03-architecture/...`、`05-review/...` 等）始终相对当前 Release Cycle 目录，与安装位置无关。
