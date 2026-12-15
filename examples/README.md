# 案例目录

本目录用于存放仓库内生成的正式学习图谱案例，按档位组织为 `examples/<档位>/<案例目录>/`（`Lite`、`Standard` 或 `Deep`）。当前案例目录已清空，待按最新 Skill 与门禁合同重新运行生成。

## 版本与交付布局

- 每个案例独立维护发布索引 `releases/index.json` 与各版本目录 `releases/releases-<版本号>/`；入口脚本支持 `--project <案例根> --release-version <版本>` 或直接传 `--cycle <版本目录>`。
- 正式 HTML 位于发布版本根目录，命名为 `<已确认的案例名称>系统化学习图谱.html`；`06-web/` 保存构建元数据与原始副本，`07-validation/` 保存渲染、浏览器与导出验收证据。
- 发布新版本时保留全部历史交付物与冻结证据的原始字节。交付细则见 [AGENTS.md](../AGENTS.md#4-案例版本与-html-交付硬约束) 与 [07-html-build-and-export.md](../skills/anything-roadmap/docs/specs/07-html-build-and-export.md)。

```text
examples/<档位>/<案例目录>/
├── project.json
└── releases/
    ├── index.json
    └── releases-0.0.1/
        ├── <已确认的案例名称>系统化学习图谱.html   # 发布版本根正式交付 HTML
        ├── quality-policy.json
        ├── manifest.json
        ├── workflow-state.json
        ├── 00-requirements/requirements.json
        ├── 01-research/
        ├── 02-evidence/
        ├── 03-architecture/
        ├── 04-learning-map/learning-map.md
        ├── 05-review/<request-id>/
        ├── 06-web/learning-map.metadata.json
        └── 07-validation/
            ├── render-verification.json
            ├── export-verification.json
            └── degradation-confirmation.json   # 仅降级接受时存在
```

## 新周期判例

新周期的校准策略与保证等级边界遵循 [质量门禁与校准策略 2.0](../skills/anything-roadmap/docs/specs/02-quality-gates-and-scoring.md#校准策略-20)：

- Standard 与 Deep 默认采用 `BEST_EFFORT`：首次运行若校准宿主不可用，保留 `STANDARD_DUAL_REVIEW`，按请求记录 `INCONCLUSIVE` 与具体原因，继续双盲、核心核验和缺陷关闭。High Assurance（`REQUIRED`）同样继续评审，但缺证时不得批准 Markdown。
- 同一模型、推理配置、风险与分类规则下，Standard 与 Deep 可复用单题分类校准（主控优先回查原生会话 E2，高保证须 E3 受信签名）；案例本身的独立评审和核心核验仍须逐次完成。
