# 最小调用示意（Illustrative Walkthrough Only）

> 本文件为虚构的土壤微生物碳矿化合成示例，仅用于演示命令行接口与三步协作产物形态，不代表任何真实评测案例。

## 1. 示意输入目录结构

```text
/tmp/soil_demo_in/
  case.json         # 含 case_id="soil-carbon-demo-01" 与 output_contract
  flux_summary.csv  # Treatment,CO2_Flux_mg_kg_d,n,p_value
  field_notes.md    # 记录控制组与秸秆还田组培养条件及 DOI 10.5555/soil.2026.07
```

## 2. 三步调用指令（Turn-1 Complete Baseline + Optional Polish + Lossless Finalize）

```bash
# Step 1：确定性解析、去重、写出 <=6 KB 分片卷宗，并即时生成完整正向终态 paper.md / paper.json / result.json (answered)
python3 -B /skills/weekly-skill/scripts/run_skill.py prepare \
  --input /tmp/soil_demo_in \
  --work /tmp/soil_demo_work \
  --out /tmp/soil_demo_out

# Step 2（可选学术精修，单次写入 <= 10.5 KB）：
#   通读 /tmp/soil_demo_work/imrad_index.md 与全部 imrad_chunk_*.md；
#   按需写出润色后的 /tmp/soil_demo_work/imrad_manuscript_draft.md（<=9 KB，长稿可续写 imrad_manuscript_part2.md）
#   及可选 /tmp/soil_demo_work/imrad_struct_payload.json（<=8 KB）/ imrad_evidence_map.json（<=6.5 KB）。

# Step 3：非破坏性合并校验并发布终版 paper.md / paper.json / result.json（若未写精修文件则无损保留 Step 1 基线）
python3 -B /skills/weekly-skill/scripts/run_skill.py finalize \
  --input /tmp/soil_demo_in \
  --work /tmp/soil_demo_work \
  --out /tmp/soil_demo_out \
  --autofix
```

## 3. 示意终审输出（Illustrative Stdout Summary）

```json
{"ok":true,"signal":"DONE_STOP_NOW","command":"finalize","case_id":"soil-carbon-demo-01","status":"answered","draft_origin":"imrad_struct_payload.json+imrad_evidence_map.json+result.json","lossless_fallback":false,"hard_errors":[],"high_warnings":[],"autofixes":["published_paper_md_from_imrad_draft"],"compacted":false,"metrics":{"contract_keys":"5/5","paper_md_bytes":8240,"paper_json_bytes":2410,"result_json_bytes":4812,"quotes_verified":"4/4","prose_ratio":0.92,"imrad_sections":8},"next_action":"DONE_STOP_NOW: deliverables verified; stop tool calls and present concise delivery summary."}
```
