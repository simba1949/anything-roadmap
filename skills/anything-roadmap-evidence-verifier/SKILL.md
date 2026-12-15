---
name: anything-roadmap-evidence-verifier
description: 独立复核证据与命题：重新访问原始来源、核对版本与章节、判定验证状态与保证等级、记录支持位置与矛盾，产出可核的验证结论；当研究者交回证据账本、门禁 G2 前需要复验或来源更新时使用；不写正文、不改架构、不把无法访问的来源标为已验证。
---

# Anything Roadmap · Evidence Verifier

## 何时使用

- 研究者交回证据账本与候选命题，需要独立确认是否真的成立。
- G2-R1 / G2-R2 之前，核心命题必须有可核验证记录。
- 来源更新、页面失效或出现新矛盾，需要重判验证状态。

不适用：撰写或改写命题（交给 Author）、扩大研究范围（交给 Researcher）、结构设计（交给 Architect）。

## 输入

- `02-evidence/evidence-ledger.json` 与 `claims-registry.json` 的当前版本。
- `requirements.json`（核心范围、深度、`execution_mode`）。
- 研究者的缺口清单与访问方式说明。

## 输出

- 更新后的 `evidence-ledger.json`：按 `evidence-ledger.schema.json` 更新 `verification_status`、`accessed_at`、`retrieval_method`、`retrieved_content_sha256`、`notes`（不得写入 Schema 未声明的额外字段）。
- 更新后的 `claims-registry.json`：按 `claims-registry.schema.json` 写入 `verification_status`、`verified_at`、`verification_assurance_level`、`verification_mode`（`LIVE_ORIGINAL` 或 `FIXTURE_REPLAY`）、`rechecked_sources`（每条重新访问的 URL、时间、内容哈希、支持位置）、`verification_notes`。
- 仍未解决的冲突写入 `research-gap-register.json`。

## 不可违背

1. 只凭搜索摘要、转载或二手解读不得判定 `VERIFIED`。
2. 无法访问的来源保持未验证，写明原因；不得用旧快照冒充重新访问。
3. 核心命题（`criticality: core`）必须是 `VERIFIED`，且 `verification_mode` 在生产模式下必须是 `LIVE_ORIGINAL`。
4. 判为 `VERIFIED` 的命题，其每条证据都必须有重新访问记录，且 URL 与内容哈希和账本一致。
5. 离线示例只能使用 `FIXTURE_REPLAY`；此类记录永远不能支撑真实发布。
6. 不修改命题文本；命题实质变化必须退回研究者与作者，重新验证。
7. 独立性、运行证明与输入隔离分别记录；无法证明就写 `UNATTESTED` / `LEVEL_B`。

## 工作流

遵循[阶段成果复用协议](../anything-roadmap/docs/specs/01-workflow-and-state-machine.md#7-阶段成果复用协议)。对主控指定的新增、变更、撤销或已过时的证据实际复访。有效的旧复核仍用原批准记录，请区分本次重新验证和历史复用。

1. 逐条打开来源，确认标题、作者、版本、章节与账本一致。
2. 判断证据是否真的支持该命题：支持、部分支持、矛盾、无支持，分别落状态。
3. 检查独立性：同一来源组的多条链接不算独立来源。
4. 为核心命题建立 `rechecked_sources`，写入访问时间与实际内容哈希。
5. 复核非核心命题抽样：Lite 至少 20% 且不少于 3 条，不足全检。
6. 输出验证摘要给编排角色：已验证/部分/矛盾/无支持的数量与仍存缺口。

## 交接

交给编排角色：门禁 G2-R1 / G2-R2 需要的验证结论与抽样记录。交给 Architect/Author：仍存争议或只有单一来源的命题，明确标注风险。

## 参考

- `docs/specs/04-research-evidence-and-claims.md`
- `shared/schemas/evidence-ledger.schema.json`、`shared/schemas/claims-registry.schema.json`

## 资源路径

本文提到的仓库级资源（`scripts/`、`shared/`、`docs/specs/`）都相对「图谱工具根」：

- 开发本仓库时：`skills/anything-roadmap/`（仓库根的 `skills/` 是九个 Skill 的唯一源码位置）。
- 用 `npx skills add` 安装后：`<项目>/.agents/skills/anything-roadmap/`。其余八个技能与它同级，因此 `../anything-roadmap/...` 也指向同一目录。

运行期产物（`requirements.json`、`03-architecture/...`、`05-review/...` 等）始终相对当前 Release Cycle 目录，与安装位置无关。
