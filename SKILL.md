---
name: scientific-imrad-manuscript-studio
description: 科研论文实证写作工作台：预处理科研笔记、汇总表格与参考文献生成结构化写作简报，由模型通读全部原始素材并撰写连贯可改的中文/双语 IMRaD 论文正文与可回溯元数据草稿，再经确定性守恒终审器验证契约闭环、DOI 零虚构、SAMPL 统计保全、去防御免责并交付 paper.json 与 <=19.5 KB 紧凑 result.json。
---

# 科研论文实证写作工作台（IMRaD Draft Studio）

采用“预处理索引简报 + 并行直读原文 + 模型高质量学术成段写作 + 确定性终审封包”协同架构，全程离线运行、零渲染探测，目标 **5–7 轮**一次交付可直接投稿修订的完整学术产物。

## 一、交付契约、语种对齐与运行铁律

- **三项核心产物（`/app/output/`）**：
  1. `paper.md`：模型原创撰写的连贯成段 IMRaD 论文（**单文件精简案例目标 `8–12 KB`，多文件科研数据集目标 `18–22 KB`**），若原始材料未提供作者姓名与单位则在 H1 标题下紧接标注 `**作者**：〔待补：原始材料未提供作者姓名与单位〕`；正文涵盖结构化摘要（丰富案例采用**目的/方法/结果/结论**）、关键词、引言、材料与方法（丰富案例单列 `2.5 表征与方法局限` 与 `2.6 统计分析与数据溯源`，详述 `not_reported` 试剂/仪器/升温速率/多重比较校正及非因果边界）、结果（嵌入逐格对齐源数据的 Markdown 表格；若源材料已提及但未提供 `Table 1` 原表，新增自建汇总表须命名为 `汇总表 S1` 或无编号表，禁冒用 `Table 1`/`表 1`）、讨论（专段交代边界与局限）、结论、简明 `## 图表清单`（汇总各表/图、支撑数据文件及可得状态）、参考文献与完整规范声明。
  2. `paper.json`：由终审器依据 `paper.md`、素材清单与草稿元数据自动汇编的结构化索引（含章节目录、`tables`/`figures` 可得性台账、`claim_evidence_map`、三态声明台账、冲突汇总与守恒审校结果）。
  3. `result.json`（严格 **`<= 19,500 B`**）：原样保留 `case_id`，根层完整覆盖 `output_contract` 全部顶层字段，无 `null`、无 `"unknown"` 占位。
- **语种强制对齐**：只要 `case.json`（`task_instruction`/`output_contract`）或 `task.md` 为中文——**即便素材文件为英文**——`paper.md` 全文须用规范出版级**中文 IMRaD** 撰写，同时在 `evidence_map` 与 `preserved_facts` 的 `quote` 字段中严格保留英文原句逐字原文，绝不意译改写。
- **状态取值纪律**：凡可读材料已完成完整成稿、契约根键齐全且零硬错时，`status` 置为 **`"answered"`**（若契约声明枚举则选最高优先正向值）；严禁因缺伦理/基金/仓储链接或已披露跨文件数值分歧而保守降级为 `"partial"`；仅在输入缺失、空 `{}` 或全无可提取文本层时填 `"insufficient_input"` 或契约负向值。
- **零废轮禁令**：严禁运行 `ls`、`find`、`cat`、`sed`、`wc`、`awk`、`grep`、临时 `python -c` 探针，严禁探测 LaTeX/LibreOffice/字体或生成 `_probe.pdf`；常规流程不读 `scripts/`、`references/`、`examples/`；严禁手写超大 `result.json`（改写紧凑 `/app/work/draft_meta.json` 交终审器合并压紧）。

## 二、四步直达工作流

### 步骤 1 · 预处理素材并产出写作简报
```bash
python3 /skills/weekly-skill/scripts/run_skill_safe.py prepare --input /input --work /app/work --out /app/output
```
确定性解析动态 `output_contract`、`task.md` 及真实科研素材（自动剔除 `*.example.json`/`agent_judgement*.json` 模板），生成 `/app/work/writing_brief.md`（完整保留任务要求、全部允许 DOI 白名单、结构化表格、跨文件 `Mean ± SD` 数值冲突预警、否定感知三态声明预检与 `full_read_files` 直读路径清单），并落盘安全初始 `result.json`。

### 步骤 2 · 单轮通读简报并并行直读全部原始素材
先调用 `read_file` 阅读 `/app/work/writing_brief.md`（末尾带 `<!-- END OF WRITING BRIEF (COMPLETE) -->` 完结标记，无需用 `sed`/`wc`/`tail` 复查行数），同时**在同一轮并行 `read_file`** 简报 `full_read_files` 列出的全部中小型素材文件（总语料 `<= 25 KB` 时全部直读，零细节遗漏）。

