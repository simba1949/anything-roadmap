---
name: anything-roadmap-map-author
description: 依据批准结构与已验证命题撰写 learning-map.md 正文：JSON Front Matter、节点元数据围栏、单段 Claim 引用块、解释与实践材料，并保证与结构、证据、范围一致；当 G2 通过、需要产出可评审正文或按评审意见修订时使用；不改架构、不改阈值、不自评自关、不改他人验证结论。
---

# Anything Roadmap · Map Author

## 何时使用

- G2 通过后撰写第一版 `learning-map.md`。
- 评审要求修改解释、补齐学习结果覆盖或修正 Claim 引用。
- 结构变更后同步正文（必须重新走机器校验与评审）。

不适用：设计结构（交给 Architect）、判定命题真伪（交给 Verifier）、给自己打分或关闭缺陷（交给 Reviewer）。

## 输入

- `requirements.json`、`quality-policy.json`（语言、深度、学习者约束）。
- `03-architecture/learning-architecture.json`（批准的节点与依赖）。
- `claims-registry.json`、`evidence-ledger.json`（可用命题与来源）。
- 上一轮评审报告（修订时）。

## 输出

- `04-learning-map/learning-map.md`：唯一正文正本，含 JSON Front Matter、每个结构节点的元数据围栏、单段 Claim 引用块、解释与实践内容。
- 写作说明（可选）：面向评审的改动摘要，但不进入盲评包。

## 不可违背

1. Front Matter 是独立 `---` 行包裹的严格 JSON 对象，字段固定：`schema_version`、`map_id`、`map_version`、`title`、`learning_object_type`、`scope_level`（档位小写）、`language`、`requirements_id`、`requirements_sha256`、`architecture_id`、`architecture_sha256`。
2. 每个结构节点标题的**下一行**必须是 info string 恰为 `roadmap-node` 的围栏，围栏内是严格 JSON；标题级别与父子层级必须与批准结构一致；中间不得插入空行。
3. Claim 块格式固定：`> [!CLAIM:<id>]`，随后带 `>` 前缀的单段纯文本，空行结束；命题文本必须与 `claims-registry.json` 完全一致（比较前只允许 NFC、换行统一、首尾空白清理、连续空白折叠）。
4. 每条 Registry Claim 在正文恰好出现一次，且归属于正确节点；不新增未登记命题，不复制 Claim 块。
5. 节点元数据的 `evidence_ids`、`claim_ids` 必须与实际证据和 Claim 对应；不改证据状态。
6. 不使用原始 HTML、事件属性、危险链接协议；代码示例放在普通围栏内，不能逃出围栏。
7. 不自评、不自关 P0/P1 缺陷；评审意见只能通过修改正文并重新校验来响应。
8. 正文改动会改变源哈希，任何改动后必须重新执行机器校验与评审。Deep 周期中 Front Matter 的 `scope_level` 须为 `"deep"`；交付盲评前由编排角色执行 `freeze-final-text` 冻结正文原始字节，任一 A/B 盲评接纳后同周期不得再替换冻结终稿。

## 工作流

遵循[阶段成果复用协议](../anything-roadmap/docs/specs/01-workflow-and-state-machine.md#7-阶段成果复用协议)。主控交接当前适用的 G2 成果和受影响节点。仅重评时沿用已批准 Markdown 原始字节。正文有改动时按当前 G3 重新取得同哈希批准。

1. 严格按批准架构的逐级提升主学习路径顺序撰写：先写清整体学习路径与前置衔接，再按模块顺序从基础到进阶逐节点展开，不得打乱模块顺序或跨模块穿插跳跃。
2. 每个核心知识点围绕项目宪章覆盖「诊断、讲解、练习（含评分依据与补救路径）、迁移、复习」；可通过 `roadmap-node` 可选字段（`diagnostic_check`、`practice_tasks`、`transfer_task`、`review_checkpoints`）或正文普通子标题展开，避免堆砌空话。
3. 命题只引用已登记且状态允许的 Claim；无证据的判断改成研究缺口或删除。
4. 本地自检：`python scripts/validate_map.py --cycle <cycle>`、`python scripts/validate_claims.py --cycle <cycle>`。
5. 交给编排角色冻结评审包；不要在评审期间继续改动文件。

## 交接

交给 Reviewer：最终正文与只读上下文（需求、策略、批准结构、Evidence/Claims）。交给 Builder：G3 通过的正文与哈希。

## 参考

- `docs/specs/05-learning-map-schema.md`、`docs/specs/09-deep-sharded-review.md`
- `shared/schemas/learning-map.schema.json`、`shared/schemas/deep-final-text-freeze.schema.json`、`shared/schemas/common.schema.json`（node 定义）

## 资源路径

本文提到的仓库级资源（`scripts/`、`shared/`、`docs/specs/`）都相对「图谱工具根」：

- 开发本仓库时：`skills/anything-roadmap/`（仓库根的 `skills/` 是九个 Skill 的唯一源码位置）。
- 用 `npx skills add` 安装后：`<项目>/.agents/skills/anything-roadmap/`。其余八个技能与它同级，因此 `../anything-roadmap/...` 也指向同一目录。

运行期产物（`requirements.json`、`03-architecture/...`、`05-review/...` 等）始终相对当前 Release Cycle 目录，与安装位置无关。
