# 作品说明文档（SUBMISSION.md）

作品代号：`scientific-imrad-manuscript-studio`

## 好任务

在真实科研产出链条中，研究者常需把分散于实验手记、统计汇总表（CSV/TSV/XLSX）、参考文献库（BibTeX）及图注草稿里的多源素材整合为可投稿的 IMRaD 论文初稿。直接调用通用大模型往往陷入四类典型失效：其一，遇到未记录的样本量、试剂参数、基金编号或文献 DOI 时擅自补造，甚至推翻原文明确声明“未包含伦理/基金编号”的否定事实；其二，发现文字草稿与数据表口径打架时悄悄抹平或取均值，掩盖真实冲突；其三，输出夹杂防御性开场白、AI 模板腔或粗暴将精确 `p` 值改写为 `p < 0.05`，甚至把观察性相关拔高成绝对因果；其四，产物仅为要点罗列，缺少可追溯原文定位与结构化契约映射，科研人员难以直接复核修订。

本作品聚焦“固定离线多模态科研素材 -> 可直接编辑的高质量 IMRaD 正文 + 全量可回溯证据与契约封包”这一高频科研痛点，明确不联网检索、不伪造缺项、不向评测方喊话，以零幻觉、零截断、首轮即完备交付与高可编辑性作为核心价值准则。

## 好作品

为兼顾确定性工程的零失败韧性与语言模型的高质量学术写作能力，本技能包采用 **首轮完整基线 + 可选精修 + 无损兜底终审的三步协作架构** 与 **4 模块面向对象干净室设计**（全包均为标准 UTF-8 纯文本，无二进制资源、无符号链接、无字节码缓存）：

1. **容器无关三步指令层（`SKILL.md`）**：开篇置顶 `prepare -> 读片精修（可选）-> finalize --autofix` 极速路径，统一采用 `/skills/weekly-skill/scripts/run_skill.py` 绝对路径，通常在 4–6 轮内自然收尾，回显 `DONE_STOP_NOW` 即停。
2. **多源无损分片摄入与去重模块（`scripts/imrad_draft_studio/source_intake.py`）**：基于标准库与 `try/except ImportError` 安全隔离的可选文档解析器（`fitz`/`pypdf`/`docx`/`openpyxl`），自动解析动态 `output_contract`、提取 CSV/TSV/Markdown/XLSX 全量表格、执行并查集文件去重与语料 SHA-256 不可变摘要、识别跨文件均值与百分比/分数数值分歧、建立允许引文与 DOI 白名单、预检五类规范声明三态及图表可得性，并将全量内容切分为严格 `<= 6,000 B` 的 `/app/work/imrad_index.md` 与 `/app/work/imrad_chunk_*.md` 无截断可读卷宗。
3. **SAMPL、M8 与否定守恒终审模块（`scripts/imrad_draft_studio/grounding_auditor.py`）**：采用声明式规则表执行逐字短引核验与无损贴合、虚构 DOI/URL 与宿主机私有路径硬拦截、精确 `p` 值降级检测、广谱单位不等号极性守恒、显式缺失声明否定守恒、模板残留（`TODO`/`TBD`/`placeholder`/`None`）与防御免责/AI 腔筛查及成段比例统计。
4. **首轮基线发布与无损兜底终审模块（`scripts/imrad_draft_studio/artifact_publisher.py`）与统一标准入口（`scripts/run_skill.py`）**：首步 `prepare` 即独立完成契约完备、结构连贯的正向终态 `/app/output/paper.md`、`/app/output/paper.json`（`<= 4,450 B`）与 `/app/output/result.json`（`status="answered"`、`<= 19,500 B`），并备份 `/app/work/imrad_turn1_baseline.json`；末步 `finalize --autofix` 无损融合模型在 `/app/work/imrad_*` 写出的精修正文与证据映射，当可选精修缺失、为空或格式异常时自动无损保留首轮正向基线并以退出码 `0` 完结；标准输出严格 `<= 1,480 B` 且顶层 `try/except` 兜底永不非零崩溃。

配套提供独立编写的 `references/audit-standards.md`、`examples/usage-walkthrough.md` 及 `environment/resources.yaml`，便于科研团队直接审阅复用。

## 好效果

以下仅报告本机离线实测结果，绝不杜撰线上榜单分数：

- **语法与静态合规校验**：所有 Python 源码通过 `pyflakes` 零告警检查与单体包静态结构扫描（零未受保护可选导入、零字节码残留、零敏感路径或题目编号泄露）。
- **内置十项单元测试**：`python3 -B /skills/weekly-skill/scripts/run_skill.py --selftest` 全量 10/10 通过，覆盖首轮独立完整正向终态交付（`status="answered"`、全量表格无损分片 `<= 6,000 B` 与并查集去重）、缺失精修文件的无损兜底终审、损坏/空精修文件的无损兜底终审、有效 LLM 精修无损合并升级、双段草稿无缝拼合与 24 条引证闭环、虚构 DOI 硬拦截、精确 `p` 值降级与不等号极性翻转检测、显式缺失声明否定守恒校验、跨文件百分比/分数冲突精准识别、超大 JSON 无损压紧至 `<= 19,500 B` 及缺失/空输入优雅退出。
- **离线多案例实测**：在标准示范案例、缺失路径与空对象 `{}` 输入状态下均稳定以退出码 `0` 交付结构合法的 `result.json`，并在正常态同步发布 `paper.md` 与 `paper.json`。

**适用前提与局限**：本工作流仅基于本地给定科研材料运行，不访问外部文献数据库核实 DOI；无文本层的纯扫描 PDF 在缺少 OCR 引擎时会诚实标记为不可读；离线环境默认交付可编辑 Markdown 与结构化 JSON，不主动调用外部排版软件渲染 PDF 预览。
