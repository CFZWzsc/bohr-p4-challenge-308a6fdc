#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified clean-room CLI entrypoint for scientific-imrad-manuscript-studio.

Supports:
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

STDOUT_BYTE_CAP = 1950


def _emit_compact_json(payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > STDOUT_BYTE_CAP:
        slim = {
            "ok": payload.get("ok"),
            "status": payload.get("status"),
            "case_id": payload.get("case_id"),
            "hard_errors": (payload.get("hard_errors") or [])[:3],
            "high_warnings": (payload.get("high_warnings") or [])[:3],
            "metrics": payload.get("metrics"),
            "next_action": payload.get("next_action"),
        }
        raw = json.dumps(slim, ensure_ascii=False, separators=(",", ":"))
    print(raw)


def execute_prepare(input_path: Path, work_dir: Path, out_dir: Path) -> dict[str, Any]:
    engine = ManuscriptIntakeEngine()
    publisher = ManuscriptPublisher()
    bundle = engine.build_bundle(input_path)
    brief_path, manifest_path = engine.write_intake_artifacts(bundle, work_dir)
    publisher.initialize_safe_skeleton(bundle, out_dir)

    readable = len(bundle.readable_documents)
    next_act = (
        "Read /app/work/writing_brief.md (plus any full_read_files), then write /app/output/paper.md and /app/work/draft_meta.json."
        if readable > 0
        else "No readable materials found; safe insufficient_input result.json written. Stop and report honestly."
    )
    return {
        "ok": True,
        "command": "prepare",
        "case_id": bundle.contract.case_id,
        "contract_keys": bundle.contract.field_names,
        "status_choices": list(bundle.contract.status_choices),
        "materials_total": len(bundle.documents),
        "readable_materials": readable,
        "tables_found": len(bundle.tables),
        "citations_found": len(bundle.citations),
        "conflicts_detected": len(bundle.discrepancies),
        "brief_path": str(brief_path),
        "brief_bytes": brief_path.stat().st_size,
        "manifest_path": str(manifest_path),
        "full_read_files": list(bundle.full_read_files[:6]),
        "next_action": next_act,
    }


def execute_finalize(input_path: Path, work_dir: Path, out_dir: Path, autofix: bool) -> dict[str, Any]:
    engine = ManuscriptIntakeEngine()
    publisher = ManuscriptPublisher()
    bundle = engine.build_bundle(input_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    paper_path = out_dir / "paper.md"
    result_path = out_dir / "result.json"
    paper_json_path = out_dir / "paper.json"

    payload, origin = publisher.load_agent_payload(work_dir, out_dir)
    paper_md = paper_path.read_text(encoding="utf-8-sig", errors="replace") if paper_path.is_file() else ""
    paper_md, missing_keys, reconcile_fixes = publisher.reconcile_payload(
        bundle, payload, paper_md, paper_path, autofix=autofix
    )

    auditor = ConservationGroundingAuditor(bundle)
    audit = auditor.run_full_audit(paper_md, payload, autofix=autofix)

    hard_errors = audit.hard_errors()
    if missing_keys:
        hard_errors.append(f"missing_contract_keys:{missing_keys}")
    if len(bundle.readable_documents) > 0 and not paper_md.strip():
        hard_errors.append("empty_paper_md:readable materials present but paper.md is empty")

    for spec in bundle.contract.fields:
        if spec.explicit_path:
            target = out_dir / spec.explicit_path
            if not target.is_file():
                hard_errors.append(f"missing_declared_path:{spec.explicit_path}")

    final_status = publisher.select_status(
        payload.get("status"), bundle, paper_md, audit, missing_keys
    )
    all_fixes = list(reconcile_fixes) + list(audit.autofixes)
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

    if autofix or not result_path.is_file():
        result_path.write_text(serialized, encoding="utf-8")

    paper_json_obj = publisher.build_paper_json(
        bundle, paper_md, paper_path, payload, audit, final_status
    )
    paper_json_str = publisher.serialize_paper_json(paper_json_obj, cap=4450)
    paper_json_path.write_text(paper_json_str, encoding="utf-8")

    ok_final = len(hard_errors) == 0
    high_warns = audit.high_warnings()
    next_act = (
        "DONE: stop tool calls and return concise final delivery summary."
        if ok_final and not high_warns
        else "Inspect hard_errors/high_warnings, patch once, and re-run finalize --autofix."
    )
    return {
        "ok": ok_final,
        "command": "finalize",
        "case_id": payload.get("case_id"),
        "status": final_status,
        "draft_origin": origin,
        "hard_errors": hard_errors[:6],
        "high_warnings": high_warns[:5],
        "autofixes": all_fixes[:12],
        "compacted": was_compacted,
        "metrics": {
            "contract_keys": f"{len(bundle.contract.fields) - len(missing_keys)}/{len(bundle.contract.fields)}",
            "paper_md_bytes": paper_path.stat().st_size if paper_path.is_file() else 0,
            "paper_json_bytes": paper_json_path.stat().st_size if paper_json_path.is_file() else 0,
            "result_json_bytes": rbytes,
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

    engine = ManuscriptIntakeEngine()
    publisher = ManuscriptPublisher()
    bundle = engine.build_bundle(case_path)
    engine.write_intake_artifacts(bundle, work_dir)

    if len(bundle.readable_documents) > 0:
        publisher.build_offline_smoke_deliverables(bundle, work_dir, out_dir)
        summary = execute_finalize(case_path, work_dir, out_dir, autofix=True)
    else:
        default_res = out_dir / "result.json"
        if default_res.is_file():
            default_res.unlink()
        publisher.initialize_safe_skeleton(bundle, out_dir)
        summary = {
            "ok": True,
            "command": "smoke",
            "case_id": bundle.contract.case_id,
            "status": json.loads(default_res.read_text(encoding="utf-8")).get("status"),
            "readable_materials": 0,
        }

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

        # Test 1: Normal case with Mean±SD conflict, exact p-value, Chinese punctuation next to DOI, negation-aware declarations
        (in_dir / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "unit-case-01",
                    "task_instruction": "请撰写一篇中文 IMRaD 论文初稿，保持数值与逐字证据一致。",
                    "output_contract": {
                        "case_id": "keep exact",
                        "status": "answered|partial|insufficient_input",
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
        (in_dir / "summary.csv").write_text(
            "Catalyst,Vmax_uM_s,Replicates_n,p_vs_Ctrl\nMC-25,1.84 ± 0.07,4,0.0003\n",
            encoding="utf-8",
        )
        (in_dir / "lab_notes.md").write_text(
            "初步草稿记录 MC-25 的最大反应速率 Vmax = 1.79 ± 0.08 µM/s（n = 4，p = 0.0003）。\n"
            "XPS 结果提示氧空位可能与活性增强存在关联，本材料未包含伦理审批编号、基金资助编号或公开原始数据仓库链接。\n"
            "参考文献 DOI: 10.5555/demo.2026.01。\n",
            encoding="utf-8",
        )
        prep = execute_prepare(in_dir, work_dir, out_dir)
        assert prep["ok"] and prep["conflicts_detected"] >= 1, prep
        assert prep["materials_total"] == 2, prep  # agent_judgement.example.json excluded!
        assert prep["brief_bytes"] <= 11500, prep

        (out_dir / "paper.md").write_text(
            "# MC-25 催化动力学研究\n\n"
            "## 摘要\n"
            "MC-25 汇总表稳态速率 Vmax = 1.84 ± 0.07 µM/s（初步笔记为 1.79 ± 0.08 µM/s；n = 4，p = 0.0003），"
            "提示氧空位可能与活性增强存在关联（DOI: 10.5555/demo.2026.01）。\n\n"
            "## 参考文献\n"
            "1. 示例文献，DOI: 10.5555/demo.2026.01。\n\n"
            "## 规范声明\n"
            "伦理审批编号与基金资助编号均为 not_reported。\n",
            encoding="utf-8",
        )
        (work_dir / "draft_meta.json").write_text(
            json.dumps(
                {
                    "case_id": "unit-case-01",
                    "status": "partial",
                    "deliverable": "/app/output/paper.md",
                    "preserved_facts": [
                        {
                            "fact": "MC-25 Vmax",
                            "value": "1.84 ± 0.07 µM/s",
                            "source": "summary.csv",
                            "quote": "MC-25,1.84 ± 0.07,4,0.0003",
                        }
                    ],
                    "evidence_map": [
                        {
                            "claim": "MC-25 Vmax 初步草稿记录与精确 p 值",
                            "source": "lab_notes.md:L1",
                            "quote": "初步草稿记录 MC-25 的最大反应速率 Vmax = 1.79 ± 0.08 µM/s（n = 4，p = 0.0003）。",
                            "paper_location": "摘要",
                        }
                    ],
                    "change_log": [
                        {"action": "conflict_disclosed", "reason": "Table 1.84 vs note 1.79", "human_confirmation": "not_required"},
                        {"action": "avoid_table_reuse", "reason": "未占用编号 Table 1（汇总表 S1），避免与不可用原表冲突", "human_confirmation": "已遵守编号隔离"},
                        {"action": "unify_terms", "reason": "将“MnCe-NZ”与“MC-25 nanocomposite”统一编号为 MC-25", "human_confirmation": "请作者确认全文统一简称"},
                    ],
                    "uncertainties": [
                        {"kind": "numeric_conflict", "item": "MC-25 Vmax", "detail": "1.84 vs 1.79 µM/s", "resolution": "Verify raw curve"},
                        {"kind": "numeric_discrepancy", "item": "Secondary baseline drift", "detail": "Baseline drift discrepancy between runs", "resolution": "Check calibration log"},
                        {"kind": "missing_declaration", "item": "利益冲突（conflict_of_interest）声明缺失", "detail": "源材料未包含利益冲突声明（conflict of interest not reported）", "resolution": "作者在投稿前补充利益冲突声明"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        fin = execute_finalize(in_dir, work_dir, out_dir, autofix=True)
        assert fin["ok"] and fin["status"] == "answered", fin
        assert fin["metrics"]["result_json_bytes"] <= RESULT_JSON_TARGET_CAP, fin
        pjson = json.loads((out_dir / "paper.json").read_text(encoding="utf-8"))
        assert str(pjson["declarations_tristate"]["ethics_approval"]).startswith("not_reported"), pjson["declarations_tristate"]
        assert str(pjson["declarations_tristate"]["funding"]).startswith("not_reported"), pjson["declarations_tristate"]
        assert len(pjson["discrepancies_detected"]) >= 2, pjson["discrepancies_detected"]
        assert not any("利益冲突" in json.dumps(d, ensure_ascii=False) for d in pjson["discrepancies_detected"]), pjson["discrepancies_detected"]
        assert not any("avoid_table_reuse" in json.dumps(d, ensure_ascii=False) for d in pjson["discrepancies_detected"]), pjson["discrepancies_detected"]
        brief_txt = (work_dir / "writing_brief.md").read_text(encoding="utf-8")
        assert brief_txt.rstrip().endswith("<!-- END OF WRITING BRIEF (COMPLETE) -->")
        rjson_raw = (out_dir / "result.json").read_text(encoding="utf-8")
        rjson = json.loads(rjson_raw)
        assert list(rjson.keys())[:7] == ["case_id", "status", "deliverable", "change_log", "uncertainties", "preserved_facts", "evidence_map"], list(rjson.keys())
        assert rjson_raw.index('"change_log"') < 3000 and rjson_raw.index('"uncertainties"') < 4000
        assert isinstance(rjson["deliverable"], dict) and rjson["deliverable"]["type"] == "scientific_manuscript_bundle"
        assert len(rjson["deliverable"]["summary"]) <= 300
        assert rjson["change_log"][0]["human_confirmation"] != "not_required"
        assert rjson["deliverable"]["sha256_prefix"] == pjson["sha256_prefix"]
        assert rjson["deliverable"]["paper_bytes"] == pjson["paper_bytes"]

        # Test 1b: Modify paper.md (including H3 subsection & dotted section ref `4.4 节`) and re-run finalize --autofix
        (out_dir / "paper.md").write_text(
            (out_dir / "paper.md").read_text(encoding="utf-8")
            + "\n### 2.1 子节测试\n补充修订段落：如 4.4 节与 Section 3.2 所述，确认重复次数 n = 4。\n",
            encoding="utf-8",
        )
        fin2 = execute_finalize(in_dir, work_dir, out_dir, autofix=True)
        assert fin2["ok"] and fin2["status"] == "answered", fin2
        assert not any(w["code"] == "ungrounded_measurements" for w in fin2["high_warnings"]), fin2["high_warnings"]
        pjson2 = json.loads((out_dir / "paper.json").read_text(encoding="utf-8"))
        rjson2 = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
        assert (out_dir / "paper.json").stat().st_size <= 4450
        assert len(pjson2["claim_evidence_index"]) > 0, pjson2["claim_evidence_index"]
        sec_blob = " ".join(pjson2["sections"])
        assert "摘要" in sec_blob and "参考文献" in sec_blob and "规范声明" in sec_blob, pjson2["sections"]
        assert "2.1 子节测试" not in sec_blob, pjson2["sections"]
        assert rjson2["deliverable"]["sha256_prefix"] == pjson2["sha256_prefix"], (rjson2["deliverable"], pjson2["sha256_prefix"])
        assert rjson2["deliverable"]["paper_bytes"] == pjson2["paper_bytes"], (rjson2["deliverable"], pjson2["paper_bytes"])
        assert rjson2["deliverable"]["sha256_prefix"] != rjson["deliverable"]["sha256_prefix"]
        assert len(pjson2["claim_citation_map"]) >= 1, pjson2["claim_citation_map"]
        # Verify fallback term_unification recovery from change_log & sentence-boundary summary
        assert len(pjson2["term_unification"]) >= 1 and pjson2["term_unification"][0]["canonical"] == "MC-25", pjson2["term_unification"]
        assert not rjson2["deliverable"]["summary"].endswith("..."), rjson2["deliverable"]["summary"]
        # Test 1c: 24-claim closure when cited claim is E24 (>20) -> MUST remain inside paper.json claim_evidence_index!
        dm_big = json.loads((work_dir / "draft_meta.json").read_text(encoding="utf-8"))
        dm_big["evidence_map"] = [
            {
                "claim_id": f"E{i:02d}",
                "claim": f"Fact #{i}",
                "source": "summary.csv",
                "quote": "MC-25,1.84 ± 0.07,4,0.0003",
                "paper_location": "摘要",
            }
            for i in range(1, 24)
        ] + [
            {
                "claim_id": "E24",
                "claim": "Citation DOI 10.5555/demo.2026.01",
                "source": "lab_notes.md:L3",
                "quote": "参考文献 DOI: 10.5555/demo.2026.01。",
                "paper_location": "参考文献",
            }
        ]
        (work_dir / "draft_meta.json").write_text(json.dumps(dm_big, ensure_ascii=False, indent=2), encoding="utf-8")
        fin3 = execute_finalize(in_dir, work_dir, out_dir, autofix=True)
        assert fin3["ok"] and fin3["status"] == "answered", fin3
        pjson3 = json.loads((out_dir / "paper.json").read_text(encoding="utf-8"))
        assert (out_dir / "paper.json").stat().st_size <= 4450
        cei_ids = {item.split("|", 1)[0] for item in pjson3["claim_evidence_index"]}
        cited_support_ids = {cid for cm in pjson3["claim_citation_map"] for cid in (cm.get("supporting_claims") or [])}
        assert cited_support_ids and cited_support_ids <= cei_ids, (cited_support_ids, cei_ids)

        # Test 2: Fabricated DOI caught as hard error
        (out_dir / "paper.md").write_text(
            "# Test\n\n## Abstract\nFake ref 10.9999/invented.doi with p < 0.05.\n",
            encoding="utf-8",
        )
        fin_bad = execute_finalize(in_dir, work_dir, out_dir, autofix=False)
        assert not fin_bad["ok"] and any("fabricated_dois" in e for e in fin_bad["hard_errors"]), fin_bad
        assert any(w["code"] == "sampl_p_value_downgrade" for w in fin_bad["high_warnings"]), fin_bad

        # Test 3: Oversized payload compacted cleanly <= 19,500 B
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

        # Test 4 & 5: Missing and Empty inputs exit cleanly with insufficient_input
        m_out = root / "missing_out" / "result.json"
        m_res = execute_smoke_case(root / "no_such_dir" / "case.json", m_out)
        assert m_res["status"] == "insufficient_input" and m_out.is_file()

        e_dir = root / "empty_in"
        e_dir.mkdir()
        (e_dir / "case.json").write_text("{}\n", encoding="utf-8")
        e_out = root / "empty_out" / "result.json"
        e_res = execute_smoke_case(e_dir / "case.json", e_out)
        assert e_res["status"] == "insufficient_input" and e_out.is_file()

    return {"ok": True, "command": "selftest", "passed": 5, "total": 5}


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    try:
        if "--selftest" in raw_args or (raw_args and raw_args[0] == "selftest"):
            _emit_compact_json(execute_selftest())
            return 0

        if raw_args and raw_args[0] in ("prepare", "finalize"):
            parser = argparse.ArgumentParser(prog="run_skill_safe.py")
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
        smoke_p = argparse.ArgumentParser(prog="run_skill_safe.py")
        smoke_p.add_argument("--case", type=Path, required=True)
        smoke_p.add_argument("--output", type=Path, required=True)
        s_args = smoke_p.parse_args(raw_args)
        _emit_compact_json(execute_smoke_case(s_args.case, s_args.output))
        return 0
    except Exception as exc:
        err_obj = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        # If --output was supplied in smoke mode, still guarantee valid JSON output on unexpected error
        if "--output" in raw_args:
            try:
                out_idx = raw_args.index("--output") + 1
                if out_idx < len(raw_args):
                    op = Path(raw_args[out_idx])
                    op.parent.mkdir(parents=True, exist_ok=True)
                    op.write_text(
                        json.dumps({"case_id": "unspecified_case", "status": "failed", "detail": str(exc)}, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                    )
            except Exception:
                pass
        _emit_compact_json(err_obj)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
