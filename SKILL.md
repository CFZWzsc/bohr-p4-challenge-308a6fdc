---
name: scientific-imrad-manuscript-studio
description: 面向离线科研素材的 IMRaD 论文写作工作台：第 1 步确定性解析多模态文件并即时生成完备基线与 1–2 个紧凑卷宗；第 2 步并行读片并将完整中文 IMRaD 正文拆为 3 份紧凑 Markdown（每片目标 4.5–7.5 KB）同轮并行写出；第 3 步一键自动拼合并发布 paper.md、paper.json 与 result.json，5–6 轮高效完结。
---

# 科研论文实证写作工作台（IMRaD Draft Studio）

> **5 轮高效闭环流程（严格 `<= 8` 轮 / `< 180s`）**
> 请直接进入读片、同轮并行写出 3 份正文与终审发布，无需查阅 `/skills/weekly-skill/scripts/` 源码或任何 `/app/work/*.json`、`/app/output/*` 文件，以便在 5 轮内（严格 `<= 8` 轮）高效收敛。

| 推荐轮次 | 核心动作 | 说明 |
|---|---|---|
| 第 1 轮 | 运行 `prepare` 命令，一次解析全部 `/input` 材料 | 自动生成完整基线 `result.json`、`paper.json`、`paper.md` 与 1–2 个紧凑卷宗 |
| 第 2 轮 | 并行 `read_file` 读完 `imrad_index.md` 与 `imrad_chunk_*.md` | 共 2–3 个紧凑文件，完整覆盖全部表格、原文、分歧与允许引文 |
| 第 3 轮 | 同轮并行写出 3 份紧凑正文 `draft.md` + `part2.md` + `part3.md` | 每片目标 `4.5–6.5 KB`（严控 `<= 9.5 KB`，安全上限 `10.5 KB`），单次写入 `<= 10.5 KB` 即无需返工 |
| 第 4 轮 | 运行 `finalize --autofix` 自动拼合发布 | 自动按序合并 3 段正文并同步刷新 `paper.json` 与 `result.json`，返回 `DONE_STOP_NOW` |
| 第 5 轮 | 停止一切工具调用，直接回复用户 | 用简洁中文汇报成稿要点与交付路径，全流程 5 轮自然完结 |

## 一、三步极速发布流程

### 第 1 步（首轮直接执行）· 确定性解析与完备基线生成

启动任务后直接运行下述命令，由引擎一次性解析 `/input` 全部科研素材（`.md/.txt/.csv/.tsv/.json/.yaml/.bib/.tex/.ris/.pdf/.docx/.xlsx` 及图片元数据），无需预先浏览 `/input/*`、`SUBMISSION.md` 或自行编写解析脚本：

```bash
python3 -B /skills/weekly-skill/scripts/run_skill.py prepare --input /input --work /app/work --out /app/output
```

该命令即时完成并查集去重、跨文件数值与分数分歧识别、DOI 白名单提取、术语归并与五类声明三态整理，自动写出两套产物：

1. **完备的结构化基线**：在 `/app/output/` 生成已校验的 `result.json`（含 `preserved_facts`、逐字 `evidence_map`、`change_log`、`uncertainties`、`term_unification`，正向终态 `"answered"`；若无可读材料则输出 `"insufficient_input"` 并返回 `"signal": "DONE_STOP_NOW"` 即可直接收尾）、`paper.json`（`<= 4,450 B`）与初始 `paper.md`。
2. **高度紧凑的 1–2 个可读卷宗**：生成 `/app/work/imrad_index.md` 与 `/app/work/imrad_chunk_01.md`（常规素材合入 1 个紧凑卷宗），已无损汇入全部表格全行与原文编号行。

### 第 2 步（1 轮读片 + 1 轮并行三段式写作）· 出版级 IMRaD 正文精修

1. **1 轮并行读片**：根据第 1 步返回的 `dossier_files`，在同一轮内并行调用 `read_file` 一次读完 `/app/work/imrad_index.md` 与 `/app/work/imrad_chunk_*.md`（所有结构化元数据已由第 1 步完整构建，本步**只需聚焦撰写高质量 Markdown 学术正文**，无需读取或手写任何 JSON 文件，也无需查看 `scripts/*.py` 或 `references/*.md`）。
2. **同轮并行写出 3 份紧凑 Markdown（每片目标 4.5–6.5 KB / 约 1,500–2,000 汉字，严控 <= 9.5 KB）**：
   中文 UTF-8 约 3 字节/字。为确保单次写入轻快安全、永不超限，请在同一轮内将完整论文清晰拆为 3 份精炼均衡的 Markdown 并行写出；**每片目标 4.5–6.5 KB（严控 <= 9.5 KB）；只要单次写入 <= 10.5 KB 即无需返工重写，直接运行第 3 步终审**：
   - **第一部分 `/app/work/imrad_manuscript_draft.md`（约 4.5–6.5 KB）**：H1 标题、作者占位（原始材料未提供时紧接标注 `**作者**：〔待补：原始材料未提供作者姓名与单位〕`）、结构化摘要（目的/方法/结果/结论）、关键词、1 引言、2 材料与方法（含未记录参数与非因果边界说明）；
   - **第二部分 `/app/work/imrad_manuscript_part2.md`（约 4.5–6.5 KB）**：3 结果（仅写结果节，含与源表逐格对齐的全部 Markdown 表格与跨文件数值分歧说明，讨论节移入第三部分以防超长）；
   - **第三部分 `/app/work/imrad_manuscript_part3.md`（约 4.5–6.5 KB，严控 <= 9.5 KB）**：4 讨论与局限（精炼阐述机制关联、允许文献衔接与局限性）、5 结论、图表清单、参考文献、规范声明（五类声明三态如实报告）。

