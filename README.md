# anything-roadmap

把你想学的领域、主题或知识点，做成一份可评审、可发布、可离线打开的系统化学习图谱。你提供学习目标并确认范围，Agent 负责来源研究、学习结构、正文编写、独立评审和页面验收。

## 安装

可通过 [skills.sh](https://www.skills.sh/) 把九个 Skill 安装到你要使用的项目。在目标项目目录执行：

```bash
npx skills add https://github.com/simba1949/anything-roadmap --skill '*' --copy --yes
```

也可以请 Agent 完成项目级安装并检查九个 Skill 是否可用。生成图谱的环境需要 Python 3.13 和 `jsonschema`。运行真实浏览器验收时，Agent 还需要 Node.js 和本机 Chromium 或 Chrome。正式 HTML 可以直接离线打开。

## 开始使用

在已安装 Skill 的项目中打开 Agent 会话，用自然语言告诉它你想学什么、已有基础、时间预算和希望达到的目标。例如：

> 用 anything-roadmap 帮我学习 Java AQS。我会用 Java 并发工具，但还不能解释同步器的实现。请按 Lite 档为两小时学习设计路线，重点讲独占获取、队列和释放。先给我范围和验收目标，等我确认后开始。

- **Lite** 适合快速建立一个主题的整体认识并完成基础练习。
- **Standard** 适合带证据复核和双独立评审的完整学习图谱。
- **Deep** 适合范围较大、需要分片及全局独立评审的图谱。

Agent 会在需求确认后推进。修订已有图谱时，可以直接说明想保留和重做的内容，例如「保留已批准的正文，只重建并验收离线 HTML」。Agent 会先核对哪些阶段成果可复用。

## 查看成果

打开案例发布版本根目录中的 **`<案例名称>系统化学习图谱.html`**。在页面中先浏览领域全景，再沿学习路径进入模块、知识点和练习。可用页面内的导出功能取回原始 Markdown，或查看同一版本内的 `04-learning-map/learning-map.md`。

仓库的 [案例目录](examples/) 当前已清空，等待新案例交付。

## 项目资料

- [Agent 工作入口](skills/anything-roadmap/SKILL.md) · 九个角色的编排与运行流程
- [AGENTS.md](AGENTS.md) · 仓库治理、项目宪章与交付验收
- [设计日志](docs/design-log/DESIGN-LOG-0.0.1.md) · 设计决策、流程门禁与目录演进
- [许可证](LICENSE)

## 评审保障

图谱生产按档位与保证等级（Lite / Standard / Deep、`STANDARD_ASSURANCE` / `HIGH_ASSURANCE`）匹配单审、双盲或分片双盲，并由系统自动维护分类校准，无需学习者准备样本或环境。

校准策略、保证等级与原生会话回查规则详见 [质量门禁与校准策略 2.0](skills/anything-roadmap/docs/specs/02-quality-gates-and-scoring.md#校准策略-20)。案例本身的独立评审和核心核验仍须逐次完成。
