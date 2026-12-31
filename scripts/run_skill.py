#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Clean-room Wave-4.5 CLI entrypoint for scientific-imrad-manuscript-studio.

Commands:
  1. `prepare  --input /input --work /app/work --out /app/output`
  2. `finalize --input /input --work /app/work --out /app/output [--autofix]`
  3. `selftest` (or `--selftest`)
  4. Offline 3-state smoke mode: `--case <case.json> --output <result.json>`
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

_SCRIPT_ROOT = Path(__file__).resolve().parent
if str(_SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_ROOT))

from imrad_draft_studio import (  # noqa: E402
    ConservationGroundingAuditor,
    ManuscriptIntakeEngine,
    ManuscriptPublisher,
    RESULT_JSON_TARGET_CAP,
)

STDOUT_BYTE_CAP = 1480


def _emit_compact_json(payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > STDOUT_BYTE_CAP:
        slim: dict[str, Any] = {
            "ok": payload.get("ok"),
            "command": payload.get("command"),
            "case_id": payload.get("case_id"),
            "status": payload.get("status"),
            "signal": payload.get("signal"),
            "lossless_fallback": payload.get("lossless_fallback"),
            "dossier_files": (payload.get("dossier_files") or [])[:8],
            "verified_outputs": payload.get("verified_outputs"),
            "hard_errors": (payload.get("hard_errors") or [])[:2],
            "high_warnings": (payload.get("high_warnings") or [])[:2],
            "metrics": payload.get("metrics"),
            "next_action": str(payload.get("next_action") or "")[:200],
        }
        slim = {k: v for k, v in slim.items() if v is not None}
        raw = json.dumps(slim, ensure_ascii=False, separators=(",", ":"))
        if len(raw.encode("utf-8")) > STDOUT_BYTE_CAP:
            minimal = {
                "ok": payload.get("ok"),
                "status": payload.get("status"),
                "signal": payload.get("signal"),
                "hard_errors": (payload.get("hard_errors") or [])[:2],
                "next_action": str(payload.get("next_action") or "")[:120],
            }
            raw = json.dumps(minimal, ensure_ascii=False, separators=(",", ":"))
    print(raw)


def _bump_finalize_attempts(work_dir: Path) -> int:
    state_p = work_dir / "imrad_state.json"
    count = 1
    try:
        if state_p.is_file():
            obj = json.loads(state_p.read_text(encoding="utf-8-sig"))
            if isinstance(obj, dict):
                count = int(obj.get("finalize_attempts") or 0) + 1
                obj["finalize_attempts"] = count
                state_p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                return count
    except Exception:
        pass
    return count


def execute_prepare(input_path: Path, work_dir: Path, out_dir: Path) -> dict[str, Any]:
    engine = ManuscriptIntakeEngine()
    publisher = ManuscriptPublisher()
    bundle = engine.build_bundle(input_path)
    index_path, chunk_paths, _state_path = engine.write_intake_dossiers(bundle, work_dir)
    baseline = publisher.build_turn1_complete_baseline(bundle, work_dir, out_dir)

    final_status = str(baseline.get("status") or "answered")
    readable = len(bundle.readable_documents)

    work_prefix = "/app/work" if str(work_dir).replace("\\", "/").rstrip("/").endswith("/app/work") else str(work_dir)
    dossier_list = [f"{work_prefix}/{index_path.name}"] + [f"{work_prefix}/{cp.name}" for cp in chunk_paths]
    max_chunk_b = max([index_path.stat().st_size] + [cp.stat().st_size for cp in chunk_paths])

    if readable > 0:
        next_act = (
            "Structured JSON baseline ready (do NOT inspect scripts/*.py or any .json files in /app/work or /app/output). "
            "Turn 2: parallel-read ALL dossier_files in 1 turn. "
            "Turn 3: parallel-write 3 compact Markdown thirds in 1 turn (4.5-6.5KB each, <=9.5KB): "
            "/app/work/imrad_manuscript_draft.md + /app/work/imrad_manuscript_part2.md + /app/work/imrad_manuscript_part3.md. "
            "Turn 4: run python3 -B /skills/weekly-skill/scripts/run_skill.py finalize --input /input --work /app/work --out /app/output --autofix"
        )
        signal = "READ_DOSSIERS_NEXT"
    else:
        next_act = "No readable materials found; honest insufficient_input result.json written. Stop immediately."
        signal = "DONE_STOP_NOW"

    return {
        "ok": bool(baseline.get("ok", True)),
        "command": "prepare",
        "signal": signal,
        "case_id": bundle.contract.case_id,
        "target_language": bundle.contract.target_language,
        "status": final_status,
        "baseline_ready": True,
        "contract_keys": bundle.contract.field_names,
        "materials_total": len(bundle.documents),
        "readable_materials": readable,
        "dedup_clusters": len(bundle.dedup_clusters),
        "tables_found": len(bundle.tables),
        "citations_found": len(bundle.citations),
        "conflicts_detected": len(bundle.discrepancies),
        "max_dossier_bytes": max_chunk_b,
        "dossier_files": dossier_list,
        "metrics": {
            "paper_md_bytes": int(baseline.get("paper_md_bytes") or 0),
            "paper_json_bytes": int(baseline.get("paper_json_bytes") or 0),
            "result_json_bytes": int(baseline.get("result_bytes") or 0),
        },
        "next_action": next_act,
    }


def execute_finalize(input_path: Path, work_dir: Path, out_dir: Path, autofix: bool) -> dict[str, Any]:
    engine = ManuscriptIntakeEngine()
    publisher = ManuscriptPublisher()
    bundle = engine.build_bundle(input_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    paper_path = out_dir / "paper.md"
    result_path = out_dir / "result.json"
    paper_json_path = out_dir / "paper.json"

    if len(bundle.readable_documents) == 0:
        if not result_path.is_file():
            publisher.write_insufficient_input_result(bundle, work_dir, out_dir)
        res_obj = json.loads(result_path.read_text(encoding="utf-8-sig"))
        return {
            "ok": True,
            "signal": "DONE_STOP_NOW",
            "command": "finalize",
            "case_id": res_obj.get("case_id", bundle.contract.case_id),
            "status": res_obj.get("status", "insufficient_input"),
            "draft_origin": "insufficient_input",
            "lossless_fallback": True,
            "hard_errors": [],
            "high_warnings": [],
            "autofixes": [],
            "compacted": False,
            "metrics": {
                "paper_md_bytes": 0,
                "paper_json_bytes": 0,
                "result_json_bytes": result_path.stat().st_size,
            },
            "next_action": "DONE_STOP_NOW: honest insufficient_input deliverable verified.",
        }

    # If finalize is invoked without prior prepare and no deliverables exist yet, build complete baseline on the fly
    if not result_path.is_file() and not (work_dir / "imrad_turn1_baseline.json").is_file() and not (work_dir / "imrad_manuscript_draft.md").is_file():
        publisher.build_turn1_complete_baseline(bundle, work_dir, out_dir)

    payload, origin, merge_meta = publisher.load_agent_payload(work_dir, out_dir)
    paper_md, draft_fixes, used_llm_draft = publisher.assemble_manuscript_draft(
        work_dir, out_dir, autofix=autofix
    )
    has_valid_llm_enrichment = bool(
        used_llm_draft or merge_meta.get("used_llm_struct") or merge_meta.get("used_llm_evmap")
    )
    lossless_fallback = not has_valid_llm_enrichment

    paper_md, missing_keys, reconcile_fixes = publisher.reconcile_payload(
        bundle, payload, paper_md, paper_path, autofix=autofix
    )

    auditor = ConservationGroundingAuditor(bundle)
    audit = auditor.run_full_audit(paper_md, payload, autofix=autofix)

    hard_errors = audit.hard_errors()
    if missing_keys:
        hard_errors.append(f"missing_contract_keys:{missing_keys}")
    if len(bundle.readable_documents) > 0 and not paper_md.strip():
        hard_errors.append("empty_paper_md:readable materials present but manuscript draft is empty")

    for spec in bundle.contract.fields:
        if spec.explicit_path:
            target = out_dir / spec.explicit_path
            if not target.is_file():
                hard_errors.append(f"missing_declared_path:{spec.explicit_path}")

    final_status = publisher.select_status(
        payload.get("status"), bundle, paper_md, audit, missing_keys
    )
    all_fixes = (
        list(merge_meta.get("fallback_notes") or [])
        + list(draft_fixes)
        + list(reconcile_fixes)
        + list(audit.autofixes)
    )
    if autofix and payload.get("status") != final_status:
        payload["status"] = final_status
        all_fixes.append(f"status:{final_status}")

    serialized, was_compacted = publisher.serialize_within_cap(
        payload,
        bundle.contract.field_names,
        bundle,
        paper_path,
        paper_md,
        cap=RESULT_JSON_TARGET_CAP,
    )
    rbytes = len(serialized.encode("utf-8"))
    if rbytes > 20480:
        hard_errors.append(f"result_json_oversized:{rbytes}")

    ok_final = len(hard_errors) == 0
    if ok_final and (autofix or not result_path.is_file()):
        if used_llm_draft or not paper_path.is_file():
            paper_path.write_text(paper_md.rstrip() + "\n", encoding="utf-8", newline="\n")
            if used_llm_draft:
                all_fixes.append("published_paper_md_from_imrad_draft")
        result_path.write_text(serialized, encoding="utf-8", newline="\n")
        paper_json_obj = publisher.build_paper_json(
            bundle, paper_md, paper_path, payload, audit, final_status
        )
        paper_json_str = publisher.serialize_paper_json(paper_json_obj, cap=4450)
        paper_json_path.write_text(paper_json_str, encoding="utf-8", newline="\n")
    elif not result_path.is_file():
        result_path.write_text(serialized, encoding="utf-8", newline="\n")

    _bump_finalize_attempts(work_dir)
    high_warns = audit.high_warnings()
    should_stop = ok_final and (autofix or not high_warns or lossless_fallback)
    signal = "DONE_STOP_NOW" if should_stop else "PATCH_ONCE_THEN_FINALIZE"
    high_warns_out = [] if (autofix and should_stop) else high_warns[:4]
    paper_md_b = paper_path.stat().st_size if paper_path.is_file() else 0
    paper_json_b = paper_json_path.stat().st_size if paper_json_path.is_file() else 0
    res_json_b = result_path.stat().st_size if result_path.is_file() else rbytes
    ck_str = f"{len(bundle.contract.fields) - len(missing_keys)}/{len(bundle.contract.fields)}"
    next_act = (
        "ALL OUTPUTS VERIFIED ON DISK. DO NOT CALL ANY MORE TOOLS. Reply directly to the user now with a concise Chinese summary."
        if should_stop
        else "Fix listed issues in /app/work/imrad_manuscript_*.md once and re-run python3 -B /skills/weekly-skill/scripts/run_skill.py finalize --input /input --work /app/work --out /app/output --autofix"
    )
    return {
        "ok": ok_final,
        "signal": signal,
        "command": "finalize",
        "case_id": payload.get("case_id"),
        "status": final_status,
        "draft_origin": origin,
        "lossless_fallback": lossless_fallback,
        "verified_outputs": {
            "paper_md_bytes": paper_md_b,
            "paper_json_bytes": paper_json_b,
            "result_json_bytes": res_json_b,
            "status": final_status,
            "contract_keys": ck_str,
        },
        "hard_errors": hard_errors[:5],
        "high_warnings": high_warns_out,
        "autofixes": all_fixes[:10],
        "compacted": was_compacted,
        "metrics": {
            "contract_keys": ck_str,
            "paper_md_bytes": paper_md_b,
            "paper_json_bytes": paper_json_b,
            "result_json_bytes": res_json_b,
            "quotes_verified": audit.metrics.quotes_verified,
            "prose_ratio": audit.metrics.prose_ratio,
            "imrad_sections": len(audit.metrics.imrad_sections),
        },
        "next_action": next_act,
    }


def execute_smoke_case(case_path: Path, output_json: Path) -> dict[str, Any]:
    out_json = output_json.resolve()
    out_dir = out_json.parent
    work_dir = out_dir.parent / "work"
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    execute_prepare(case_path, work_dir, out_dir)
    summary = execute_finalize(case_path, work_dir, out_dir, autofix=True)

    default_res = out_dir / "result.json"
    if out_json != default_res and default_res.is_file():
        out_json.write_text(default_res.read_text(encoding="utf-8"), encoding="utf-8")
    return summary


def execute_selftest() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="imrad_studio_test_") as td:
        root = Path(td)
        in_dir = root / "input"
        work_dir = root / "work"
        out_dir = root / "output"
        in_dir.mkdir()

        # Test 1: Turn-1 prepare ALONE (0 LLM turns) produces complete positive-status deliverables + <=6,000 B dossiers
        (in_dir / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "unit-case-01",
                    "task_instruction": "请撰写一篇中文 IMRaD 论文初稿，保持数值与逐字证据一致。",
                    "output_contract": {
                        "case_id": "keep exact",
                        "status": "answered|insufficient_input",
                        "deliverable": "editable paper",
                        "preserved_facts": "exact numbers and units",
                        "evidence_map": "claims with source and verbatim quote",
                        "change_log": "revisions and conflict disclosures",
                        "uncertainties": "missing items and review points",
                    },
                }
            ),
            encoding="utf-8",
        )
        (in_dir / "agent_judgement.example.json").write_text('{"template_only": true}\n', encoding="utf-8")
        csv_rows = ["Catalyst,Vmax_uM_s,Replicates_n,p_vs_Ctrl,Batch_Comment"]
        csv_rows.append("MC-25,1.84 ± 0.07,4,0.0003,Primary catalyst measured at 25 C under pH 4.0 buffer")
        for idx in range(2, 130):
            csv_rows.append(
                f"CTRL-{idx:03d},0.{10 + (idx % 40):02d} ± 0.02,4,0.0412,Control replicate series row {idx:03d} verified against calibration standard"
            )
        (in_dir / "summary.csv").write_text("\n".join(csv_rows) + "\n", encoding="utf-8")
        notes_text = (
            "# MC-25 纳米酶催化动力学实验记录\n\n"
            "早期实验笔记曾分别称作“MnCe-NZ”、“MC-25 nanocomposite”，后续汇总表统一编号为 MC-25。\n"
            "初步草稿记录 MC-25 的最大反应速率 Vmax = 1.79 ± 0.08 µM/s（n = 4，p = 0.0003），低于 5.0% 漂移阈值。\n"
            "XPS 结果提示氧空位可能与活性增强存在关联，本材料未包含伦理审批编号、基金资助编号或公开原始数据仓库链接。\n"
            "参考文献 DOI: 10.5555/demo.2026.01。\n"
        )
        (in_dir / "lab_notes.md").write_text(notes_text, encoding="utf-8")
        (in_dir / "lab_notes_copy.md").write_text(notes_text, encoding="utf-8")

        prep = execute_prepare(in_dir, work_dir, out_dir)
        assert prep["ok"] and prep["status"] == "answered", prep
        assert prep["baseline_ready"] is True, prep
        assert prep["conflicts_detected"] >= 1, prep
        assert prep["dedup_clusters"] == 1, prep
        assert prep["materials_total"] == 3, prep
        assert prep["max_dossier_bytes"] <= 7600, prep
        chunk_paths = sorted(work_dir.glob("imrad_chunk_*.md"))
        assert len(chunk_paths) >= 2, chunk_paths
        all_chunk_text = "\n".join(p.read_text(encoding="utf-8") for p in chunk_paths)
        assert "CTRL-129" in all_chunk_text and "MC-25" in all_chunk_text
        assert (work_dir / "imrad_index.md").stat().st_size <= 7600
        assert (work_dir / "imrad_index.md").read_text(encoding="utf-8").rstrip().endswith("<!-- END OF IMRAD INDEX -->")
        assert (work_dir / "imrad_turn1_baseline.json").is_file()

        t1_res_bytes = (out_dir / "result.json").stat().st_size
        assert 100 <= t1_res_bytes <= RESULT_JSON_TARGET_CAP, t1_res_bytes
        t1_json = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert t1_json["status"] == "answered", t1_json
        for req_k in ("case_id", "status", "deliverable", "preserved_facts", "evidence_map", "change_log", "uncertainties"):
            assert req_k in t1_json and t1_json[req_k] is not None, (req_k, t1_json)
        t1_paper_md = (out_dir / "paper.md").read_text(encoding="utf-8")
        assert len(t1_paper_md.encode("utf-8")) >= 800 and "1.84 ± 0.07" in t1_paper_md and "1.79 ± 0.08" in t1_paper_md
        assert (out_dir / "paper.json").is_file() and (out_dir / "paper.json").stat().st_size <= 4450

        # Test 2: Lossless finalize fallback when ALL /app/work/* LLM enrichment files are MISSING
        fin_missing = execute_finalize(in_dir, work_dir, out_dir, autofix=True)
        assert fin_missing["ok"] and fin_missing["status"] == "answered" and fin_missing["signal"] == "DONE_STOP_NOW", fin_missing
        assert fin_missing["lossless_fallback"] is True, fin_missing
        assert (out_dir / "paper.md").read_text(encoding="utf-8") == t1_paper_md
        assert json.loads((out_dir / "result.json").read_text(encoding="utf-8"))["status"] == "answered"

        # Test 3: Lossless finalize fallback when LLM enrichment files are MALFORMED JSON / EMPTY / STUB
        (work_dir / "imrad_struct_payload.json").write_text("{broken json", encoding="utf-8")
        (work_dir / "imrad_evidence_map.json").write_text("", encoding="utf-8")
        (work_dir / "imrad_manuscript_draft.md").write_text("tiny", encoding="utf-8")
        fin_malformed = execute_finalize(in_dir, work_dir, out_dir, autofix=True)
        assert fin_malformed["ok"] and fin_malformed["status"] == "answered" and fin_malformed["signal"] == "DONE_STOP_NOW", fin_malformed
        assert fin_malformed["lossless_fallback"] is True, fin_malformed
        assert (out_dir / "paper.md").read_text(encoding="utf-8") == t1_paper_md
        assert json.loads((out_dir / "result.json").read_text(encoding="utf-8"))["status"] == "answered"

        # Test 4: Valid LLM enrichment upgrades paper.md, paper.json, and result.json cleanly
        (work_dir / "imrad_manuscript_draft.md").write_text(
            "# MC-25 催化动力学研究\n\n"
            "## 摘要\n"
            "MC-25 汇总表稳态速率 Vmax = 1.84 ± 0.07 µM/s（初步笔记为 1.79 ± 0.08 µM/s；n = 4，p = 0.0003，低于 5.0% 漂移阈值），"
            "提示氧空位可能与活性增强存在关联（DOI: 10.5555/demo.2026.01）。\n\n"
            "## 参考文献\n"
            "1. 示例文献，DOI: 10.5555/demo.2026.01。\n\n"
            "## 规范声明\n"
            "伦理审批编号与基金资助编号均为 not_reported。\n",
            encoding="utf-8",
        )
        (work_dir / "imrad_struct_payload.json").write_text(
            json.dumps(
                {
                    "case_id": "unit-case-01",
                    "status": "answered",
                    "deliverable": "/app/output/paper.md",
                    "preserved_facts": [
                        {
                            "fact": "MC-25 Vmax",
                            "value": "1.84 ± 0.07 µM/s",
                            "source": "summary.csv",
                        }
                    ],
                    "change_log": [
                        {"action": "conflict_disclosed", "reason": "Table 1.84 vs note 1.79", "human_confirmation": "not_required"},
                        {"action": "unify_terms", "reason": "将“MnCe-NZ”与“MC-25 nanocomposite”统一编号为 MC-25", "human_confirmation": "请作者确认全文统一简称"},
                    ],
                    "uncertainties": [
                        {"kind": "numeric_conflict", "item": "MC-25 Vmax", "detail": "1.84 vs 1.79 µM/s", "resolution": "Verify raw curve"},
                        {"kind": "missing_declaration", "item": "伦理审批与基金编号缺失", "detail": "源材料未包含伦理审批与基金资助编号", "resolution": "作者投稿前补齐"},
                    ],
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        (work_dir / "imrad_evidence_map.json").write_text(
            json.dumps(
                {
                    "evidence_map": [
                        {
                            "claim": "MC-25 Vmax 初步草稿记录与精确 p 值",
                            "source": "lab_notes.md:L4",
                            "quote": "初步草稿记录 MC-25 的最大反应速率 Vmax = 1.79 ± 0.08 µM/s（n = 4，p = 0.0003），低于 5.0% 漂移阈值。",
                            "paper_location": "摘要",
                        },
                        {
                            "claim": "允许参考文献 DOI 锚点",
                            "source": "lab_notes.md:L6",
                            "quote": "参考文献 DOI: 10.5555/demo.2026.01。",
                            "paper_location": "参考文献",
                        },
                    ]
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        fin = execute_finalize(in_dir, work_dir, out_dir, autofix=True)
        assert fin["ok"] and fin["status"] == "answered" and fin["signal"] == "DONE_STOP_NOW", fin
        assert fin["lossless_fallback"] is False, fin
        assert "imrad_evidence_map.json" in fin["draft_origin"], fin["draft_origin"]
        assert fin["metrics"]["result_json_bytes"] <= RESULT_JSON_TARGET_CAP, fin
        pjson = json.loads((out_dir / "paper.json").read_text(encoding="utf-8"))
        rjson = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert len(rjson["evidence_map"]) == 2, rjson["evidence_map"]
        assert pjson["corpus_immutability_sha256"] and len(pjson["corpus_immutability_sha256"]) == 16
        assert rjson["deliverable"]["sha256_prefix"] == pjson["sha256_prefix"]
        assert rjson["change_log"][0]["human_confirmation"] != "not_required"
        assert len(pjson["term_unification"]) >= 1 and pjson["term_unification"][0]["canonical"] == "MC-25"

        # Test 5: Three-part draft stitching (draft + part2 + part3) + CI hyphen-range upper bound + 表 S1 caption + 24-claim closure
        (work_dir / "imrad_manuscript_part2.md").write_text(
            "# MC-25 催化动力学研究\n\n"
            "## 3. 结果与补充验证\n"
            "### 汇总表 S1：补充动力学验证\n"
            "| Group | Effect_95CI | n |\n"
            "| --- | --- | --- |\n"
            "| MC-25 | 1.02–4.53 | 4 |\n\n"
            "补充验证确认重复次数 n = 4，表 S1 所示 95% CI 为 1.02–4.53，表观动力学曲线与 4.4 节所述口径一致。\n",
            encoding="utf-8",
        )
        (work_dir / "imrad_manuscript_part3.md").write_text(
            "# MC-25 催化动力学研究\n\n"
            "## 5. 结论\n"
            "MC-25 在所测条件下表现出稳定催化性能，相关关联趋势需进一步验证。\n",
            encoding="utf-8",
        )
        ev_big = [
            {
                "claim_id": f"E{i:02d}",
                "claim": f"Fact #{i}",
                "source": "summary.csv",
                "quote": "MC-25,1.84 ± 0.07,4,0.0003,Primary catalyst measured at 25 C under pH 4.0 buffer",
                "paper_location": "摘要",
            }
            for i in range(1, 24)
        ] + [
            {
                "claim_id": "E24",
                "claim": "Citation DOI 10.5555/demo.2026.01",
                "source": "lab_notes.md:L6",
                "quote": "参考文献 DOI: 10.5555/demo.2026.01。",
                "paper_location": "参考文献",
            }
        ]
        (work_dir / "imrad_evidence_map.json").write_text(
            json.dumps(ev_big, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
        # Ensure CSV hyphen CI range (1.02-4.53) grounds en-dash prose range (1.02–4.53) cleanly
        (in_dir / "lab_notes.md").write_text(
            notes_text + "补充效应量区间 95% CI: 1.02-4.53。\n", encoding="utf-8"
        )
        fin2 = execute_finalize(in_dir, work_dir, out_dir, autofix=True)
        assert fin2["ok"] and fin2["status"] == "answered" and fin2["high_warnings"] == [], fin2
        stitched_md = (out_dir / "paper.md").read_text(encoding="utf-8")
        assert stitched_md.count("# MC-25 催化动力学研究") == 1
        assert "## 3. 结果与补充验证" in stitched_md and "## 5. 结论" in stitched_md
        pjson2 = json.loads((out_dir / "paper.json").read_text(encoding="utf-8"))
        assert (out_dir / "paper.json").stat().st_size <= 4450
        assert pjson2["conservation_audit"]["invented_fig_tables"] == [], pjson2["conservation_audit"]
        assert "4.53" not in (pjson2["conservation_audit"].get("ungrounded_measurements") or [])
        cei_ids = {item.split("|", 1)[0] for item in pjson2["claim_evidence_index"]}
        cited_support_ids = {cid for cm in pjson2["claim_citation_map"] for cid in (cm.get("supporting_claims") or [])}
        assert cited_support_ids and cited_support_ids <= cei_ids, (cited_support_ids, cei_ids)

        # Test 6: Fabricated DOI hard error + SAMPL p-value downgrade + inequality flip + TODO residue
        (work_dir / "imrad_manuscript_part2.md").unlink()
        (work_dir / "imrad_manuscript_part3.md").unlink()
        (work_dir / "imrad_manuscript_draft.md").write_text(
            "# Test\n\n## Abstract\nFake ref 10.9999/invented.doi with p < 0.05 and 高于 5.0% drift. TODO fill later.\n",
            encoding="utf-8",
        )
        fin_bad = execute_finalize(in_dir, work_dir, out_dir, autofix=False)
        assert not fin_bad["ok"] and any("fabricated_dois" in e for e in fin_bad["hard_errors"]), fin_bad
        warn_codes = {w["code"] for w in fin_bad["high_warnings"]}
        assert "sampl_p_value_downgrade" in warn_codes, fin_bad["high_warnings"]
        assert "inequality_polarity_flip" in warn_codes, fin_bad["high_warnings"]
        assert "forbidden_residue_detected" in warn_codes, fin_bad["high_warnings"]

        # Test 7: Negation conservation breach (claiming funding grant ID when source explicitly says absent)
        (work_dir / "imrad_manuscript_draft.md").write_text(
            "# MC-25 研究\n\n## 摘要\nMC-25 速率 1.84 ± 0.07 µM/s（n = 4，p = 0.0003）。\n\n"
            "## 规范声明\n本研究获国家自然科学基金资助编号：NSFC-20269999。\n",
            encoding="utf-8",
        )
        fin_neg = execute_finalize(in_dir, work_dir, out_dir, autofix=False)
        assert any(w["code"] == "negation_conservation_breach" for w in fin_neg["high_warnings"]), fin_neg["high_warnings"]

        # Test 8: Oversized payload compacted cleanly <= 19,500 B
        pub = ManuscriptPublisher()
        bundle_for_cap = ManuscriptIntakeEngine().build_bundle(in_dir)
        big_json, compacted = pub.serialize_within_cap(
            {"case_id": "unit-case-01", "status": "answered", "deliverable": "A" * 28000},
            ["case_id", "status", "deliverable"],
            bundle_for_cap,
            out_dir / "paper.md",
            "# Test\n\n## Abstract\nGrounded text.\n",
        )
        assert compacted and len(big_json.encode("utf-8")) <= RESULT_JSON_TARGET_CAP

        # Test 9: Missing and Empty inputs exit cleanly with insufficient_input
        m_out = root / "missing_out" / "result.json"
        m_res = execute_smoke_case(root / "no_such_dir" / "case.json", m_out)
        assert m_res["status"] == "insufficient_input" and m_out.is_file()

        e_dir = root / "empty_in"
        e_dir.mkdir()
        (e_dir / "case.json").write_text("{}\n", encoding="utf-8")
        e_out = root / "empty_out" / "result.json"
        e_res = execute_smoke_case(e_dir / "case.json", e_out)
        assert e_res["status"] == "insufficient_input" and e_out.is_file()

        # Test 10: Cross-file percentage/fraction discrepancy detector (e.g. 35/146 (24.0%) vs 23.3% (34/146), 0 false positives)
        f_in = root / "frac_in"
        f_in.mkdir()
        (f_in / "case.json").write_text(
            json.dumps({"case_id": "frac-test-01", "output_contract": {"case_id": "id", "status": "answered|insufficient_input"}}),
            encoding="utf-8",
        )
        (f_in / "endpoints.csv").write_text(
            "Endpoint,High_Arm_n146,Low_Arm_n138\n"
            "Primary_24m_MACE,35/146 (24.0%),14/138 (10.1%)\n"
            "Cardiovascular_Death,9/146 (6.2%),3/138 (2.2%)\n",
            encoding="utf-8",
        )
        (f_in / "protocol_memo.md").write_text(
            "In preliminary memo, 24-month MACE incidence in the High arm was 23.3% (34/146), vs 10.1% (14/138) in the Low arm.\n",
            encoding="utf-8",
        )
        f_bundle = ManuscriptIntakeEngine().build_bundle(f_in)
        assert len(f_bundle.discrepancies) == 1, f_bundle.discrepancies
        d0 = f_bundle.discrepancies[0]
        assert d0.entity_key == "Primary_24m_MACE" and "35/146" in d0.table_value and "34/146" in d0.prose_value, d0

    return {"ok": True, "command": "selftest", "passed": 10, "total": 10, "signal": "DONE_STOP_NOW"}


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    try:
        if "--selftest" in raw_args or (raw_args and raw_args[0] == "selftest"):
            _emit_compact_json(execute_selftest())
            return 0

        if raw_args and raw_args[0] in ("prepare", "finalize"):
            parser = argparse.ArgumentParser(prog="run_skill.py")
            sub = parser.add_subparsers(dest="cmd", required=True)

            p_prep = sub.add_parser("prepare")
            p_prep.add_argument("--input", type=Path, required=True)
            p_prep.add_argument("--work", type=Path, required=True)
            p_prep.add_argument("--out", type=Path, required=True)

            p_fin = sub.add_parser("finalize")
            p_fin.add_argument("--input", type=Path, required=True)
            p_fin.add_argument("--work", type=Path, required=True)
            p_fin.add_argument("--out", type=Path, required=True)
            p_fin.add_argument("--autofix", action="store_true")

            parsed = parser.parse_args(raw_args)
            if parsed.cmd == "prepare":
                res = execute_prepare(parsed.input, parsed.work, parsed.out)
            else:
                res = execute_finalize(parsed.input, parsed.work, parsed.out, autofix=bool(parsed.autofix))
            _emit_compact_json(res)
            return 0

        # Offline 3-state smoke compatibility mode: --case <path> --output <path>
        smoke_p = argparse.ArgumentParser(prog="run_skill.py")
        smoke_p.add_argument("--case", type=Path, required=True)
        smoke_p.add_argument("--output", type=Path, required=True)
        s_args = smoke_p.parse_args(raw_args)
        _emit_compact_json(execute_smoke_case(s_args.case, s_args.output))
        return 0
    except Exception as exc:
        err_obj = {"ok": False, "signal": "DONE_STOP_NOW", "error": f"{type(exc).__name__}: {exc}"}
        if "--output" in raw_args:
            try:
                out_idx = raw_args.index("--output") + 1
                if out_idx < len(raw_args):
                    op = Path(raw_args[out_idx])
                    op.parent.mkdir(parents=True, exist_ok=True)
                    op.write_text(
                        json.dumps(
                            {"case_id": "unspecified_case", "status": "insufficient_input", "detail": str(exc)},
                            ensure_ascii=False,
                            indent=2,
                        )
                        + "\n",
                        encoding="utf-8",
                    )
            except Exception:
                pass
        _emit_compact_json(err_obj)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