### 第 3 步（一键拼合发布并即停）· 自动发布与最终汇报

3 份正文写出完成后，立即运行自动发布命令：

```bash
python3 -B /skills/weekly-skill/scripts/run_skill.py finalize --input /input --work /app/work --out /app/output --autofix
```

该命令是一个零摩擦自动发布器：
- 自动按序将 `/app/work/imrad_manuscript_draft.md`、`imrad_manuscript_part2.md` 与 `imrad_manuscript_part3.md` 无损拼合发布至 `/app/output/paper.md`，并同步刷新 `/app/output/paper.json`（`<= 4,450 B`）与 `/app/output/result.json`（`<= 19,500 B`，保持 `"answered"`）；
- 若未写出可选精修正文，自动无损保留第 1 步完整正向基线产物并以退出码 `0` 完结；
- 标准输出会直接返回 `verified_outputs` 与 `"signal": "DONE_STOP_NOW"`。**收到 `"signal": "DONE_STOP_NOW"` 后立即停止一切工具调用**（无需再读取或校验 `/app/output/*`），直接用简洁中文向用户汇报最终交付成果！

## 二、最终交付产物一览

| 交付文件 | 内容形态 | 自动化保障 |
|---|---|---|
| `/app/output/paper.md` | 完整连贯中文（或目标语种）IMRaD 论文 | 由 `finalize --autofix` 自动按序拼合 3 段正文并保留全部表格 |
| `/app/output/paper.json` | 结构化索引（`<= 4,450 B`） | 自动同步正文 SHA-256、引文章节映射、图表可得性与三态声明 |
| `/app/output/result.json` | 契约结果（`100..19,500 B`） | 自动继承首轮逐字证据与事实清单，健康完稿终态为 `"answered"` |

## 三、出版级 IMRaD 正文写作规范（SAMPL + M8）

1. **语种对齐与连贯段落**：当任务说明采用中文时，即便原始素材为全英文，论文正文亦应采用出版级规范中文连贯成段撰写（全篇以流畅学术段落组织各节，避免以要点列表替代正文）。
2. **表格准确对齐与防冒用**：结果节嵌入与原始 CSV/XLSX 逐格一致的 Markdown 表格；若原稿提及 `Table 1` 但未附原始表，自建汇总表采用独立命名（如 `汇总数据表` 或 `汇总表 S1`），清晰保留 `Table 1` 缺失状态。
3. **SAMPL 统计与不等号保真**：完整保留各组样本量 `n`、`Mean ± SD`/`Median [IQR]`、HR/RR/AUC 与 `95% CI`、精确双侧 `p` 值（保留 `p = 0.0019`、`p = 0.4180` 等原始精度，不简化为 `p < 0.05` 或 `NS`）、`R²`、LOD、量纲单位及 `<`/`≤`/`>`/`≥` 不等号方向；缺失参数标明 `not_reported`。
4. **引文白名单与三态声明**：正文与参考文献仅收录输入 `.bib` 白名单内的作者、年份、期刊、卷期与 DOI，仅附题录摘要者如实标明“未提供全文”；原始材料已提供的伦理审批号准确转写，明确声明缺失的基金编号、数据仓储链接、利益冲突与作者贡献以 `not_reported` 诚实记录。
5. **学术文风与 Hyland 认知限定**：保持客观克制的学术语篇，避免防御性套话、评审喊话、空洞修饰词（`delve into`/`plays a pivotal role`/`intricate tapestry`）与 `TODO`/`TBD`/`placeholder`/`None` 残留；保留 Hyland 认知限定语（“提示可能存在关联”“尚不足以确立直接因果”），区分观察性关联与因果证实。

## 四、常见边界情境处理参考

| 边界情境 | 规范写法 |
|---|---|
| 表格与笔记存在 `Mean ± SD` 或百分比/分数分歧（如 `35/146` vs `34/146`） | 正文主报审核后汇总表数值并括号注明笔记原值，说明定稿前需核对原始记录 |
| 样品代号、材料名称或临床指标缩写混用 | 全文锁定唯一规范名与缩写，在方法节交代统一口径 |
| 图注仅有文字摘要或原始表未导出 | 仅转写已知事实并在图表清单标明可得状态，不推测粒径或逐月风险表人数 |
| 部分声明已报（如伦理审批号）而部分缺报（如基金/仓储链接） | 已报项逐字准确写入，缺报项标为 `not_reported`，正常完稿保持 `"answered"` |
| 无文本层扫描 PDF 或无外部排版渲染器 | 诚实标明不可读或预览 `unavailable`，稳定交付可编辑 Markdown 与 JSON |

> 扩展学术规范说明（常规任务无需读取）：`references/audit-standards.md`。
