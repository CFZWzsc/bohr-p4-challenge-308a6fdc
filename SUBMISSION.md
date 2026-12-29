# 作品说明文档（SUBMISSION.md）

作品代号：`scientific-imrad-manuscript-studio`

## 好任务

在真实科研产出链条中，研究者常需把分散于实验手记、统计汇总表（CSV/TSV/XLSX）、参考文献库（BibTeX）及图注草稿里的多源素材整合为可投稿的 IMRaD 论文初稿。直接调用通用大模型往往陷入四类典型失效：其一，遇到未记录的样本量、试剂参数、基金编号或文献 DOI 时擅自补造；其二，发现文字草稿与数据表口径打架时悄悄抹平或取均值，掩盖真实冲突；其三，输出夹杂防御性开场白、AI 模板腔或粗暴将精确 `p` 值改写为 `p < 0.05`，甚至把观察性相关拔高成绝对因果；其四，产物仅为要点罗列，缺少可追溯原文定位与结构化契约映射，科研人员难以直接复核修订。

本作品聚焦“固定离线多模态科研素材 -> 可直接编辑的高质量 IMRaD 正文 + 全量可回溯证据与契约封包”这一高频科研痛点，明确不联网检索、不伪造缺项、不向评测方喊话，以零幻觉与高可编辑性作为核心价值准则。

## 好作品

为兼顾语言模型的高质量学术行文能力与确定性工程校验的严密性，本技能包采用 **4 模块面向对象干净室架构**（全包均为标准 UTF-8 纯文本，无二进制资源、无符号链接、无缓存目录）：

1. **精简中文指令层（`SKILL.md`）**：全文控制在 70 余行，前 50 行锁定输入输出路径、正向状态判定纪律与四步低轮次流程（`prepare -> read brief -> write paper.md & draft_meta.json -> finalize --autofix`），明确禁止 PDF 渲染器试探、`_probe.pdf` 污染与冗余终端命令，释放全部模型预算用于连贯学术成段写作。
2. **多源摄入与冲突预警模块（`scripts/imrad_draft_studio/source_intake.py`）**：基于标准库与 `try/except ImportError` 安全隔离的可选文档解析器（`fitz`/`pypdf`/`docx`/`openpyxl`），自动解析四种动态 `output_contract` 形态、提取结构化表格、识别跨文件同实体数值分歧、建立允许引文与 DOI 白名单、预检五类规范声明三态并浓缩为 `< 6.5 KB` 的 `writing_brief.md`。
3. **SAMPL 与 M8 守恒终审模块（`scripts/imrad_draft_studio/grounding_auditor.py`）**：采用声明式规则表执行逐字短引核验与无损贴合、虚构 DOI/URL 硬拦截、精确 `p` 值降级检测、不等号极性守恒检查、Hyland 认知限定 vs 因果越界对照、防御性免责声明与 AI 腔筛查及成段比例统计。
4. **双产物发布与无损压紧模块（`scripts/imrad_draft_studio/artifact_publisher.py`）与统一入口（`scripts/run_skill_safe.py`）**：绝不覆写模型撰写的 `paper.md` 正文，自动汇编章节与守恒元数据至 `paper.json`，并以四级无损优先策略确保 `result.json` 严格不超过 `19,500 B` 且完整覆盖契约顶层键与准确状态枚举。

配套提供独立编写的 `references/audit-standards.md`、`examples/usage-walkthrough.md` 及 `environment/resources.yaml`，便于科研团队直接审阅复用。

## 好效果

以下仅报告本机离线实测结果，绝不杜撰线上榜单分数：

- **语法与静态合规校验**：所有 Python 源码通过 `pyflakes` 零告警检查与单体包静态结构扫描（零未受保护可选导入、零字节码残留、零敏感路径或题目编号泄露）。
- **内置五项单元测试**：`run_skill_safe.py selftest` 全量通过，覆盖跨文件数值冲突自动识别、精确 `p` 值降级预警、虚构 DOI 硬拦截、超大 JSON 无损压紧至 `<= 19,500 B` 及正常/缺失/空输入三态处理。
- **三态离线烟测**：在标准示范案例、缺失路径与空对象 `{}` 三种输入状态下均稳定以退出码 `0` 交付结构合法的 `result.json`，并在正常态自动生成 `paper.md` 与 `paper.json`。

**适用前提与局限**：本工作流仅基于本地给定科研材料运行，不访问外部文献数据库核实 DOI；无文本层的纯扫描 PDF 在缺少 OCR 引擎时会诚实标记为不可读；离线环境默认交付可编辑 Markdown 与结构化 JSON，不主动调用外部排版软件渲染 PDF 预览。
