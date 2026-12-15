---
name: anything-roadmap-intake
description: 把用户的学习目标收敛成可确认的需求与质量策略（目标、必含范围、排除范围、深度、版本、语言、时间预算、规模档位、风险），并在确认后冻结输入哈希；当图谱项目开始、需求变更或重新确认时使用；不负责研究、架构、正文写作或评分。
---

# Anything Roadmap · Intake

## 何时使用

- 新图谱项目的第一次需求整理。
- 用户改变目标、范围、深度、语言、版本或时间预算，需要重新确认。
- 需要判断项目应使用 Lite / Standard / Deep 哪个规模档位与风险等级。

不适用：可以确认的技术事实（交给研究角色）、结构设计（交给架构角色）、正文写作（交给写作角色）。

## 输入

- 用户的原始请求、约束与已明确表达的范围。
- 可选参考材料（用户提供的文档、链接、既有图谱）。
- 策略模板：`shared/templates/quality-policy.lite.json`、`shared/templates/quality-policy.standard.json`、`shared/templates/quality-policy.deep.json`。

## 输出

- `00-requirements/requirements.json`（符合 `shared/schemas/requirements.schema.json`）。
- 周期根 `quality-policy.json`（由模板派生，含档位、评审 Profile、保证等级、风险等级）。
- 面向用户的确认摘要：目标、必含范围、排除范围、深度、成本、规模、风险、未决问题。
- 确认记录：`confirmation.kind`（真实用户为 `USER`，离线示例为 `FIXTURE`）、`decision`、确认文本、确认时间、`input_hashes`。

## 不可违背

1. 不替用户决定范围。必含范围、排除范围与深度必须来自用户明确表达；不确定就提问，不编造。
2. 不把期望写成事实：目标要可检验，范围要可追溯。
3. 用户未确认前不得启动研究、初始化项目或写架构。
4. 确认绑定具体字节：`requirements_payload_sha256` 用去掉根 `confirmation` 后的规范化 JSON 计算；策略哈希用文件原始字节。
5. 不擅自删除必含范围；删减范围必须留下用户决定与理由。
6. Lite 也要真实执行：核心 Claim 验证率固定 1.0，不得为省成本降低阈值。
7. 选择 Deep 档位时须使用 `shared/templates/quality-policy.deep.json` 派生周期根目录 `quality-policy.json`，在 G1 由系统按策略冻结 `deep_report_scope_min_enabled`（默认 `true`）、`deep_scope_consensus_min_enabled`（默认 `false`）、分片规模与成本预算；旁路目录中的同名策略文件不被读取。

## 工作流

遵循[阶段成果复用协议](../anything-roadmap/docs/specs/01-workflow-and-state-machine.md#7-阶段成果复用协议)。接收主控的阶段复用决定。需求与策略已确认且适用时沿用确认记录。收到重新分析需求或扩大范围的请求时产出新基线，等待真实确认。

1. 复述理解：领域/主题/知识点、学习者背景、目标产出与毕业任务（可选写入 `graduation_task` 以便后续二八筛选）、时间预算、语言与版本。
2. 列必含范围（`scope_id` + 描述 + `required`）与排除范围（`excluded_scope` 字符串数组，每项写清排除内容及用户决定理由）。
3. 提出深度、规模档位、风险等级与评审 Profile 建议，并说明成本影响。
4. 列出必须由用户拍板的问题；一次只问真正影响产物的少数几个。
5. 生成 `requirements.json` 与 `quality-policy.json`，请用户确认学习需求摘要；确认后计算并写入 `input_hashes`。
6. 核对两份文件的 `scope_tier` 一致，将确认后的原文件交给编排角色：`python scripts/init_project.py --project <dir> --slug <slug> --title "..." --requirements <requirements.json> --policy <quality-policy.json>`。策略哈希绑定原始字节，交接时不要重新序列化。

## 交接

向研究角色交出：需求文件、必含范围、深度与语言、禁止事项。向架构角色交出：范围清单与时间预算。任何后续变更都必须回到本角色重新确认。

## 参考

- `docs/specs/02-quality-gates-and-scoring.md`、`docs/specs/09-deep-sharded-review.md`
- `shared/schemas/requirements.schema.json`、`shared/schemas/quality-policy.schema.json`

## 资源路径

本文提到的仓库级资源（`scripts/`、`shared/`、`docs/specs/`）都相对「图谱工具根」：

- 开发本仓库时：`skills/anything-roadmap/`（仓库根的 `skills/` 是九个 Skill 的唯一源码位置）。
- 用 `npx skills add` 安装后：`<项目>/.agents/skills/anything-roadmap/`。其余八个技能与它同级，因此 `../anything-roadmap/...` 也指向同一目录。

运行期产物（`requirements.json`、`03-architecture/...`、`05-review/...` 等）始终相对当前 Release Cycle 目录，与安装位置无关。

## 校准职责

按规模模板派生策略（Lite 默认 `OPTIONAL`，Standard/Deep 默认 `BEST_EFFORT`，`HIGH_ASSURANCE` 一律设为 `REQUIRED`）。校准由系统维护，禁止向学习者索取样本、Gold Labels、工具或结果包，也不得因校准环境缺失要求用户重选档位；仅确认学习需求、范围、目标、交付形式及必要的费用/质量取舍。