### 步骤 3 · 分两次写出 `paper.md` 与高溯源 `draft_meta.json`
1. 首次 `write_file` 单独写出完整连贯成段的 `/app/output/paper.md`（严禁要点堆砌充当正文，严禁与 JSON 同轮合写）。
2. 次次 `write_file` 写出紧凑 `/app/work/draft_meta.json`（控制 `evidence_map` 与 `preserved_facts` 各约 `10–14` 条精炼去重记录，使最终 `result.json` 稳定保持在 `11–13.5 KB` 黄金区间），按高溯源结构填齐契约键：
   - `preserved_facts`：仅填精炼三元组 `{"fact", "value", "source"}`，**切勿在此重复粘贴长段 `quote`**（逐字原句集中保存在 `evidence_map`，避免 `result.json` 体积膨胀）；
   - `evidence_map`：每项采用 `{"claim_id", "claim", "source", "quote", "paper_location"}`——`quote` 须为**完整可自洽的源材料逐字整句或完整 CSV 行**（<= 135 字符，保留原语种与数字，完整覆盖对应 `claim` 涉及的全部实体与数值；须显式原句引用跨文件数值冲突句、缺声明句如“未包含伦理审批编号……”、缺试剂批号句以及 `.bib` 含 DOI 与 `full text not provided` 的完整 `note`，严禁只截 5 个词的标题碎片）；**每条正文引用的 `.bib` 文献均须配有专属记录**；严禁把“无参考文献”等负向缺失断言塞入 `evidence_map`（缺失项仅归入 `uncertainties`、`declarations` 与 `change_log`）；
   - `change_log`：每项含 `{"action", "reason", "human_confirmation"}`——凡涉及缺失数据、跨源冲突或缺失声明，**必须写明具体可执行的作者人工复核步骤**，严禁敷衍填 `"not_required"`；若输入无任何文献 DOI（`allowed_dois == []`），须专条记录“未设编号引文、零 DOI 编造”；
   - `uncertainties`：每项含 `{"kind", "item", "detail", "resolution"}`，涵盖缺失图表内容、未提供全文文献限制、跨文件冲突与缺失声明；
   - `term_unification`（**必填**）：含 `4–8` 条概念级 `{"canonical", "aliases", "scope"}` 映射，统一覆盖样品编号、化合物/体系名称、缩写简称与关键指标口径。

### 步骤 4 · 确定性守恒终审与自动封包
```bash
python3 /skills/weekly-skill/scripts/run_skill_safe.py finalize --input /input --work /app/work --out /app/output --autofix
```
脚本**绝不覆写**模型撰写的 `paper.md` 正文，自动将 `deliverable` 升级为结构化产物描述符、校验根键与逐字短引、拦截虚构 DOI/URL、核查 SAMPL 精确 `p` 值与不等号方向、筛查防御免责与 AI 腔、同步产出无自相矛盾的 `/app/output/paper.json` 并将 `/app/output/result.json` 压紧至 `<= 19,500 B`。回显 `"ok": true` 且 `"high_warnings": []` 时**立即停止工具调用**并输出精炼中文交付总结；若有硬错或高危告警则定点修补一次并重跑。

## 三、学术保真标准与常见边界处置（SAMPL + M8）

1. **SAMPL 定量与统计严密保全**：完整忠实保留样本量 `n`、`Mean ± SD`/`Median [IQR]`、精确双侧 `p` 值（禁将 `p = 0.0003` 或 `p = 0.0387` 降格为 `p < 0.05` 或 `NS`）、`R²`、LOD、效应量、置信区间、单位量纲与不等号方向；未报告统计项记 `not_reported`，不补造、不擅自换算。
2. **引文、DOI 与图表三向闭合**：每条引用与参考文献的作者、年份、期刊、卷期与 DOI 100% 命中输入白名单，未附全文的题录诚实说明局限；仅附定性图注的显微图像绝不臆测粒径或孔径读数。
3. **纯净学术语篇与 Hyland 认知限定**：清除防御性废话开场白、面向评审者的喊话自评及空洞 AI 腔（`delve into`/`plays a pivotal role`/`intricate tapestry`/`it is worth noting that`）；完整保留 Hyland 认知限定语（如“提示可能存在关联”“尚不足以确立直接因果”），绝不将相关性夸大为因果证实。

| 边界情境 | 规范处置动作 | 严禁做法 |
|---|---|---|
| 汇总表与手记 `Mean ± SD` 口径冲突 | 正文主报汇总表并括号加注手记原值，双边出处与可执行复核动作记入 `change_log` 与 `uncertainties` | 静默抹平或自行取均值 |
| 中英文别名或竞争缩写混用 | 全文锁定唯一首选规范名与缩写，`term_unification` 与 `change_log` 完整建账 | 跨章节混用或改动 `quote` 字面 |
| 图注仅有定性描述或未提供表图原文 | 仅转写已知事实，在 `uncertainties` 标注缺项且不臆测数据 | 凭空补写粒径、表格行或曲线读数 |
| 缺伦理/基金/公开数据仓库链接 | 声明节与 `uncertainties` 如实标 `not_reported`，健康成稿维持正向 `status="answered"` | 编造编号或降级 `partial` |
| 无文本层扫描 PDF 或无渲染器 | 诚实标记不可读或预览 `unavailable`，保留可编辑 `paper.md` | 猜测扫描页或探测渲染环境 |

> 扩展核查附表（按需查阅，常规任务免读）：`references/audit-standards.md`。
