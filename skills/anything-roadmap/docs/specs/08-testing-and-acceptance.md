# 合同检查与分阶段验收

版本：ACTIVE（正式基线）。本文记录确定性回归验证、Schema 校验与交付验收方式；常驻测试集位于仓库根目录 `tests/`，PowerShell 下通过 `.\scripts\dev-python.ps1` 运行并显式隔离缓存目录。

## 1. 常驻确定性验证命令

在仓库根目录执行：

```powershell
.\scripts\dev-python.ps1 -X utf8 -m pytest tests -q -o cache_dir=temp/pytest-cache --basetemp temp/pytest-runs
.\scripts\dev-python.ps1 -X utf8 skills/anything-roadmap/scripts/contract_validator.py schemas
.\scripts\dev-python.ps1 -X utf8 scripts/validate_skill_dist.py --development
.\scripts\dev-python.ps1 -X utf8 scripts/check_calibration.py
```

检查覆盖：全部 21 份 Schema 元校验与离线 `$ref` 解析；核心门禁与业务对象正反用例；C01–C19 跨文件不变量；核心验证率、档位与 Profile、暂停/阻塞恢复、崩溃事务恢复、评分总和与有理数聚合、覆盖遗漏、坏路径、过期哈希、Fixture 冒充生产、Closure Audit 不评分、HTML 渲染与安全、原文导出字节一致、浏览器五视口验收及校准证据。

固定离线夹具与模拟评审不得冒充真实独立评审通过；Schema 正向通过不等于 G3/G4 通过。

## 2. 交付验收条件

必须满足：全部 Schema 可加载且本地 `$ref` 引用完整，正反回归用例通过，`validate_skill_dist.py` 开发/分发/安装校验通过，全部文本为 UTF-8（无 BOM、LF），关键产物绑定当前版本哈希。

需求、策略、架构或正文发生实质变更时，必须重新计算受影响版本并重跑对应门禁，不能沿用旧版输入哈希代表新版已批准。

## 3. 安全与渲染负例矩阵

安全与渲染回归必须持续覆盖：坏 JSON/重复键/非有限数、悬空/重复/成环节点、缺元数据、坏 Claim、无证据核心事实、过期报告、未过 G3 构建、正文遗漏、脚本与 SVG 注入、导出字节变化、非法迁移、错误恢复与旧周期覆盖。独立 LLM 行为演练保留真实输入/输出、版本及人工审查结论，未审查写 `INCONCLUSIVE`；浏览器未执行不能写 `PASS`。

## 4. 独立复验与交付记录

按 `AGENTS.md` 第 6 节执行实现方自验与独立审查官隔离复验。每次评审完成后附带对应结论（`PASS` / `FAIL` / `INCONCLUSIVE`）及可复制的后续提示词。

## 最终报告必填项

校准策略 2.0 的默认配置与强制规则以 [质量规范 · 校准策略 2.0](02-quality-gates-and-scoring.md#校准策略-20) 为权威源。最终交付报告须：

- 从 G3 的 `review.calibration` 逐请求列出模型、策略、状态、原因、证据引用和可信度限制，另列实际评审结论、未关闭缺陷、核心核验及正式验收资格；未执行项写 `NOT_EXECUTED`。
- 区分实际证据等级、最低要求、首次执行与复用，列出四项实测指标或未测原因；回归覆盖跨项目复用、模型或评分变更失效、E1 禁止冒充通过、E2 不得满足高保证、缺授权零调用及宿主记录篡改。
