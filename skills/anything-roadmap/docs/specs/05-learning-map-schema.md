# Markdown 语法与解析合同

版本：P2-B-1，待 B 确认。[learning-map.schema.json](../../shared/schemas/learning-map.schema.json) 校验解析投影，不把 JSON 投影作为第二份正文正本。真正解析器、渲染器和坏输入测试在 P3 实现。

## 1. 文件与 Front Matter

文件按 UTF-8 保存。文件头由独立一行 `---`、一个严格 JSON 对象、独立一行 `---` 组成；只允许一个根 Front Matter。其字段来自 Schema：图谱/版本/标题、对象类型、scope_level、语言、需求 ID/哈希和架构 ID/哈希。scope_level 为项目 scope_tier 的小写形式。

解析时先记录原始字节、长度、BOM、换行和末尾换行状态，然后再按明确语法处理文本。展示所需的换行规范化不能改变被嵌入和导出的源字节。JSON 拒绝重复键、非有限数和未定义控制字段。

## 2. 节点

每个实际结构节点的 Markdown 标题后紧跟一个 fenced code block，info string 精确为 `roadmap-node`，内容为一个严格 JSON 对象。节点字段见 common `node`；Markdown 中必须额外给出 evidence_ids 和 claim_ids，空集合写 `[]`。

Module、Topic、Knowledge Point 的组织按范围适配；小型单知识点可以直接为根知识点，不补空模块。标题级别、节点类型、父子关系、顺序和批准结构必须一致；普通说明标题不冒充结构节点。Node ID 恰好出现一次，不能重复、遗漏或擅增。

代码围栏内的元数据、Claim 标记样例及普通引用都不能被误识别为实际结构。解析器必须理解围栏和块边界，禁止用几条模糊正则扫描任意正文后宣称解析可靠。

## 3. Claim 块

语法采用提示词第 4.3 节：块首行为 `> [!CLAIM:<claim_id>]`，随后是带 `>` 引用前缀的单段纯文本命题；空行结束块。命题正文不含链接、图片、强调或行内代码。一个块只表达一个可独立验证的命题。

Registry 保存去掉标记和引用前缀后的命题。比较只允许 Unicode NFC、统一换行、首尾空白清理和连续空白折叠；不删标点、不改大小写、不改写意思来掩盖差异。每条最终 Registry Claim 在正文恰好一次，所属 Node、节点 claim_ids 和命题文本全部对应。

正文变化触发源哈希变化，旧评审不能用于新版本；命题发生实质变化还须重新验证来源。知识内容只由 Author 改，Builder 不从 DOM 回写正文。Deep 周期中 Front Matter 的 `scope_level` 取 `"deep"`；正式分片盲评前须执行 `freeze-final-text` 冻结当前正文原始字节及长度到 `05-review/final-text.freeze.json`（任一 A/B 盲评接纳后禁止同周期替换，见 [Deep 分片评审规范](09-deep-sharded-review.md)）。

## 4. P2 示例与 P3 出口

历史 Markdown 合同示例 `temp/tests/contract/fixtures/p2/learning-map.md` 及投影夹具 `learning-map.projection.json` 当前不在工作树中。本轮只验证投影合同与引用关系，没有运行真实 Markdown 解析器或端到端学习图谱生成。

P3 必须测试多行/嵌套围栏、伪造 Claim、重复节点/命题、孤立 Registry、元数据坏 JSON、Front Matter 缺失、非核心正文遗漏与恶意 HTML/链接。正确投影须与原始文件绑定，不能由 Author 单独编造一个合法投影绕过正文检查。
