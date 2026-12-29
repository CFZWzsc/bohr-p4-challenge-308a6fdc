# 最小调用示意（Illustrative Walkthrough Only）

> 本文件为完全虚构的土壤微生物碳矿化合成示例，仅用于演示命令行接口与产物形态，不代表任何真实测试案例。

## 1. 示意输入目录结构

```text
/tmp/soil_demo_in/
  case.json         # 含 case_id="soil-carbon-demo-01" 与 output_contract
  flux_summary.csv  # Treatment,CO2_Flux_mg_kg_d,n,p_value
  field_notes.md    # 记录控制组与秸秆还田组培养条件及 DOI 10.5555/soil.2026.07
```

## 2. 四步调用指令

```bash
# 步骤 1：生成精简写作简报 /tmp/soil_demo_work/writing_brief.md
python3 scripts/run_skill_safe.py prepare \
  --input /tmp/soil_demo_in \
  --work /tmp/soil_demo_work \
  --out /tmp/soil_demo_out

# 步骤 2-3：审阅 writing_brief.md，撰写 /tmp/soil_demo_out/paper.md 与 /tmp/soil_demo_work/draft_meta.json

# 步骤 4：确定性守恒终审、生成 paper.json 与紧凑 result.json (<= 19,500 B)
python3 scripts/run_skill_safe.py finalize \
  --input /tmp/soil_demo_in \
  --work /tmp/soil_demo_work \
  --out /tmp/soil_demo_out \
  --autofix
```

## 3. 示意终审输出（Illustrative Stdout Summary）

```json
{"ok":true,"command":"finalize","case_id":"soil-carbon-demo-01","status":"answered","draft_origin":"draft_meta.json+result.json","hard_errors":[],"high_warnings":[],"autofixes":["status:answered"],"compacted":false,"metrics":{"contract_keys":"5/5","paper_md_bytes":9420,"paper_json_bytes":2310,"result_json_bytes":4812,"quotes_verified":"4/4","prose_ratio":0.92,"imrad_sections":8},"next_action":"DONE: stop tool calls and return concise final delivery summary."}
```
