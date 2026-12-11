# 案例目录

本目录用于存放仓库内生成的正式学习图谱案例，按档位组织为 `examples/<档位>/<案例目录>/`（`Lite`、`Standard` 或 `Deep`）。当前案例目录已清空，待按最新 Skill 与门禁合同重新运行生成。

## 版本与交付布局

- 每个案例独立维护发布索引 `releases/index.json` 与各版本目录 `releases/releases-<版本号>/`；入口脚本支持 `--project <案例根> --release-version <版本>` 或直接传 `--cycle <版本目录>`。
- 正式 HTML 位于发布版本根目录，命名为 `<已确认的案例名称>系统化学习图谱.html`；`06-web/` 保存构建元数据与原始副本，`07-validation/` 保存渲染、浏览器与导出验收证据。
- 发布新版本时保留全部历史交付物与冻结证据的原始字节。交付细则见 [AGENTS.md](../AGENTS.md#4-案例版本与-html-交付硬约束) 与 [07-html-build-and-export.md](../skills/anything-roadmap/docs/specs/07-html-build-and-export.md)。
