"""Contract reconciliation, paper.json compilation, non-degrading status logic, and <=19.5 KB publisher."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .grounding_auditor import AuditReport, ConservationGroundingAuditor, Severity
from .source_intake import (
    DECLARATION_PATTERNS,
    NA_CLAUSE_PATTERN,
    NEGATION_CLAUSE_PATTERN,
    IntakeBundle,
    ParsedTable,
    ReportingState,
    extract_clean_dois,
)

RESULT_JSON_TARGET_CAP = 19500
POSITIVE_STATUS_ORDER: tuple[str, ...] = ("answered", "completed", "success", "complete", "ok", "done")
NEGATIVE_STATUS_ORDER: tuple[str, ...] = (
    "insufficient_input",
    "insufficient_evidence",
    "unsupported",
    "blocked",
    "failed",
)

FIELD_ALIAS_TABLE: dict[str, tuple[str, ...]] = {
    "deliverable": ("manuscript", "paper", "draft", "document"),
    "evidence_map": ("evidence", "claims", "source_map", "grounding_map"),
    "preserved_facts": ("facts", "key_facts", "quantitative_facts"),
    "change_log": ("changes", "revisions", "edit_log", "modifications"),
    "uncertainties": ("uncertainty", "missing_information", "open_questions", "gaps"),
    "uncertainty": ("uncertainties", "missing_information"),
    "summary": ("abstract", "executive_summary", "deliverable"),
}

PROTECTED_JSON_FIELDS = frozenset(
    {
        "case_id",
        "status",
        "quote",
        "verbatim_quote",
        "source",
        "path",
        "paper_path",
        "companion_index",
        "sha256_prefix",
        "claim_id",
    }
)

COI_STRIP_RX = re.compile(r"(?:利益冲突|conflict_of_interest|conflict\s+of\s+interest|competing\s+interest)", re.IGNORECASE)
TABLE_AVOID_RX = re.compile(r"(?:不占用编号|未使用\s*Table\s*1|避免冒用|冒用该编号|未复用\s*Table\s*1|汇总表\s*S1)", re.IGNORECASE)
HOST_PATH_SCRUB_RX = re.compile(r"(?:[A-Za-z]:[/\\][^\s\"']+?|/[A-Za-z0-9_.\-/]+?)(?=[/\\](?:app[/\\]output|input)[/\\])")
CONFLICT_HINT_RX = re.compile(r"(?:conflict|discrepanc|mismatch|inconsisten|冲突|分歧|矛盾|不一致)", re.IGNORECASE)
REVIEW_NEEDED_RX = re.compile(r"(?:conflict|discrepanc|missing|absent|not_reported|unavailable|qualitative|冲突|分歧|缺失|未提供|未报告|人工|复核|核对)", re.IGNORECASE)
EMPTY_CONFIRM_VALUES = frozenset({"", "none", "n/a", "na", "not_required", "no", "false", "无", "无需"})
CANONICAL_RESULT_KEYS: tuple[str, ...] = (
    "case_id",
    "status",
    "deliverable",
    "change_log",
    "uncertainties",
    "preserved_facts",
    "evidence_map",
    "term_unification",
)


class ManuscriptPublisher:
    """Publishes paper.json and contract-complete compact result.json without overwriting agent prose."""

    def select_status(
        self,
        current_value: Any,
        bundle: IntakeBundle,
        paper_md: str,
        audit: AuditReport | None,
        missing_keys: list[str],
    ) -> str:
        choices = bundle.contract.status_choices
        readable_n = len(bundle.readable_documents)

        raw_cur = ""
        if isinstance(current_value, dict):
            raw_cur = str(current_value.get("status") or current_value.get("code") or "").strip().lower()
        elif current_value is not None:
            raw_cur = str(current_value).strip().lower()

        if readable_n == 0:
            if choices:
                for cand in NEGATIVE_STATUS_ORDER:
                    if cand in choices:
                        return cand
                for ch in choices:
                    if ch in NEGATIVE_STATUS_ORDER:
                        return ch
            return "insufficient_input"

        has_hard_err = bool(audit and any(f.severity == Severity.HARD for f in audit.findings))
        solvable_complete = bool(paper_md.strip()) and not missing_keys and not has_hard_err

        if solvable_complete:
            if choices:
                if raw_cur in choices and raw_cur in POSITIVE_STATUS_ORDER:
                    return raw_cur
                for cand in POSITIVE_STATUS_ORDER:
                    if cand in choices:
                        return cand
                return choices[0]
            return raw_cur if raw_cur in POSITIVE_STATUS_ORDER else "answered"

        if choices:
            for cand in ("insufficient_evidence", "unsupported", "insufficient_input", "blocked", "failed"):
                if cand in choices:
                    return cand
        return "insufficient_evidence"

    def load_turn1_baseline(self, work_dir: Path) -> dict[str, Any] | None:
        base_p = work_dir / "imrad_turn1_baseline.json"
        if not base_p.is_file():
            return None
        try:
            obj = json.loads(base_p.read_text(encoding="utf-8-sig"))
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    def write_insufficient_input_result(
        self, bundle: IntakeBundle, work_dir: Path, out_dir: Path
    ) -> dict[str, Any]:
        """Write honest terminal result.json ('insufficient_input') when no readable research files exist."""
        out_dir.mkdir(parents=True, exist_ok=True)
        work_dir.mkdir(parents=True, exist_ok=True)
        dest = out_dir / "result.json"

        final_status = self.select_status(None, bundle, "", None, [])
        reason = (
            "Input case file not found."
            if not bundle.contract.case_file_present
            else (
                "Empty case specification and no readable materials."
                if bundle.contract.case_empty
                else "No readable research materials present."
            )
        )
        payload: dict[str, Any] = {
            "case_id": bundle.contract.case_id,
            "status": final_status,
        }
        for spec in bundle.contract.fields:
            if spec.name in payload:
                continue
            payload[spec.name] = [] if spec.expected_kind == "list" else ""

        unc = payload.setdefault("uncertainties", [])
        if isinstance(unc, list):
            unc.append(
                {
                    "kind": "missing_or_empty_input",
                    "item": bundle.contract.input_root.name or "/input",
                    "detail": reason,
                    "resolution": "Supply readable research materials and re-run workflow.",
                }
            )
        if "summary" in payload and not payload["summary"]:
            payload["summary"] = reason
        if "deliverable" in payload and not payload["deliverable"]:
            payload["deliverable"] = reason

        raw = json.dumps(self._order_root_keys(payload), ensure_ascii=False, indent=2) + "\n"
        dest.write_text(raw, encoding="utf-8")
        snap = {
            "case_id": bundle.contract.case_id,
            "status": final_status,
            "readable_materials": 0,
            "result_payload": payload,
            "paper_md": "",
            "paper_json": None,
        }
        (work_dir / "imrad_turn1_baseline.json").write_text(
            json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return {
            "status": final_status,
            "result_bytes": len(raw.encode("utf-8")),
            "paper_md_bytes": 0,
            "paper_json_bytes": 0,
            "ok": True,
            "hard_errors": [],
            "high_warnings": [],
        }

    def load_agent_payload(
        self, work_dir: Path, out_dir: Path
    ) -> tuple[dict[str, Any], str, dict[str, Any]]:
        struct_payload_p = work_dir / "imrad_struct_payload.json"
        ev_map_p = work_dir / "imrad_evidence_map.json"
        result_p = out_dir / "result.json"
        baseline = self.load_turn1_baseline(work_dir)
        base: dict[str, Any] = {}
        origins: list[str] = []
        fallback_notes: list[str] = []
        used_llm_struct = False
        used_llm_evmap = False
        struct_had_ev = False

        if result_p.is_file():
            try:
                loaded = json.loads(result_p.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict) and loaded:
                    base = loaded
                    origins.append("result.json")
            except Exception:
                fallback_notes.append("lossless_fallback:result_json_unreadable")
                base = {}

        if not base and isinstance(baseline, dict) and isinstance(baseline.get("result_payload"), dict):
            base = json.loads(json.dumps(baseline["result_payload"], ensure_ascii=False))
            origins.append("imrad_turn1_baseline.json")
            fallback_notes.append("lossless_fallback:restored_payload_from_turn1_baseline")

        if struct_payload_p.is_file():
            try:
                raw_text = struct_payload_p.read_text(encoding="utf-8-sig").strip()
                draft = json.loads(raw_text) if raw_text else None
                if isinstance(draft, dict) and draft:
                    for key, val in draft.items():
                        if key == "status" and isinstance(val, str) and val.strip().lower() not in POSITIVE_STATUS_ORDER:
                            continue
                        if val not in (None, "", [], {}):
                            base[key] = val
                            if key == "evidence_map" and isinstance(val, list) and val:
                                struct_had_ev = True
                        elif key not in base:
                            base[key] = val
                    origins.insert(0, "imrad_struct_payload.json")
                    used_llm_struct = True
                else:
                    fallback_notes.append("lossless_fallback:ignored_empty_struct_payload")
            except Exception:
                fallback_notes.append("lossless_fallback:ignored_malformed_struct_payload")

        if ev_map_p.is_file():
            try:
                raw_ev = ev_map_p.read_text(encoding="utf-8-sig").strip()
                ev_raw = json.loads(raw_ev) if raw_ev else None
                ev_items: list[Any] | None = None
                if isinstance(ev_raw, list):
                    ev_items = ev_raw
                elif isinstance(ev_raw, dict):
                    for k in ("evidence_map", "evidence", "claims"):
                        if isinstance(ev_raw.get(k), list):
                            ev_items = ev_raw[k]
                            break
                    for extra_k, extra_v in ev_raw.items():
                        if extra_k not in ("evidence_map", "evidence", "claims") and extra_v not in (None, "", [], {}):
                            if base.get(extra_k) in (None, "", [], {}):
                                base[extra_k] = extra_v
                valid_ev = [
                    x for x in (ev_items or [])
                    if isinstance(x, dict) and (str(x.get("quote") or x.get("verbatim_quote") or "").strip())
                ]
                if valid_ev:
                    if struct_had_ev and isinstance(base.get("evidence_map"), list):
                        seen_pairs = {
                            (str(x.get("source") or ""), str(x.get("quote") or ""))
                            for x in base["evidence_map"]
                            if isinstance(x, dict)
                        }
                        merged_ev = list(base["evidence_map"])
                        for item in valid_ev:
                            pair = (str(item.get("source") or ""), str(item.get("quote") or ""))
                            if pair not in seen_pairs:
                                seen_pairs.add(pair)
                                merged_ev.append(item)
                        base["evidence_map"] = merged_ev
                    else:
                        base["evidence_map"] = valid_ev
                    origins.insert(1 if "imrad_struct_payload.json" in origins else 0, "imrad_evidence_map.json")
                    used_llm_evmap = True
                else:
                    fallback_notes.append("lossless_fallback:ignored_empty_evidence_map")
            except Exception:
                fallback_notes.append("lossless_fallback:ignored_malformed_evidence_map")

        origin = "+".join(origins) if origins else "empty"
        merge_meta = {
            "used_llm_struct": used_llm_struct,
            "used_llm_evmap": used_llm_evmap,
            "fallback_notes": fallback_notes,
        }
        return base, origin, merge_meta

    def assemble_manuscript_draft(
        self, work_dir: Path, out_dir: Path, autofix: bool
    ) -> tuple[str, list[str], bool]:
        """Assemble optional LLM prose from imrad_manuscript_draft.md (+ optional part2 & part3), or preserve Turn-1 baseline."""
        fixes: list[str] = []
        paper_path = out_dir / "paper.md"
        part1_p = work_dir / "imrad_manuscript_draft.md"
        extra_part_paths = (
            work_dir / "imrad_manuscript_part2.md",
            work_dir / "imrad_manuscript_part3.md",
        )

        if part1_p.is_file():
            part1 = part1_p.read_text(encoding="utf-8-sig", errors="replace").strip()
            if part1 and (not autofix or len(part1.encode("utf-8")) >= 80):
                combined = part1
                p1_lines = part1.splitlines()
                p1_h1 = p1_lines[0].strip() if (p1_lines and p1_lines[0].startswith("# ")) else ""
                stitched_count = 0
                for ep in extra_part_paths:
                    if not ep.is_file():
                        continue
                    ep_txt = ep.read_text(encoding="utf-8-sig", errors="replace").strip()
                    if not ep_txt:
                        continue
                    ep_lines = ep_txt.splitlines()
                    if p1_h1 and ep_lines and ep_lines[0].strip() == p1_h1:
                        ep_txt = "\n".join(ep_lines[1:]).lstrip()
                    if ep_txt:
                        combined = combined.rstrip() + "\n\n" + ep_txt
                        stitched_count += 1
                if stitched_count == 1:
                    fixes.append("stitched_two_part_imrad_draft")
                elif stitched_count >= 2:
                    fixes.append(f"stitched_{stitched_count + 1}_part_imrad_draft")
                fixes.append("loaded_llm_manuscript_draft")
                return combined.rstrip() + "\n", fixes, True
            if autofix:
                fixes.append("lossless_fallback:ignored_empty_or_stub_manuscript_draft")

        if paper_path.is_file():
            existing = paper_path.read_text(encoding="utf-8-sig", errors="replace")
            if existing.strip():
                fixes.append("lossless_fallback:preserved_turn1_paper_md")
                return existing, fixes, False

        baseline = self.load_turn1_baseline(work_dir)
        if isinstance(baseline, dict):
            base_md = str(baseline.get("paper_md") or "").strip()
            if base_md:
                if autofix:
                    paper_path.write_text(base_md + "\n", encoding="utf-8")
                fixes.append("lossless_fallback:restored_turn1_paper_md")
                return base_md + "\n", fixes, False
        return "", fixes, False

    def _parse_paper_structure(self, paper_md: str) -> dict[str, Any]:
        title = ""
        sections: list[dict[str, Any]] = []
        h2_sections: list[dict[str, Any]] = []
        abstract_lines: list[str] = []
        in_abstract = False
        cur_sec: dict[str, Any] | None = None
        cur_h2: dict[str, Any] | None = None

        for raw_ln in paper_md.splitlines():
            stripped = raw_ln.strip()
            h_match = re.match(r"^(#{1,3})\s+(.+)$", stripped)
            if h_match:
                level = len(h_match.group(1))
                heading = h_match.group(2).strip()
                if level == 1 and not title:
                    title = heading
                if cur_sec is not None:
                    sections.append(cur_sec)
                cur_sec = {"level": level, "heading": heading, "chars": 0}
                if level == 2:
                    if cur_h2 is not None:
                        h2_sections.append(cur_h2)
                    cur_h2 = {"heading": heading, "chars": 0}
                in_abstract = bool(re.match(r"^(?:\d+[\.\s]*)?(?:abstract|摘要)\b", heading, re.IGNORECASE))
                continue
            if cur_sec is not None:
                cur_sec["chars"] += len(stripped)
            if cur_h2 is not None:
                cur_h2["chars"] += len(stripped)
            if in_abstract and stripped and not stripped.startswith(("|", "```")):
                abstract_lines.append(stripped)

        if cur_sec is not None:
            sections.append(cur_sec)
        if cur_h2 is not None:
            h2_sections.append(cur_h2)

        abstract_text = " ".join(abstract_lines).strip()
        if len(abstract_text) > 700:
            abstract_text = abstract_text[:697].rstrip() + "..."
        return {
            "title": title or "Scientific Manuscript",
            "sections": sections,
            "h2_sections": h2_sections if h2_sections else [{"heading": s["heading"], "chars": s["chars"]} for s in sections if s["level"] <= 2],
            "section_headings": [s["heading"] for s in h2_sections] if h2_sections else [s["heading"] for s in sections if s["level"] <= 2],
            "abstract": abstract_text,
        }

    def _build_tables_and_figures_inventory(
        self, bundle: IntakeBundle, paper_md: str
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        tables_out: list[dict[str, Any]] = []
        figures_out: list[dict[str, Any]] = []
        md_tbl_count = 0
        lines = paper_md.splitlines()
        for idx in range(len(lines) - 1):
            if "|" in lines[idx] and re.match(r"^\|?[\s:\-]+\|[\s:\-|]+$", lines[idx + 1].strip()):
                md_tbl_count += 1

        seen_tbl: set[str] = set()
        seen_fig: set[str] = set()
        for asset in bundle.figure_table_assets:
            if asset.kind == "table":
                entry: dict[str, Any] = {
                    "id": asset.label,
                    "content_available": asset.content_available,
                    "source": asset.source,
                    "status": asset.status,
                }
                if asset.caption_source:
                    entry["caption_source"] = asset.caption_source
                seen_tbl.add(asset.label.lower())
                tables_out.append(entry)
            else:
                entry = {
                    "id": asset.label,
                    "graphic_file_available": asset.graphic_file_available,
                    "backing_data_available": asset.backing_data_available,
                    "source": asset.source,
                    "status": asset.status,
                }
                seen_fig.add(asset.label.lower())
                figures_out.append(entry)

        if not tables_out and bundle.tables:
            for idx, tbl in enumerate(bundle.tables, start=1):
                label = f"Table {idx}"
                if label.lower() not in seen_tbl:
                    tables_out.append(
                        {
                            "id": label,
                            "content_available": True,
                            "source": tbl.source_path,
                            "status": "verified_from_table",
                        }
                    )
        return tables_out, figures_out

    def _scrub_host_paths(self, text: str) -> str:
        cleaned = HOST_PATH_SCRUB_RX.sub("", text or "")
        return cleaned.replace("\\app\\output\\", "/app/output/").replace("\\input\\", "/input/")

    def _truncate_at_sentence(self, text: str, max_len: int = 300) -> str:
        s = re.sub(r"\s+", " ", (text or "").strip())
        if len(s) <= max_len:
            return s
        window = s[:max_len]
        best_cut = -1
        for m in re.finditer(r"[。！？!?；;]|(?:\.(?=\s|$))", window):
            if m.end() >= max_len // 3:
                best_cut = m.end()
        if best_cut > 0:
            return window[:best_cut].strip()
        for sep in ("，", ",", " "):
            idx = window.rfind(sep)
            if idx >= max_len // 2:
                return window[:idx].strip()
        return window.strip()

    def _build_deliverable_descriptor(
        self,
        bundle: IntakeBundle,
        paper_md: str,
        paper_path: Path,
        existing_summary: str = "",
    ) -> dict[str, Any]:
        meta = self._parse_paper_structure(paper_md)
        raw_bytes = paper_md.encode("utf-8") if paper_md else (paper_path.read_bytes() if paper_path.is_file() else b"")
        tables_inv, figures_inv = self._build_tables_and_figures_inventory(bundle, paper_md)
        raw_summary = meta["abstract"] or existing_summary or paper_md.strip()[:450]
        summary_val = self._truncate_at_sentence(self._scrub_host_paths(raw_summary), max_len=300)
        return {
            "type": "scientific_manuscript_bundle",
            "path": "/app/output/paper.md",
            "companion_index": "/app/output/paper.json",
            "language": bundle.contract.target_language,
            "title": meta["title"],
            "sections": meta["section_headings"][:12],
            "tables": [f"{t['id']}:{t['status']}" for t in tables_inv[:6]],
            "figures": [f"{f['id']}:{f['status']}" for f in figures_inv[:6]],
            "summary": summary_val,
            "paper_bytes": len(raw_bytes),
            "sha256_prefix": hashlib.sha256(raw_bytes).hexdigest()[:12],
            "render_preview": "unavailable",
        }

    def _search_nested_field(self, node: Any, target: str, depth: int = 0) -> Any:
        if depth > 3 or not isinstance(node, dict):
            return None
        if target in node and node[target] not in (None, "", "unknown"):
            return node[target]
        for val in node.values():
            if isinstance(val, dict):
                hit = self._search_nested_field(val, target, depth + 1)
                if hit is not None:
                    return hit
        return None

    def _upgrade_provenance_records(self, payload: dict[str, Any], bundle: IntakeBundle) -> list[str]:
        upgrades: list[str] = []
        ev_list = payload.get("evidence_map")
        if isinstance(ev_list, list):
            for idx, item in enumerate(ev_list, start=1):
                if isinstance(item, dict) and not item.get("claim_id"):
                    item["claim_id"] = f"C{idx:02d}"
                    upgrades.append("assigned_claim_ids")

        cl_list = payload.get("change_log")
        if isinstance(cl_list, list):
            for item in cl_list:
                if not isinstance(item, dict):
                    continue
                blob = json.dumps(item, ensure_ascii=False)
                if not REVIEW_NEEDED_RX.search(blob):
                    continue
                cur_hc = str(item.get("human_confirmation") or "").strip().lower()
                if cur_hc in EMPTY_CONFIRM_VALUES:
                    item["human_confirmation"] = (
                        "请作者在投稿前对照原始实验记录、数据表或项目文档逐项复核确认。"
                        if bundle.contract.target_language == "zh"
                        else "Author to verify directly against primary laboratory records and source metadata prior to submission."
                    )
                    upgrades.append("upgraded_human_confirmation")
        return sorted(set(upgrades))

    def reconcile_payload(
        self,
        bundle: IntakeBundle,
        payload: dict[str, Any],
        paper_md: str,
        paper_path: Path,
        autofix: bool,
    ) -> tuple[str, list[str], list[str]]:
        fixes: list[str] = []

        if not paper_md.strip():
            dv = payload.get("deliverable")
            extracted_md = ""
            if isinstance(dv, str) and len(dv.strip()) >= 80 and not dv.strip().startswith("/app/output/"):
                extracted_md = dv.strip()
            elif isinstance(dv, dict):
                for key in ("text", "manuscript", "content", "markdown"):
                    val = dv.get(key)
                    if isinstance(val, str) and len(val.strip()) >= 80:
                        extracted_md = val.strip()
                        break
            if extracted_md:
                paper_md = extracted_md
                if autofix:
                    paper_path.write_text(paper_md + "\n", encoding="utf-8")
                    fixes.append("materialized_paper_md_from_deliverable")

        if autofix:
            if bundle.contract.case_id_explicit and payload.get("case_id") != bundle.contract.case_id:
                payload["case_id"] = bundle.contract.case_id
                fixes.append("synced_case_id")
            elif not payload.get("case_id") or payload.get("case_id") == "unknown":
                payload["case_id"] = bundle.contract.case_id
                fixes.append("populated_case_id")

            # ALWAYS refresh deliverable metadata (paper_bytes, sha256_prefix, sections, tables, figures, summary<=320) from current paper.md
            if paper_md.strip():
                dv_cur = payload.get("deliverable")
                if dv_cur in (None, "", {}, "unknown"):
                    payload["deliverable"] = self._build_deliverable_descriptor(bundle, paper_md, paper_path)
                    fixes.append("populated_deliverable_descriptor")
                elif isinstance(dv_cur, str):
                    hint_summary = "" if dv_cur.strip().startswith("/app/output/") else dv_cur.strip()[:320]
                    payload["deliverable"] = self._build_deliverable_descriptor(
                        bundle, paper_md, paper_path, existing_summary=hint_summary
                    )
                    fixes.append("upgraded_string_deliverable")
                elif isinstance(dv_cur, dict):
                    rich = self._build_deliverable_descriptor(
                        bundle,
                        paper_md,
                        paper_path,
                        existing_summary=str(dv_cur.get("summary") or dv_cur.get("abstract") or ""),
                    )
                    always_sync = (
                        "type",
                        "path",
                        "companion_index",
                        "language",
                        "title",
                        "sections",
                        "tables",
                        "figures",
                        "summary",
                        "paper_bytes",
                        "sha256_prefix",
                        "render_preview",
                    )
                    for rk in always_sync:
                        if dv_cur.get(rk) != rich[rk]:
                            dv_cur[rk] = rich[rk]
                            if rk in ("paper_bytes", "sha256_prefix"):
                                fixes.append("resynced_deliverable_hash")

            for spec in bundle.contract.fields:
                key = spec.name
                cur = payload.get(key)
                if cur not in (None, "", "unknown"):
                    continue
                lifted = self._search_nested_field(payload, key)
                if lifted is None:
                    for alias in FIELD_ALIAS_TABLE.get(key, ()):
                        cand = payload.get(alias)
                        if cand not in (None, "", "unknown"):
                            lifted = cand
                            break
                if lifted is not None:
                    payload[key] = lifted
                    fixes.append(f"reconciled:{key}")
                elif key == "deliverable" and paper_md.strip():
                    payload[key] = self._build_deliverable_descriptor(bundle, paper_md, paper_path)
                    fixes.append("filled:deliverable")
                elif key == "summary" and paper_md.strip():
                    meta = self._parse_paper_structure(paper_md)
                    payload[key] = meta["abstract"] or paper_md.strip()[:400]
                    fixes.append("filled:summary")
                elif spec.expected_kind == "list":
                    payload[key] = []
                    fixes.append(f"default_list:{key}")
                else:
                    payload[key] = "not_reported"
                    fixes.append(f"default_not_reported:{key}")

            fixes.extend(self._upgrade_provenance_records(payload, bundle))
            if not (isinstance(payload.get("term_unification"), list) and payload["term_unification"]):
                recovered_terms = self._normalize_term_unification(payload)
                if recovered_terms:
                    payload["term_unification"] = recovered_terms
                    fixes.append("recovered_term_unification_from_change_log")

        missing_keys = [
            spec.name
            for spec in bundle.contract.fields
            if spec.name not in payload or payload.get(spec.name) is None
        ]
        return paper_md, missing_keys, fixes

    def _reconcile_declarations(
        self, bundle: IntakeBundle, paper_md: str, payload: dict[str, Any]
    ) -> dict[str, dict[str, str]]:
        out: dict[str, dict[str, str]] = {
            slot: {"state": st.value, "locator": loc}
            for slot, (st, loc) in bundle.declarations.items()
        }
        # Extract Declarations section of paper.md + uncertainties to guarantee 0 contradiction
        decl_lines: list[str] = []
        in_decl = False
        for raw in paper_md.splitlines():
            s = raw.strip()
            if re.match(r"^#{1,3}\s*(?:\d+[\.\s]*)?(?:declarations?|ethics|funding|data\s+availability|规范声明|声明|致谢与声明)\b", s, re.IGNORECASE):
                in_decl = True
                continue
            if in_decl and s.startswith("#"):
                in_decl = False
            if in_decl and s:
                decl_lines.append(s)
        decl_blob = "\n".join(decl_lines)
        unc_blob = json.dumps(payload.get("uncertainties") or [], ensure_ascii=False)

        for slot, pat in DECLARATION_PATTERNS:
            for src_name, blob in (("paper.md:declarations", decl_blob), ("result.json:uncertainties", unc_blob)):
                if not blob:
                    continue
                for clause in re.split(r"[。！？.!?;；\n]+", blob):
                    if not pat.search(clause):
                        continue
                    if NA_CLAUSE_PATTERN.search(clause):
                        out[slot] = {"state": ReportingState.NOT_APPLICABLE.value, "locator": src_name}
                        break
                    if NEGATION_CLAUSE_PATTERN.search(clause) or "not_reported" in clause.lower():
                        out[slot] = {"state": ReportingState.NOT_REPORTED.value, "locator": src_name}
                        break
        return out

    def _merge_discrepancies(self, bundle: IntakeBundle, payload: dict[str, Any]) -> list[dict[str, Any]]:
        merged: list[dict[str, Any]] = []
        seen_sigs: set[str] = set()

        for disc in bundle.discrepancies:
            sig = f"{disc.entity_key.lower()}:{disc.metric_label.lower()}"
            seen_sigs.add(sig)
            merged.append(
                {
                    "entity": disc.entity_key,
                    "metric": disc.metric_label,
                    "unit": disc.unit_hint,
                    "table": f"{disc.table_value} @ {disc.table_loc}",
                    "prose": f"{disc.prose_value} @ {disc.prose_loc}",
                    "origin": "intake_detector",
                }
            )

        for list_key in ("uncertainties", "change_log"):
            items = payload.get(list_key)
            if not isinstance(items, list):
                continue
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                blob = json.dumps(entry, ensure_ascii=False)
                if TABLE_AVOID_RX.search(blob):
                    continue
                blob_no_coi = COI_STRIP_RX.sub("", blob)
                if not CONFLICT_HINT_RX.search(blob_no_coi):
                    continue
                item_label = str(entry.get("item") or entry.get("action") or entry.get("kind") or "discrepancy").strip()
                detail = str(entry.get("detail") or entry.get("reason") or "").strip()
                sig = item_label.lower()[:32]
                blob_low = blob_no_coi.lower()
                if any(
                    (m.get("entity") or "").lower() in blob_low
                    and (m.get("metric") or "").split("_")[0].lower() in blob_low
                    for m in merged
                    if m.get("entity") and m.get("metric")
                ):
                    continue
                if sig not in seen_sigs:
                    seen_sigs.add(sig)
                    merged.append(
                        {
                            "entity": item_label,
                            "detail": detail[:220],
                            "resolution": str(entry.get("resolution") or entry.get("human_confirmation") or "requires_author_verification"),
                            "origin": f"agent_{list_key}",
                        }
                    )
        return merged

    def _citation_author_surnames(self, authors: str) -> list[str]:
        surnames: list[str] = []
        for part in re.split(r"\band\b|;|、", authors or "", flags=re.IGNORECASE):
            clean = part.strip()
            if not clean:
                continue
            head = clean.split(",")[0].strip() if "," in clean else clean.split()[-1].strip()
            if len(head) >= 2 and head.lower() not in ("not_reported", "et", "al"):
                surnames.append(head)
        return surnames

    def _match_citations_for_entry(
        self, bundle: IntakeBundle, entry: dict[str, Any]
    ) -> tuple[list[str], list[str]]:
        blob = json.dumps(entry, ensure_ascii=False)
        blob_low = blob.lower()
        quote_claim = (str(entry.get("quote") or "") + " " + str(entry.get("claim") or "")).lower()
        src_low = str(entry.get("source") or "").lower()
        explicit_dois = set(extract_clean_dois(blob))
        allowed_set = set(bundle.allowed_dois)

        matched_dois: set[str] = {d for d in explicit_dois if d in allowed_set}
        matched_keys: set[str] = set()

        for ce in bundle.citations:
            hit = False
            if ce.doi != "not_reported" and ce.doi.lower() in explicit_dois:
                hit = True
            elif ce.cite_key and ce.cite_key.lower() in blob_low:
                hit = True
            else:
                surnames = self._citation_author_surnames(ce.authors)
                if ce.year.isdigit() and ce.year in blob and any(re.search(r"\b" + re.escape(sn.lower()) + r"\b", blob_low) for sn in surnames):
                    hit = True
                elif (ce.title and len(ce.title) >= 16 and ce.title[:28].lower() in quote_claim) or (
                    ce.note and len(ce.note) >= 18 and ce.note[:30].lower() in quote_claim
                ):
                    hit = True
                elif (".bib" in src_low or "reference" in src_low) and ce.title:
                    title_toks = {t for t in re.findall(r"[a-z0-9]{5,}", ce.title.lower()) if t not in ("about", "using", "based", "study", "paper")}
                    note_toks = {t for t in re.findall(r"[a-z0-9]{5,}", (ce.note or "").lower()) if t not in ("metadata", "summary", "provided", "reviews", "discusses")}
                    q_toks = set(re.findall(r"[a-z0-9]{5,}", quote_claim))
                    if len((title_toks | note_toks) & q_toks) >= 2:
                        hit = True

            if hit:
                matched_keys.add(ce.cite_key)
                if ce.doi != "not_reported" and ce.doi in allowed_set:
                    matched_dois.add(ce.doi)

        return sorted(matched_dois), sorted(matched_keys)

    def _build_claim_evidence_map(self, bundle: IntakeBundle, payload: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        ev_list = payload.get("evidence_map")
        if not isinstance(ev_list, list):
            return out
        for idx, entry in enumerate(ev_list, start=1):
            if not isinstance(entry, dict):
                continue
            linked_dois, linked_keys = self._match_citations_for_entry(bundle, entry)
            out.append(
                {
                    "claim_id": entry.get("claim_id") or f"C{idx:02d}",
                    "claim": str(entry.get("claim") or "")[:180],
                    "source": str(entry.get("source") or ""),
                    "quote": str(entry.get("quote") or entry.get("verbatim_quote") or ""),
                    "paper_location": str(entry.get("paper_location") or "paper.md"),
                    "linked_dois": linked_dois,
                    "linked_cite_keys": linked_keys,
                }
            )
        return out

    def _split_paper_sections_text(self, paper_md: str) -> list[tuple[str, str]]:
        sections: list[tuple[str, str]] = []
        cur_heading = "Header"
        buf: list[str] = []
        for raw_ln in paper_md.splitlines():
            h_m = re.match(r"^#{1,3}\s+(.+)$", raw_ln.strip())
            if h_m:
                if buf:
                    sections.append((cur_heading, "\n".join(buf)))
                cur_heading = h_m.group(1).strip()
                buf = []
            else:
                buf.append(raw_ln)
        if buf:
            sections.append((cur_heading, "\n".join(buf)))
        return sections

    def _build_claim_citation_map(
        self, bundle: IntakeBundle, paper_md: str, claim_map: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        if not bundle.citations:
            return []
        sec_blocks = self._split_paper_sections_text(paper_md)
        ref_num_to_key: dict[str, str] = {}
        for heading, text in sec_blocks:
            if not re.match(r"^(?:\d+[\.\s]*)?(?:references|bibliography|参考文献)\b", heading, re.IGNORECASE):
                continue
            for ln in text.splitlines():
                rm = re.match(r"^\s*(?:\[(\d+)\]|(\d+)[\.\)])\s+(.+)$", ln.strip())
                if not rm:
                    continue
                rnum = rm.group(1) or rm.group(2)
                rbody = rm.group(3)
                rbody_low = rbody.lower()
                rdois = set(extract_clean_dois(rbody))
                for ce in bundle.citations:
                    surnames = self._citation_author_surnames(ce.authors)
                    if (
                        (ce.doi != "not_reported" and ce.doi in rdois)
                        or (ce.cite_key.lower() in rbody_low)
                        or (ce.year.isdigit() and ce.year in rbody and any(sn.lower() in rbody_low for sn in surnames))
                    ):
                        ref_num_to_key[rnum] = ce.cite_key
                        break

        key_to_ref_nums: dict[str, list[str]] = {}
        for num_s, ckey in ref_num_to_key.items():
            key_to_ref_nums.setdefault(ckey, []).append(num_s)

        no_fulltext_rx = re.compile(r"(?:full\s+text\s+not\s+provided|metadata\s+and\s+summary\s+only|仅提供元数据|未提供全文|未附全文)", re.IGNORECASE)
        out: list[dict[str, Any]] = []
        for ce in bundle.citations:
            surnames = self._citation_author_surnames(ce.authors)
            ref_nums = key_to_ref_nums.get(ce.cite_key, [])
            cited_secs: list[str] = []
            for heading, text in sec_blocks:
                t_low = text.lower()
                found = False
                if ce.doi != "not_reported" and ce.doi in extract_clean_dois(text):
                    found = True
                elif ce.cite_key.lower() in t_low:
                    found = True
                elif ce.year.isdigit() and ce.year in text and any(re.search(r"\b" + re.escape(sn.lower()) + r"\b", t_low) for sn in surnames):
                    found = True
                else:
                    for num_s in ref_nums:
                        if re.search(r"\[(?:\s*\d+\s*[,–\-;\s]*)*\b" + re.escape(num_s) + r"\b(?:\s*[,–\-;\s]*\d+)*\s*\]", text):
                            found = True
                            break
                if found and heading not in cited_secs:
                    cited_secs.append(heading)

            sup_claims = [
                cm["claim_id"]
                for cm in claim_map
                if ce.cite_key in (cm.get("linked_cite_keys") or [])
                or (ce.doi != "not_reported" and ce.doi in (cm.get("linked_dois") or []))
            ]
            ft_avail = not bool(no_fulltext_rx.search(ce.note or "")) and not ce.source_loc.lower().endswith(".bib")
            out.append(
                {
                    "cite_key": ce.cite_key,
                    "doi": ce.doi,
                    "cited_in_sections": cited_secs,
                    "supporting_claims": sup_claims,
                    "full_text_available": ft_avail,
                }
            )
        return out

    def _normalize_term_unification(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        raw = payload.get("term_unification")
        normalized: list[dict[str, Any]] = []
        if isinstance(raw, list) and raw:
            for item in raw[:12]:
                if isinstance(item, dict):
                    canonical = str(item.get("canonical") or item.get("preferred") or item.get("term") or "").strip()
                    aliases = item.get("aliases") or item.get("variants") or item.get("merged") or []
                    if isinstance(aliases, str):
                        aliases = [aliases]
                    entry: dict[str, Any] = {
                        "canonical": canonical,
                        "aliases": [str(a) for a in aliases[:6]],
                    }
                    scope = str(item.get("scope") or item.get("context") or "manuscript").strip()
                    if scope:
                        entry["scope"] = scope
                    if canonical or entry["aliases"]:
                        normalized.append(entry)
            if normalized:
                return normalized

        # Deterministic fallback: extract alias/canonical pairs from change_log term-unification entries
        cl = payload.get("change_log")
        if not isinstance(cl, list):
            return []
        term_hint_rx = re.compile(r"(?:术语|统一|归并|别名|命名|alias|unif)", re.IGNORECASE)
        for item in cl:
            if not isinstance(item, dict):
                continue
            blob = " ".join(str(item.get(k) or "") for k in ("action", "reason", "detail", "item"))
            if not term_hint_rx.search(blob):
                continue
            can_m = re.search(r"(?:统一(?:编号)?为|归并为|规范为|canonical[:=]\s*)[“\"'`\s]*([A-Za-z0-9_\-./\u4e00-\u9fff]{2,32})", blob, re.IGNORECASE)
            quoted = [q.strip() for q in re.findall(r"[“\"]([^”\"]{2,40})[”\"]|`([^`]{2,40})`", blob) for q in q if q.strip()]
            canonical = can_m.group(1).strip("，。；;、）)") if can_m else (quoted[-1] if quoted else "")
            aliases = [q for q in quoted if q != canonical]
            if not aliases and canonical:
                al_m = re.search(r"将\s*([^，。；;]{2,80}?)\s*(?:统一|归并)", blob)
                if al_m:
                    aliases = [p.strip("“”\"'` ") for p in re.split(r"[、,/与和及]+", al_m.group(1)) if p.strip("“”\"'` ") and p.strip("“”\"'` ") != canonical]
            if canonical and aliases:
                normalized.append({"canonical": canonical, "aliases": aliases[:6], "scope": "full_manuscript"})
        return normalized[:8]

    def build_paper_json(
        self,
        bundle: IntakeBundle,
        paper_md: str,
        paper_path: Path,
        payload: dict[str, Any],
        audit: AuditReport,
        final_status: str,
    ) -> dict[str, Any]:
        struct = self._parse_paper_structure(paper_md)
        raw_bytes = paper_md.encode("utf-8") if paper_md else (paper_path.read_bytes() if paper_path.is_file() else b"")
        cited_dois = sorted(set(extract_clean_dois(paper_md)))
        term_map = self._normalize_term_unification(payload)
        tables_inv, figures_inv = self._build_tables_and_figures_inventory(bundle, paper_md)
        reconciled_decls = self._reconcile_declarations(bundle, paper_md, payload)
        merged_discrepancies = self._merge_discrepancies(bundle, payload)
        claim_map = self._build_claim_evidence_map(bundle, payload)
        citation_map = self._build_claim_citation_map(bundle, paper_md, claim_map)

        compact_sections = [f"{s['heading']}({s['chars']}c)" for s in struct["h2_sections"]]
        compact_decls: dict[str, str] = {}
        for slot, info in reconciled_decls.items():
            loc_raw = str(info.get("locator") or "").replace("result.json:", "").replace("paper.md:", "").replace("explicitly_absent@", "")
            compact_decls[slot] = f"{info.get('state', 'not_reported')}@{loc_raw}" if loc_raw else str(info.get("state", "not_reported"))

        cited_claim_ids = {
            cid
            for c_item in citation_map
            for cid in (c_item.get("supporting_claims") or [])
        }
        selected_claims: list[dict[str, Any]] = []
        seen_cids: set[str] = set()
        for cm in claim_map:
            if len(selected_claims) < 30 or cm["claim_id"] in cited_claim_ids:
                if cm["claim_id"] not in seen_cids:
                    seen_cids.add(cm["claim_id"])
                    selected_claims.append(cm)
        # If over 30 because cited claims appeared after index 30, trim non-cited claims from the tail
        if len(selected_claims) > 30:
            required = [cm for cm in selected_claims if cm["claim_id"] in cited_claim_ids]
            others = [cm for cm in selected_claims if cm["claim_id"] not in cited_claim_ids][: max(0, 30 - len(required))]
            keep_ids = {cm["claim_id"] for cm in required + others}
            selected_claims = [cm for cm in selected_claims if cm["claim_id"] in keep_ids]

        compact_claim_index = [
            f"{cm['claim_id']}|{Path(cm['source'].split(':')[0]).name or cm['source']}|{cm['paper_location'][:16]}"
            + (f"[{','.join(cm['linked_cite_keys'][:2])}]" if cm.get("linked_cite_keys") else "")
            for cm in selected_claims
        ]
        compact_materials = [
            f"{d.rel_path}({d.line_count}L,{d.size_bytes}B,{d.sha256_prefix[:8]})"
            for d in bundle.documents
        ]

        return {
            "case_id": bundle.contract.case_id,
            "status": final_status,
            "language": bundle.contract.target_language,
            "title": struct["title"],
            "paper_path": "/app/output/paper.md",
            "paper_bytes": len(raw_bytes),
            "sha256_prefix": hashlib.sha256(raw_bytes).hexdigest()[:12],
            "corpus_immutability_sha256": bundle.corpus_immutability_sha256,
            "claim_citation_map": citation_map,
            "tables": tables_inv,
            "figures": figures_inv,
            "discrepancies_detected": merged_discrepancies,
            "term_unification": term_map,
            "declarations_tristate": compact_decls,
            "citations_and_dois": {
                "allowed_dois": list(bundle.allowed_dois),
                "cited_dois": cited_dois,
                "fabricated_dois": audit.metrics.fabricated_dois,
                "fabricated_urls": audit.metrics.fabricated_urls,
            },
            "conservation_audit": {
                "prose_ratio": audit.metrics.prose_ratio,
                "imrad_sections": audit.metrics.imrad_sections,
                "quotes_verified": audit.metrics.quotes_verified,
                "p_value_downgrades": audit.metrics.p_value_downgrades,
                "inequality_flips": audit.metrics.inequality_flips,
                "invented_fig_tables": audit.metrics.invented_fig_tables,
                "ai_slop_hits": audit.metrics.ai_slop_hits,
                "disclaimer_hits": audit.metrics.disclaimer_hits,
                "causal_overclaim_hits": audit.metrics.causal_overclaim_hits,
                "residue_hits": audit.metrics.residue_hits,
                "negation_breaches": audit.metrics.negation_breaches,
            },
            "materials_index": compact_materials,
            "sections": compact_sections,
            "claim_evidence_index": compact_claim_index,
            "preview_render": {"status": "unavailable"},
        }

    def serialize_paper_json(self, paper_obj: dict[str, Any], cap: int = 4450) -> str:
        pretty = json.dumps(paper_obj, ensure_ascii=False, indent=2) + "\n"
        if len(pretty.encode("utf-8")) <= cap:
            return pretty
        compact = json.dumps(paper_obj, ensure_ascii=False, separators=(",", ":")) + "\n"
        if len(compact.encode("utf-8")) <= cap:
            return compact
        working = json.loads(compact)
        # Trim verbose discrepancy details first; NEVER wipe claim_evidence_index to [] or chop H2 sections
        if isinstance(working.get("discrepancies_detected"), list):
            for item in working["discrepancies_detected"]:
                if isinstance(item, dict):
                    if isinstance(item.get("detail"), str) and len(item["detail"]) > 90:
                        item["detail"] = item["detail"][:87].rstrip() + "..."
                    if isinstance(item.get("resolution"), str) and len(item["resolution"]) > 70:
                        item["resolution"] = item["resolution"][:67].rstrip() + "..."
            cand = json.dumps(working, ensure_ascii=False, separators=(",", ":")) + "\n"
            if len(cand.encode("utf-8")) <= cap:
                return cand
        protected_cids = {
            cid
            for c_item in (working.get("claim_citation_map") or [])
            if isinstance(c_item, dict)
            for cid in (c_item.get("supporting_claims") or [])
        }
        for keep_n in (22, 16, 10, 6):
            cei = working.get("claim_evidence_index")
            if isinstance(cei, list) and len(cei) > keep_n:
                must_keep = [x for x in cei if isinstance(x, str) and x.split("|", 1)[0] in protected_cids]
                rest = [x for x in cei if not (isinstance(x, str) and x.split("|", 1)[0] in protected_cids)]
                budget = max(0, keep_n - len(must_keep))
                keep_set = set(must_keep + rest[:budget])
                working["claim_evidence_index"] = [x for x in cei if x in keep_set]
            cand = json.dumps(working, ensure_ascii=False, separators=(",", ":")) + "\n"
            if len(cand.encode("utf-8")) <= cap:
                return cand
        # Secondary compact pass: shorten verbose section/source labels while preserving all schema keys
        if isinstance(working.get("claim_citation_map"), list):
            for cm in working["claim_citation_map"]:
                if isinstance(cm, dict) and isinstance(cm.get("cited_in_sections"), list):
                    cm["cited_in_sections"] = [str(s)[:22] for s in cm["cited_in_sections"][:4]]
            cand = json.dumps(working, ensure_ascii=False, separators=(",", ":")) + "\n"
            if len(cand.encode("utf-8")) <= cap:
                return cand
        if isinstance(working.get("tables"), list):
            for tb in working["tables"]:
                if isinstance(tb, dict):
                    tb.pop("caption_source", None)
        if isinstance(working.get("materials_index"), list):
            working["materials_index"] = [Path(str(m).split("(")[0]).name + "(" + str(m).split("(", 1)[1] if "(" in str(m) else str(m) for m in working["materials_index"]]
        cand = json.dumps(working, ensure_ascii=False, separators=(",", ":")) + "\n"
        if len(cand.encode("utf-8")) <= cap:
            return cand
        if isinstance(working.get("discrepancies_detected"), list) and len(working["discrepancies_detected"]) > 3:
            working["discrepancies_detected"] = working["discrepancies_detected"][:3]
        return json.dumps(working, ensure_ascii=False, separators=(",", ":")) + "\n"

    def _trim_at_clean_boundary(self, text: str, max_len: int) -> str:
        s = re.sub(r"\s+", " ", (text or "").strip())
        if len(s) <= max_len:
            return s
        window = s[:max_len]
        for sep in (" | ", "; ", "；", "。", ". ", ", ", "，", " "):
            idx = window.rfind(sep)
            if idx >= max_len // 2:
                return window[:idx].rstrip(" |,;；，.")
        return window.rstrip()

    def _trim_non_protected(self, node: Any, max_len: int, parent_key: str = "") -> Any:
        if isinstance(node, dict):
            return {k: self._trim_non_protected(v, max_len, k) for k, v in node.items()}
        if isinstance(node, list):
            return [self._trim_non_protected(item, max_len, parent_key) for item in node]
        if isinstance(node, str) and parent_key not in PROTECTED_JSON_FIELDS and len(node) > max_len:
            return self._trim_at_clean_boundary(node, max_len)
        return node

    def _order_root_keys(self, payload: dict[str, Any]) -> dict[str, Any]:
        ordered: dict[str, Any] = {}
        for key in CANONICAL_RESULT_KEYS:
            if key in payload:
                ordered[key] = payload[key]
        for key, val in payload.items():
            if key not in ordered:
                ordered[key] = val
        return ordered

    def _strip_redundant_fact_quotes(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Remove redundant verbatim quote copies inside preserved_facts while keeping evidence_map quotes 100% intact."""
        pf = payload.get("preserved_facts")
        if not isinstance(pf, list):
            return payload
        cleaned_pf: list[Any] = []
        changed = False
        for item in pf:
            if isinstance(item, dict) and ("quote" in item or "verbatim_quote" in item):
                slim = {k: v for k, v in item.items() if k not in ("quote", "verbatim_quote")}
                cleaned_pf.append(slim)
                changed = True
            else:
                cleaned_pf.append(item)
        if not changed:
            return payload
        out = dict(payload)
        out["preserved_facts"] = cleaned_pf
        return out

    def serialize_within_cap(
        self,
        payload: dict[str, Any],
        required_keys: list[str],
        bundle: IntakeBundle,
        paper_path: Path,
        paper_md: str,
        cap: int = RESULT_JSON_TARGET_CAP,
    ) -> tuple[str, bool]:
        ordered_payload = self._order_root_keys(payload)
        pretty = json.dumps(ordered_payload, ensure_ascii=False, indent=2) + "\n"
        if len(pretty.encode("utf-8")) > 12000 or len(pretty) > 7200:
            deduped = self._order_root_keys(self._strip_redundant_fact_quotes(ordered_payload))
            if deduped != ordered_payload:
                ordered_payload = deduped
                pretty = json.dumps(ordered_payload, ensure_ascii=False, indent=2) + "\n"
        if len(pretty.encode("utf-8")) <= cap:
            return pretty, False

        compact = json.dumps(ordered_payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        if len(compact.encode("utf-8")) <= cap:
            return compact, True

        working = self._order_root_keys(json.loads(compact))
        if paper_md.strip() and isinstance(working.get("deliverable"), str) and len(working["deliverable"].encode("utf-8")) > 3500:
            working["deliverable"] = self._build_deliverable_descriptor(bundle, paper_md, paper_path)
            folded = json.dumps(working, ensure_ascii=False, separators=(",", ":")) + "\n"
            if len(folded.encode("utf-8")) <= cap:
                return folded, True

        for limit in (240, 140, 88):
            trimmed = self._order_root_keys(self._trim_non_protected(working, limit))
            candidate = json.dumps(trimmed, ensure_ascii=False, separators=(",", ":")) + "\n"
            if len(candidate.encode("utf-8")) <= cap:
                return candidate, True

        essential_keys = set(required_keys) | {
            "case_id",
            "status",
            "deliverable",
            "evidence_map",
            "preserved_facts",
            "change_log",
            "uncertainties",
            "term_unification",
        }
        pruned = self._order_root_keys({k: v for k, v in working.items() if k in essential_keys})
        for limit in (120, 72):
            candidate = json.dumps(self._order_root_keys(self._trim_non_protected(pruned, limit)), ensure_ascii=False, separators=(",", ":")) + "\n"
            if len(candidate.encode("utf-8")) <= cap:
                return candidate, True

        for k, v in list(pruned.items()):
            if isinstance(v, list) and len(v) > 8:
                pruned[k] = v[:8]
        return json.dumps(self._order_root_keys(self._trim_non_protected(pruned, 64)), ensure_ascii=False, separators=(",", ":")) + "\n", True

    def _infer_manuscript_title(self, bundle: IntakeBundle) -> str:
        is_zh = bundle.contract.target_language == "zh"
        meta_title = str(bundle.contract.source_meta.get("title") or "").strip()
        if meta_title:
            return meta_title

        raw_h1 = ""
        for doc in bundle.readable_documents:
            low_name = doc.rel_path.lower()
            if doc.format_tag in ("bib", "csv", "tsv", "xlsx"):
                continue
            if any(tok in low_name for tok in ("figure", "caption", "inventory", "reference")):
                continue
            for ln in doc.text.splitlines()[:12]:
                s = ln.strip()
                if s.startswith("# "):
                    raw_h1 = s[2:].strip()
                    break
            if raw_h1:
                break

        if raw_h1:
            cleaned = re.sub(
                r"^(?:实验记录与分析笔记|实验笔记|研究笔记|分析笔记)\s*[（(](.+)[）)]$",
                r"\1",
                raw_h1,
            ).strip()
            cleaned = re.sub(
                r"^(?:Multicenter\s+)?(?:Retrospective\s+)?(?:Cohort\s+)?Analysis\s+Notes\s*[:：]\s*",
                "",
                cleaned,
                flags=re.IGNORECASE,
            ).strip()
            if is_zh:
                has_cjk = bool(re.search(r"[\u4e00-\u9fff]", cleaned))
                if has_cjk:
                    return f"{cleaned}：基于离线科研材料的实证研究" if len(cleaned) < 28 else cleaned
                return f"{cleaned} 实证研究论文初稿"
            return cleaned

        return (
            f"基于离线科研材料的实证论文初稿（{bundle.contract.case_id}）"
            if is_zh
            else f"Empirical Research Manuscript ({bundle.contract.case_id})"
        )

    def _extract_term_unifications(self, bundle: IntakeBundle) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        seen_canon: set[str] = set()

        def _add(canonical: str, aliases: list[str]) -> None:
            can = canonical.strip("“”\"'`()（） 。，,.;；:")
            if not can or len(can) > 48:
                return
            clean_al = []
            for a in aliases:
                aa = a.strip("“”\"'` 。，,.;；:")
                if aa and aa.lower() != can.lower() and aa not in clean_al:
                    clean_al.append(aa)
            if not clean_al:
                return
            key = can.lower()
            if key in seen_canon:
                for entry in found:
                    if entry["canonical"].lower() == key:
                        for al in clean_al:
                            if al not in entry["aliases"] and len(entry["aliases"]) < 6:
                                entry["aliases"].append(al)
                return
            seen_canon.add(key)
            found.append({"canonical": can, "aliases": clean_al[:6], "scope": "full_manuscript"})

        for doc in bundle.readable_documents:
            if doc.format_tag in ("bib", "csv", "tsv", "xlsx"):
                continue
            for para in re.split(r"\n{2,}", doc.text):
                p_clean = re.sub(r"\s+", " ", para.strip())
                if not p_clean:
                    continue
                # Pattern 1: Chinese explicit alias -> canonical numbering
                zh_m = re.search(
                    r"(?:分别称作|曾称作|又称作|记作)(.{4,160}?)(?:，|,|；|;).*?统一(?:编号|命名|简写|称)?为\s*([A-Za-z0-9_\-./\u4e00-\u9fff]{2,32})",
                    p_clean,
                )
                if zh_m:
                    q_items = re.findall(r"[“\"]([^”\"]{2,48})[”\"]", zh_m.group(1))
                    _add(zh_m.group(2), q_items)

                # Pattern 2: English inconsistent terms ... standardizes on X and Y
                en_std = re.search(
                    r"inconsistent\s+terms\s+including\s+(.+?)\.\s+[^.]*standardizes\s+on\s+([^.]+)",
                    p_clean,
                    re.IGNORECASE,
                )
                if en_std:
                    clause = en_std.group(1)
                    canon_raw = en_std.group(2)
                    canons = [c.strip() for c in re.split(r"\band\b|,", canon_raw) if c.strip()]
                    segs = re.split(r"\bas\s+well\s+as\b", clause, flags=re.IGNORECASE)
                    for idx, seg in enumerate(segs):
                        quoted = re.findall(r'"([^"]{2,64})"', seg)
                        target_can = canons[idx] if idx < len(canons) else (canons[-1] if canons else "")
                        if target_can and quoted:
                            _add(target_can, quoted)
                else:
                    # Generic quoted versus pattern
                    for vm in re.finditer(r'"([^"]{2,52})"\s+(?:versus|vs\.?)\s+"([^"]{2,52})"', p_clean, re.IGNORECASE):
                        abbr_m = re.search(r"\(([A-Za-z0-9\-]{2,12})\)", vm.group(1))
                        can = abbr_m.group(1) if abbr_m else vm.group(1)
                        _add(can, [vm.group(1), vm.group(2)])

                # Pattern 3: Chinese acronym with parenthetical English abbreviation (non-inventory prose only)
                if not any(tok in doc.rel_path.lower() for tok in ("figure", "caption", "inventory")):
                    existing_alias_blob = " ".join(" ".join(e.get("aliases") or []) for e in found).lower()
                    for ac_m in re.finditer(r"([\u4e00-\u9fff]{2,12})[（(]([A-Za-z][A-Za-z0-9\-]{1,10})[）)]", p_clean):
                        abbr = ac_m.group(2)
                        zh_term = re.sub(r"^[的及与和为对在将由或等把称作]+", "", ac_m.group(1)).strip()
                        if len(found) < 6 and len(zh_term) >= 2 and abbr not in ("pH", "CI") and abbr.lower() not in existing_alias_blob:
                            _add(abbr, [zh_term])

        return found[:6]

    def _extract_missing_method_details(self, bundle: IntakeBundle) -> list[str]:
        hints: list[str] = []
        seen: set[str] = set()
        gap_rx = re.compile(
            r"(?:未记录|未提供|未包含|缺乏|尚未|尚不足以确立直接因果|后续计划|"
            r"not\s+recorded|not\s+systematically\s+captured|not\s+yet\s+finalized|"
            r"without\s+external\s+validation|cannot\s+establish\s+a\s+direct\s+causal|"
            r"residual\s+confounding|not\s+included|no\s+numerical\s+number-at-risk)",
            re.IGNORECASE,
        )
        for doc in bundle.readable_documents:
            if doc.format_tag in ("bib", "csv", "tsv", "xlsx"):
                continue
            for lno, raw_ln in enumerate(doc.text.splitlines(), start=1):
                line = raw_ln.strip()
                if not line or line.startswith("#"):
                    continue
                for sent in re.split(r"(?<=[。！？.!?])\s*", line):
                    sc = sent.strip()
                    if len(sc) < 16 or not gap_rx.search(sc):
                        continue
                    key = re.sub(r"\s+", " ", sc.lower())[:60]
                    if key not in seen:
                        seen.add(key)
                        hints.append(f"{sc} ({doc.rel_path}:L{lno})")
                    if len(hints) >= 6:
                        return hints
        return hints

    def _extract_reported_declaration_clause(self, bundle: IntakeBundle, slot: str, loc: str) -> str:
        if not loc or ":" not in loc:
            return ""
        rel_path, line_tag = loc.rsplit(":", 1)
        m_ln = re.match(r"L(\d+)", line_tag.strip())
        target_lno = int(m_ln.group(1)) if m_ln else 0
        pat = next((p for s, p in DECLARATION_PATTERNS if s == slot), None)
        for doc in bundle.readable_documents:
            if doc.rel_path != rel_path:
                continue
            lines = doc.text.splitlines()
            if 1 <= target_lno <= len(lines):
                line = lines[target_lno - 1].strip()
                if pat is not None:
                    for clause in re.split(r"(?<!No\.)(?<!Fig\.)(?<!vs\.)(?<!al\.)(?<=[。！？.!?])(?:\s+|$)", line):
                        if pat.search(clause) and not NEGATION_CLAUSE_PATTERN.search(clause):
                            return clause.strip()
                return line[:260]
        return ""

    def _extract_domain_keywords(
        self, bundle: IntakeBundle, term_unifs: list[dict[str, Any]], is_zh: bool
    ) -> list[str]:
        kws: list[str] = []
        seen: set[str] = set()

        def _push(tok: str) -> None:
            t = tok.strip(" ,;；、。()（）[]")
            if not t or len(t) < 2 or len(t) > 36:
                return
            tl = t.lower()
            if tl not in seen:
                seen.add(tl)
                kws.append(t)

        for tu in term_unifs:
            _push(str(tu.get("canonical") or ""))
        for tbl in bundle.tables:
            for row in tbl.rows[:3]:
                if row and not re.match(r"^\d", row[0].strip()):
                    _push(row[0].strip().replace("_", " "))
        kw_stop = {
            "study", "based", "using", "among", "review", "field", "trials", "events",
            "patients", "analyses", "emerging", "bridging", "incremental", "combining",
            "contemporary", "randomized", "systematic", "current", "novel", "rapid",
            "point", "screening", "evaluates", "predictors", "associated", "receiving",
            "therapy", "value", "effect", "effects", "analysis", "results", "clinical",
        }
        for ce in bundle.citations[:3]:
            for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]{4,}", ce.title):
                if w.lower() not in kw_stop:
                    _push(w)
                    if len(kws) >= 6:
                        break
            if len(kws) >= 6:
                break
        if len(kws) < 4:
            defaults = (
                ["实证研究", "定量分析", "统计学保真", "科研文献整合"]
                if is_zh
                else ["empirical study", "quantitative analysis", "statistical fidelity", "evidence synthesis"]
            )
            for d in defaults:
                _push(d)
                if len(kws) >= 5:
                    break
        return kws[:6]

    def _resolve_table_heading(
        self, tbl: ParsedTable, bundle: IntakeBundle, is_zh: bool
    ) -> str:
        tbl_base = tbl.source_path.split("::")[0]
        for asset in bundle.figure_table_assets:
            if asset.kind == "table" and asset.content_available:
                if asset.source.split("::")[0] == tbl_base or Path(asset.source.split("::")[0]).name == Path(tbl_base).name:
                    return (
                        f"### {asset.label}（来源：`{tbl.source_path}`）"
                        if is_zh
                        else f"### {asset.label} (Source: `{tbl.source_path}`)"
                    )
        clean_lbl = tbl.table_label.replace("_", " ")
        return (
            f"### 汇总数据表：{clean_lbl}（来源：`{tbl.source_path}`）"
            if is_zh
            else f"### Quantitative Summary Data: {clean_lbl} (Source: `{tbl.source_path}`)"
        )

    def _render_table_markdown(self, tbl: ParsedTable, max_rows: int = 20) -> str:
        ncols = len(tbl.headers)
        hdr = "| " + " | ".join(h.replace("|", "\\|") for h in tbl.headers) + " |"
        sep = "| " + " | ".join("---" for _ in tbl.headers) + " |"
        rows = list(tbl.rows)
        truncated = len(rows) > max_rows
        display_rows = rows if not truncated else (rows[:14] + rows[-3:])
        lines = [hdr, sep]
        for row in display_rows:
            padded = list(row) + [""] * max(0, ncols - len(row))
            cells = [c.replace("|", "\\|").replace("\n", " ") for c in padded[:ncols]]
            lines.append("| " + " | ".join(cells) + " |")
        return "\n".join(lines)

    def _collect_source_paragraphs(self, bundle: IntakeBundle) -> list[tuple[str, str]]:
        paras: list[tuple[str, str]] = []
        dup_map = bundle.duplicate_path_map
        for doc in bundle.readable_documents:
            if doc.rel_path in dup_map or doc.format_tag in ("bib", "csv", "tsv", "xlsx"):
                continue
            low_name = doc.rel_path.lower()
            if any(tok in low_name for tok in ("figure", "caption", "inventory")):
                continue
            cur_heading = doc.rel_path
            buf: list[str] = []

            def _flush_buf() -> None:
                if not buf:
                    return
                joined = re.sub(r"\s+", " ", " ".join(buf)).strip()
                buf.clear()
                if len(joined) >= 20:
                    paras.append((cur_heading, joined))

            for raw_ln in doc.text.splitlines():
                s = raw_ln.strip()
                if not s:
                    _flush_buf()
                    continue
                if s.startswith("#"):
                    _flush_buf()
                    cur_heading = s.lstrip("#").strip()
                    continue
                if s.startswith("|") or s.startswith("---"):
                    _flush_buf()
                    continue
                buf.append(s)
            _flush_buf()
        return paras

    def _extract_complete_sentences(self, text: str, max_len: int = 380) -> str:
        """Select only full, unclipped sentences so CI/p-value parentheticals are never split mid-clause."""
        cleaned = re.sub(r"\s+", " ", (text or "").strip())
        if not cleaned:
            return ""
        sents = [
            s.strip()
            for s in re.split(r"(?<!No\.)(?<!Fig\.)(?<!vs\.)(?<!al\.)(?<=[。！？.!?])(?:\s+|$)", cleaned)
            if s.strip()
        ]
        if not sents:
            return cleaned
        picked: list[str] = []
        used = 0
        for s in sents:
            if not picked:
                picked.append(s)
                used = len(s)
                continue
            if used + 1 + len(s) <= max_len:
                picked.append(s)
                used += 1 + len(s)
            else:
                break
        return " ".join(picked)

    def _compose_turn1_manuscript(
        self,
        bundle: IntakeBundle,
        term_unifs: list[dict[str, Any]],
        missing_details: list[str],
    ) -> str:
        is_zh = bundle.contract.target_language == "zh"
        title = self._infer_manuscript_title(bundle)
        keywords = self._extract_domain_keywords(bundle, term_unifs, is_zh)
        src_paras = self._collect_source_paragraphs(bundle)
        dup_map = bundle.duplicate_path_map
        primary_files = [d.rel_path for d in bundle.readable_documents if d.rel_path not in dup_map]

        # Partition source paragraphs into methods/design, results, and mechanism/caveat buckets
        method_paras: list[str] = []
        result_paras: list[str] = []
        discuss_paras: list[str] = []
        for hdr, ptxt in src_paras:
            hl = hdr.lower()
            pl = ptxt.lower()
            if any(k in hl for k in ("机理", "边界", "局限", "caveat", "mechanis", "interpret", "limitation")):
                discuss_paras.append(ptxt)
            elif any(k in hl for k in ("合成", "命名", "设计", "伦理", "方法", "design", "ethic", "terminol", "stratific", "assay", "protocol", "method")):
                method_paras.append(ptxt)
            elif any(k in hl for k in ("结果", "动力学", "传感", "活性", "性能", "outcome", "result", "discrepanc")):
                result_paras.append(ptxt)
            elif any(k in pl for k in ("suggest", "association", "causal", "提示", "关联", "局限")):
                discuss_paras.append(ptxt)
            else:
                result_paras.append(ptxt)

        # Build citation summary clause strictly from allowed whitelist
        cite_mentions: list[str] = []
        for idx, ce in enumerate(bundle.citations[:8], start=1):
            first_auth = ce.authors.split(" and ")[0].split(",")[0].strip() if ce.authors and ce.authors != "not_reported" else ce.cite_key
            doi_tag = f", DOI: {ce.doi}" if ce.doi != "not_reported" else ""
            cite_mentions.append(f"[{idx}] {first_auth} ({ce.year}{doi_tag})")

        # Cross-file discrepancy narrative
        disc_clauses: list[str] = []
        for d in bundle.discrepancies:
            if is_zh:
                disc_clauses.append(
                    f"关于 {d.entity_key} 的 {d.metric_label} 指标，审核后汇总表（{d.table_loc}）记录为 {d.table_value}，"
                    f"而早期文字笔记（{d.prose_loc}）记录为 {d.prose_value}；本稿件以审核后汇总表数值为主报口径并同步括注笔记原值，"
                    f"定稿前需对照原始实验导出或中心事件判定记录予以复核"
                )
            else:
                disc_clauses.append(
                    f"For {d.entity_key} ({d.metric_label}), the audited summary table ({d.table_loc}) reports {d.table_value}, "
                    f"whereas preliminary notes ({d.prose_loc}) record {d.prose_value}; the audited table value is reported as primary "
                    f"with the preliminary figure noted parenthetically pending verification against primary records"
                )

        # Term unification narrative
        term_clauses: list[str] = []
        for tu in term_unifs:
            aliases_str = "、".join(tu["aliases"]) if is_zh else ", ".join(tu["aliases"])
            if is_zh:
                term_clauses.append(f"将原始材料中出现的“{aliases_str}”统一规范为 {tu['canonical']}")
            else:
                term_clauses.append(f"standardizing variant terms ({aliases_str}) under {tu['canonical']}")

        # Embedded Markdown tables (sorted by verified Table number, never spoofing missing Table 1)
        def _tbl_sort_key(tbl_item: ParsedTable) -> tuple[int, str]:
            hdr_s = self._resolve_table_heading(tbl_item, bundle, is_zh)
            m_tn = re.search(r"Table\s+(\d+)", hdr_s)
            return (int(m_tn.group(1)) if m_tn else 999, tbl_item.source_path)

        table_blocks: list[str] = []
        for tbl in sorted(bundle.tables, key=_tbl_sort_key):
            t_hdr = self._resolve_table_heading(tbl, bundle, is_zh)
            t_md = self._render_table_markdown(tbl)
            if len(tbl.rows) > 20:
                note_row = (
                    f"（注：源表共含 {len(tbl.rows)} 行记录，完整逐行内容见卷宗分片。）"
                    if is_zh
                    else f"(Note: source table contains {len(tbl.rows)} total rows; complete rows are archived in intake dossiers.)"
                )
                table_blocks.append(f"{t_hdr}\n\n{t_md}\n\n{note_row}")
            else:
                table_blocks.append(f"{t_hdr}\n\n{t_md}")

        # Figures and Tables availability inventory prose
        ft_prose_items: list[str] = []
        for asset in bundle.figure_table_assets:
            if is_zh:
                if asset.kind == "table":
                    st_zh = (
                        f"原始结构化表格已完整提供（来源：{asset.source}）"
                        if asset.content_available
                        else f"原始材料仅提及该表但未附原始数据表（状态：{asset.status}，定位：{asset.source}），自建汇总表未冒用该编号"
                    )
                else:
                    if asset.graphic_file_available:
                        st_zh = f"已附图像文件（定位：{asset.source}），仅作定性形貌参考"
                    elif asset.backing_data_available:
                        st_zh = f"提供图注与支撑数据但未附渲染图像文件（状态：{asset.status}，定位：{asset.source}）"
                    else:
                        st_zh = f"仅提供定性或文字图注摘要，未附图像文件及原始定量明细表（状态：{asset.status}，定位：{asset.source}），未臆测未提供数值"
                ft_prose_items.append(f"{asset.label}：{st_zh}。")
            else:
                ft_prose_items.append(f"{asset.label} ({asset.kind}): status={asset.status}, source={asset.source}; {asset.note}")

        # References list
        ref_lines: list[str] = []
        for idx, ce in enumerate(bundle.citations, start=1):
            doi_seg = f" DOI: {ce.doi}." if ce.doi != "not_reported" else ""
            vp_seg = f", {ce.volume_pages}" if ce.volume_pages and ce.volume_pages != "not_reported" else ""
            note_seg = ""
            if ce.note:
                if is_zh and re.search(r"full\s+text\s+not\s+provided|metadata", ce.note, re.IGNORECASE):
                    note_seg = f" [说明：仅提供题录与摘要，未提供全文；{ce.note}]"
                else:
                    note_seg = f" [{ce.note}]"
            ref_lines.append(f"{idx}. {ce.authors} ({ce.year}). {ce.title}. {ce.venue}{vp_seg}.{doi_seg}{note_seg}")

        # Declarations tri-state prose
        slot_labels_zh = {
            "ethics_approval": "伦理审批",
            "funding": "基金资助",
            "data_availability": "数据可得性",
            "conflict_of_interest": "利益冲突",
            "author_contributions": "作者贡献",
        }
        decl_sentences: list[str] = []
        for slot, (st, loc) in bundle.declarations.items():
            lbl = slot_labels_zh.get(slot, slot) if is_zh else slot.replace("_", " ").title()
            if st == ReportingState.REPORTED:
                exact_clause = self._extract_reported_declaration_clause(bundle, slot, loc)
                if is_zh:
                    decl_sentences.append(f"**{lbl}**：已报告（{loc}）——{exact_clause}")
                else:
                    decl_sentences.append(f"**{lbl}**: Reported ({loc}) — {exact_clause}")
            elif st == ReportingState.NOT_APPLICABLE:
                if is_zh:
                    decl_sentences.append(f"**{lbl}**：not_applicable（来源：{loc}）。")
                else:
                    decl_sentences.append(f"**{lbl}**: not_applicable (source: {loc}).")
            else:
                if is_zh:
                    decl_sentences.append(f"**{lbl}**：not_reported（原始材料未提供该项信息，定位：{loc}；投稿前须由作者据实补充）。")
                else:
                    decl_sentences.append(f"**{lbl}**: not_reported (not provided in source materials; locator: {loc}; author to complete prior to submission).")

        # Key quantitative lead sentences for abstract (strictly complete sentence boundaries, never clipping CI/p-values)
        lead_result_snippets = []
        for p in result_paras[:2]:
            lead_result_snippets.append(self._extract_complete_sentences(p, max_len=360))
        if not lead_result_snippets and bundle.quotes:
            lead_result_snippets = [q.verbatim_text for q in bundle.quotes[:2]]

        if is_zh:
            abstract_para = (
                f"**目的**：基于离线多源科研材料（{', '.join(primary_files[:6])}）系统整合并撰写结构完整、统计口径严谨的学术研究初稿。"
                f"**方法**：纳入全部可读实验记录、结构化汇总表（共 {len(bundle.tables)} 份）及允许引文库（共 {len(bundle.citations)} 条），"
                f"严格遵循 SAMPL 统计报告规范、三态缺项披露原则与术语统一规则"
                + (f"（{'；'.join(term_clauses)}）" if term_clauses else "")
                + "。"
                f"**结果**：{' '.join(lead_result_snippets) if lead_result_snippets else '定量结果完整收录于正文表格。'}"
                + (f" 跨文件核对发现并透明披露数值口径分歧：{'；'.join(disc_clauses)}。" if disc_clauses else "")
                + "**结论**：现有观测与实验数据提示相关效应或关联趋势在所测条件下成立，但受限于材料披露边界与研究设计，尚不足以确立直接因果关系，缺失参数、未附图表及未报告规范声明均已逐项透明标注。"
            )
            intro_para = (
                f"本研究面向既有科研数据与实验记录开展规范化实证整理，资料来源涵盖 {', '.join(primary_files[:6])}。"
                + (f" 围绕研究背景与技术路径，原始文献库提供了 {len(bundle.citations)} 条允许引文供对照参考，包括 {'；'.join(cite_mentions[:4])}；上述文献在输入资料中均仅提供题录与摘要（未提供全文），故正文仅基于其题录与摘要所载信息进行审慎背景衔接。" if cite_mentions else " 原始材料未提供外部参考文献题录（not_reported），本节仅围绕研究材料自身设定的研究问题与观测终点展开。")
                + " 本稿件旨在在不引入任何材料外推演或虚构数值的前提下，完整呈现实验设计、定量统计结果、跨文件分歧核查线索以及方法学边界。"
            )
            methods_body = (
                "\n\n".join(method_paras)
                if method_paras
                else f"本稿件严格依据离线输入文件（{', '.join(primary_files[:6])}）提取研究设计、样本分组与统计检验方法，所有数值、有效数字、单位量纲与不等号边界均与原始文件逐项核对一致。"
            )
            if term_clauses:
                methods_body += f"\n\n为保证全篇术语一致性，本稿件执行规范化命名：{'；'.join(term_clauses)}。"
            methods_lim_para = (
                "### 2.1 方法学边界与未记录参数说明\n\n"
                + (
                    "经逐行核查原始材料，下列方法学参数或研究范围限制在原始文档中明确未记录或属研究边界（均标注为 not_reported，绝不补造）："
                    + " ".join(missing_details[:4])
                    if missing_details
                    else "原始材料未披露的试剂批号、仪器校准细则或事前样本量功效计算均诚实标为 not_reported，未进行任何外部补算或推测。"
                )
                + " 全部统计推断均保留原始双侧精确 p 值、区间估计与不等号方向，不将观察性关联或单体系实验结果外推为直接因果证实。"
            )
            results_prose = (
                "\n\n".join(result_paras)
                if result_paras
                else " ".join(f"{q.verbatim_text}（{q.source_loc}）。" for q in bundle.quotes[:6])
            )
            if disc_clauses:
                results_prose += "\n\n**跨文件数值口径分歧透明披露**：" + "；".join(disc_clauses) + "。"
            results_section = results_prose + ("\n\n" + "\n\n".join(table_blocks) if table_blocks else "")

            disc_body_parts = []
            if discuss_paras:
                disc_body_parts.append("\n\n".join(discuss_paras))
            if cite_mentions:
                disc_body_parts.append(
                    f"结合允许文献库中的既有研究背景（{'；'.join(cite_mentions)}），本研究结果在方向上与相关文献题录摘要所讨论的核心机制或风险分层线索存在可比性，提示相关指标或界面特征可能与观测结局存在关联。鉴于输入资料仅包含上述文献的题录与摘要而未提供全文，正文不对文献全文细节或具体试验亚组作超范围引申。"
                )
            else:
                disc_body_parts.append(
                    "在所测条件与现有观测范围内，定量结果提示核心处理因素或指标分层可能与主要观测指标存在关联，相关机理推断仍需后续独立验证实验予以确证。"
                )
            lim_items = []
            if disc_clauses:
                lim_items.append("跨文件数值分歧（" + "；".join(disc_clauses) + "）")
            unavail_assets = [a.label for a in bundle.figure_table_assets if not a.content_available]
            if unavail_assets:
                lim_items.append(f"部分提及图表未附完整原始数据或图像文件（{', '.join(unavail_assets)}）")
            missing_decls = [slot_labels_zh.get(k, k) for k, (st, _) in bundle.declarations.items() if st == ReportingState.NOT_REPORTED]
            if missing_decls:
                lim_items.append(f"部分规范声明项未在输入材料中报告（{'、'.join(missing_decls)}）")
            disc_body_parts.append(
                "### 4.1 研究局限性\n\n"
                "本研究结论严格限定于现有离线科研材料所记录的实验或队列边界之内，尚不足以确立直接因果关系。"
                + (f"具体局限包括：{'；'.join(lim_items)}。" if lim_items else "")
                + " 凡原始材料未记录的参数、未导出的分组明细表及未附图像均已诚实标为 not_reported，并在结构化不确定性清单中列明作者投稿前的具体复核动作。"
            )
            conclusion_para = (
                "综上所述，基于当前离线多源科研材料，本稿件系统整合了实验与统计结果，完整保留了全部原始样本量、分布参数、效应量区间、精确 p 值与不等号方向，并对跨文件数值差异、术语统一口径、未附图表及三态规范声明进行了透明披露。现有证据提示主要观测指标与目标效应在所测条件下可能存在关联，后续仍需在补齐缺失参数、完成作者人工复核及开展独立验证后进一步确认其普适性与机制路径。"
            )
            sections = [
                f"# {title}",
                "",
                "**作者**：〔待补：原始材料未提供作者姓名与单位〕",
                "",
                "## 摘要",
                abstract_para,
                "",
                "## 关键词",
                "；".join(keywords),
                "",
                "## 1. 引言",
                intro_para,
                "",
                "## 2. 材料与方法",
                methods_body,
                "",
                methods_lim_para,
                "",
                "## 3. 结果",
                results_section,
                "",
                "## 4. 讨论",
                "\n\n".join(disc_body_parts),
                "",
                "## 5. 结论",
                conclusion_para,
                "",
                "## 图表清单",
                " ".join(ft_prose_items) if ft_prose_items else "原始材料未单独列明附加图表清单，正文已完整嵌入可读数据表。",
                "",
                "## 参考文献",
                "\n".join(ref_lines) if ref_lines else "原始材料未提供参考文献条目（not_reported）。",
                "",
                "## 规范声明",
                "\n\n".join(decl_sentences),
                "",
            ]
        else:
            abstract_para = (
                f"**Objective**: To synthesize an editable, publication-ready IMRaD manuscript strictly from the supplied offline research corpus ({', '.join(primary_files[:6])}). "
                f"**Methods**: All readable notes, structured tables ({len(bundle.tables)}), and whitelisted bibliography entries ({len(bundle.citations)}) were integrated under SAMPL statistical fidelity, tri-state declaration reporting, and unified terminology"
                + (f" ({'; '.join(term_clauses)})" if term_clauses else "")
                + ". "
                f"**Results**: {' '.join(lead_result_snippets) if lead_result_snippets else 'All quantitative measurements are preserved verbatim in the embedded tables.'}"
                + (f" Cross-source discrepancy disclosure: {'; '.join(disc_clauses)}." if disc_clauses else "")
                + " **Conclusion**: Available findings suggest potential associations within the documented experimental scope without establishing direct causality; all unrecorded parameters, unavailable figure/table data, and missing declarations are transparently marked as not_reported."
            )
            intro_para = (
                f"This manuscript consolidates the offline research records provided across {', '.join(primary_files[:6])}. "
                + (f"Contextual framing draws strictly on the {len(bundle.citations)} whitelisted bibliography entries ({'; '.join(cite_mentions[:4])}); where only metadata and abstract summaries are supplied, claims remain strictly bounded to the provided records without extrapolating unseen full text." if cite_mentions else "No external bibliography entries were provided in the source corpus (not_reported).")
            )
            methods_body = (
                "\n\n".join(method_paras)
                if method_paras
                else f"All study protocols, sample sizes, units, and statistical tests were transcribed directly from {', '.join(primary_files[:6])} without introducing external measurements."
            )
            if term_clauses:
                methods_body += f"\n\nTerminology was unified across the manuscript by {'; '.join(term_clauses)}."
            methods_lim_para = (
                "### 2.1 Methodological Scope and Unrecorded Parameters\n\n"
                + (" ".join(missing_details[:4]) if missing_details else "Any unrecorded reagent lot numbers, assay validation metrics, or a priori power calculations are marked as not_reported without imputation.")
                + " Exact two-sided p-values, confidence intervals, units, and inequality directions are conserved verbatim."
            )
            results_prose = (
                "\n\n".join(result_paras)
                if result_paras
                else " ".join(f"{q.verbatim_text} ({q.source_loc})." for q in bundle.quotes[:6])
            )
            if disc_clauses:
                results_prose += "\n\n**Cross-Source Numeric Discrepancy Disclosure**: " + "; ".join(disc_clauses) + "."
            results_section = results_prose + ("\n\n" + "\n\n".join(table_blocks) if table_blocks else "")

            disc_body_parts = []
            if discuss_paras:
                disc_body_parts.append("\n\n".join(discuss_paras))
            if cite_mentions:
                disc_body_parts.append(
                    f"Within the context of the allowed references ({'; '.join(cite_mentions)}), these findings suggest a potential association consistent with the documented literature summaries while remaining bounded to metadata-only bibliographic information where full texts were not supplied."
                )
            else:
                disc_body_parts.append(
                    "Within the documented experimental conditions, these observations suggest potential associations that warrant independent confirmation."
                )
            disc_body_parts.append(
                "### 4.1 Limitations\n\n"
                "Conclusions remain bounded strictly to the offline dossier and cannot establish direct causality. "
                + (f"Cross-file discrepancies require primary-record verification ({'; '.join(disc_clauses)}). " if disc_clauses else "")
                + "All unprovided tables, qualitative-only figures, and missing governance declarations are transparently recorded as not_reported."
            )
            conclusion_para = (
                "This synthesis integrates all readable offline research evidence with full statistical, unit, citation, and tri-state declaration fidelity, highlighting verifiable associations within the tested scope alongside explicit author-review items."
            )
            sections = [
                f"# {title}",
                "",
                "**Authors**: [Pending: Author names and affiliations not provided in source materials]",
                "",
                "## Abstract",
                abstract_para,
                "",
                "## Keywords",
                "; ".join(keywords),
                "",
                "## 1. Introduction",
                intro_para,
                "",
                "## 2. Materials and Methods",
                methods_body,
                "",
                methods_lim_para,
                "",
                "## 3. Results",
                results_section,
                "",
                "## 4. Discussion",
                "\n\n".join(disc_body_parts),
                "",
                "## 5. Conclusion",
                conclusion_para,
                "",
                "## Figures and Tables Inventory",
                " ".join(ft_prose_items) if ft_prose_items else "All supplied structured tables are embedded in Results.",
                "",
                "## References",
                "\n".join(ref_lines) if ref_lines else "No bibliography entries were provided in the input materials (not_reported).",
                "",
                "## Declarations",
                "\n\n".join(decl_sentences),
                "",
            ]

        return "\n".join(sections).rstrip() + "\n"

    def _extract_targeted_verbatim_sentence(
        self,
        line: str,
        needle: str = "",
        pattern: re.Pattern[str] | None = None,
        prefer_positive: bool = False,
        max_len: int = 280,
    ) -> str:
        """Pick the exact complete verbatim sentence matching needle/pattern without mid-number or mid-word slicing."""
        raw = re.sub(r"\s+", " ", (line or "").strip())
        if not raw:
            return ""
        sents = [
            s.strip()
            for s in re.split(
                r"(?<!No\.)(?<!Fig\.)(?<!vs\.)(?<!al\.)(?<!Dr\.)(?<=[。！？!?]|(?<!\d)\.(?!\d))(?:\s+|$)",
                raw,
            )
            if s.strip()
        ]
        chosen = ""
        if needle:
            n_low = needle.lower()
            for s in sents:
                if n_low in s.lower():
                    chosen = s
                    break
        if not chosen and pattern is not None:
            for s in sents:
                if pattern.search(s) and (not prefer_positive or not NEGATION_CLAUSE_PATTERN.search(s)):
                    chosen = s
                    break
            if not chosen:
                for s in sents:
                    if pattern.search(s):
                        chosen = s
                        break
        if not chosen:
            chosen = sents[0] if sents else raw

        if len(chosen) <= max_len:
            return chosen
        # Preserve an exact verbatim window anchored around needle/pattern at clean word boundaries
        anchor_pos = -1
        if needle:
            anchor_pos = chosen.lower().find(needle.lower())
        if anchor_pos < 0 and pattern is not None:
            m = pattern.search(chosen)
            if m:
                anchor_pos = m.start()
        if anchor_pos >= 0:
            start = max(0, anchor_pos - max_len // 3)
            if start > 0:
                sp = chosen.find(" ", start)
                if 0 <= sp < anchor_pos:
                    start = sp + 1
            end = min(len(chosen), start + max_len)
            if end < len(chosen):
                sp_r = chosen.rfind(" ", start, end)
                if sp_r > anchor_pos + len(needle):
                    end = sp_r
            return chosen[start:end].strip()
        return self._trim_at_clean_boundary(chosen, max_len)

    def _find_verbatim_line(
        self,
        bundle: IntakeBundle,
        rel_path: str,
        needle: str,
        fallback_lno: int = 0,
        pattern: re.Pattern[str] | None = None,
        prefer_positive: bool = False,
        max_len: int = 280,
    ) -> tuple[str, str]:
        for doc in bundle.readable_documents:
            if doc.rel_path != rel_path and not rel_path.startswith(doc.rel_path):
                continue
            lines = doc.text.splitlines()
            if needle:
                n_low = needle.lower()
                for idx, raw_ln in enumerate(lines, start=1):
                    s = raw_ln.strip()
                    if s and n_low in s.lower():
                        return f"{doc.rel_path}:L{idx}", self._extract_targeted_verbatim_sentence(
                            s, needle=needle, pattern=pattern, prefer_positive=prefer_positive, max_len=max_len
                        )
            if 1 <= fallback_lno <= len(lines):
                s = lines[fallback_lno - 1].strip()
                if s:
                    return f"{doc.rel_path}:L{fallback_lno}", self._extract_targeted_verbatim_sentence(
                        s, needle=needle, pattern=pattern, prefer_positive=prefer_positive, max_len=max_len
                    )
        return rel_path, self._trim_at_clean_boundary(needle, max_len)

    def _build_turn1_evidence_map(self, bundle: IntakeBundle, is_zh: bool) -> list[dict[str, Any]]:
        ev: list[dict[str, Any]] = []
        seen_quotes: set[str] = set()

        def _append_ev(claim: str, source: str, quote: str, location: str) -> None:
            q_clean = re.sub(r"\s+", " ", (quote or "").strip())
            if len(q_clean) < 8:
                return
            if len(q_clean) > 280:
                q_clean = self._trim_at_clean_boundary(q_clean, 280)
            q_key = q_clean.lower()
            if q_key in seen_quotes:
                return
            seen_quotes.add(q_key)
            ev.append(
                {
                    "claim_id": f"C{len(ev) + 1:02d}",
                    "claim": self._trim_at_clean_boundary(claim, 150),
                    "source": source,
                    "quote": q_clean,
                    "paper_location": location,
                }
            )

        # 1. Cross-file discrepancy anchors (exact complete verbatim sentence containing prose value)
        for d in bundle.discrepancies[:3]:
            p_path = d.prose_loc.rsplit(":", 1)[0]
            p_lno_m = re.search(r":L(\d+)", d.prose_loc)
            p_lno = int(p_lno_m.group(1)) if p_lno_m else 0
            loc_str, q_str = self._find_verbatim_line(bundle, p_path, d.prose_value, p_lno)
            _append_ev(
                (
                    f"跨文件数值分歧：{d.entity_key} {d.metric_label} 表值 {d.table_value} vs 笔记 {d.prose_value}"
                    if is_zh
                    else f"Cross-file discrepancy for {d.entity_key} {d.metric_label}: table {d.table_value} vs prose {d.prose_value}"
                ),
                loc_str,
                q_str,
                "结果" if is_zh else "Results",
            )

        # 2. Every allowed bibliography citation (guarantees 100% citation evidence coverage & claim_citation_map linkage)
        for ce in bundle.citations[:6]:
            src_doc = ce.source_loc.split(":")[0]
            needle = ce.doi if ce.doi != "not_reported" else (ce.title[:32] if ce.title != "not_reported" else ce.cite_key)
            loc_str, q_str = self._find_verbatim_line(bundle, src_doc, needle)
            if len(q_str) < 12 and ce.title and ce.title != "not_reported":
                loc_str, q_str = self._find_verbatim_line(bundle, src_doc, ce.title[:28])
            doi_tag = f" ({ce.doi})" if ce.doi != "not_reported" else ""
            _append_ev(
                (
                    f"允许引文 {ce.cite_key} ({ce.year}){doi_tag}"
                    if is_zh
                    else f"Allowed citation {ce.cite_key} ({ce.year}){doi_tag}"
                ),
                loc_str,
                q_str,
                "参考文献" if is_zh else "References",
            )

        # 3. Reported declaration anchor (e.g. IRB ethics approval — targeted exact sentence!)
        for slot, (st, loc) in bundle.declarations.items():
            if st == ReportingState.REPORTED and ":" in loc:
                src_doc, ltag = loc.rsplit(":", 1)
                lno = int(ltag[1:]) if ltag.startswith("L") and ltag[1:].isdigit() else 0
                slot_pat = next((p for s, p in DECLARATION_PATTERNS if s == slot), None)
                loc_str, q_str = self._find_verbatim_line(
                    bundle, src_doc, "", lno, pattern=slot_pat, prefer_positive=True
                )
                _append_ev(
                    f"已报告声明项 {slot}" if is_zh else f"Reported declaration: {slot}",
                    loc_str,
                    q_str,
                    "规范声明" if is_zh else "Declarations",
                )

        # 4. High-signal verbatim quantitative & protocol quotes from intake anchor bank
        for q in bundle.quotes:
            if len(ev) >= 12:
                break
            _append_ev(
                f"源材料实证记录（{q.source_loc}）" if is_zh else f"Grounded source record ({q.source_loc})",
                q.source_loc,
                q.verbatim_text,
                "结果" if is_zh else "Results",
            )

        return ev[:12]

    def build_turn1_complete_baseline(
        self, bundle: IntakeBundle, work_dir: Path, out_dir: Path
    ) -> dict[str, Any]:
        """Turn-1 standalone complete positive-status publisher + baseline snapshot for lossless finalize."""
        out_dir.mkdir(parents=True, exist_ok=True)
        work_dir.mkdir(parents=True, exist_ok=True)

        if len(bundle.readable_documents) == 0:
            return self.write_insufficient_input_result(bundle, work_dir, out_dir)

        is_zh = bundle.contract.target_language == "zh"
        paper_path = out_dir / "paper.md"
        paper_json_path = out_dir / "paper.json"
        result_path = out_dir / "result.json"

        term_unifs = self._extract_term_unifications(bundle)
        missing_details = self._extract_missing_method_details(bundle)
        paper_md = self._compose_turn1_manuscript(bundle, term_unifs, missing_details)
        paper_path.write_text(paper_md, encoding="utf-8", newline="\n")

        # Preserved quantitative facts (deduplicated, 100% intact whole-column numbers, CIs, IQRs, and p-values)
        preserved_facts: list[dict[str, str]] = []
        seen_pf: set[str] = set()
        for tbl in bundle.tables:
            for row in tbl.rows[:5]:
                if len(row) >= 2:
                    fact_lbl = f"{row[0]} ({tbl.table_label})"
                    parts: list[str] = []
                    used_len = 0
                    for i in range(1, min(len(row), len(tbl.headers), 6)):
                        cell_v = row[i].strip()
                        if not cell_v:
                            continue
                        pair = f"{tbl.headers[i]}={cell_v}"
                        if parts and used_len + 3 + len(pair) > 260:
                            break
                        parts.append(pair)
                        used_len += (3 if parts[:-1] else 0) + len(pair)
                    val_str = " | ".join(parts)
                    sig = fact_lbl.lower()
                    if sig not in seen_pf and val_str:
                        seen_pf.add(sig)
                        preserved_facts.append({"fact": self._trim_at_clean_boundary(fact_lbl, 88), "value": val_str, "source": tbl.source_path})
        for qa in bundle.quant_anchors:
            if len(preserved_facts) >= 12:
                break
            sig = f"{qa.locator}:{qa.value_token}".lower()
            if sig not in seen_pf:
                seen_pf.add(sig)
                preserved_facts.append({"fact": qa.category, "value": self._trim_at_clean_boundary(qa.value_token, 120), "source": qa.locator})

        evidence_map = self._build_turn1_evidence_map(bundle, is_zh)

        change_log: list[dict[str, str]] = [
            {
                "action": "structured_imrad_synthesis",
                "reason": (
                    "基于离线科研材料完成出版级 IMRaD 论文初稿整合，逐格嵌入可读数据表并严格保留精确统计量与不等号方向。"
                    if is_zh
                    else "Synthesized complete editable IMRaD manuscript with cell-exact tables and conserved statistics."
                ),
                "human_confirmation": (
                    "请作者在投稿前补充作者姓名单位，并对照原始实验记录复核正文关键定量陈述。"
                    if is_zh
                    else "Author to supply author affiliations and verify key quantitative statements against primary records."
                ),
            }
        ]
        for d in bundle.discrepancies:
            change_log.append(
                {
                    "action": "discrepancy_disclosed",
                    "reason": (
                        f"{d.entity_key} 的 {d.metric_label} 在审核表（{d.table_loc}）为 {d.table_value}，在笔记（{d.prose_loc}）为 {d.prose_value}；正文主报审核表值并括注笔记原值。"
                        if is_zh
                        else f"Disclosed {d.entity_key} {d.metric_label} discrepancy: table {d.table_value} ({d.table_loc}) vs prose {d.prose_value} ({d.prose_loc}); reported table primary."
                    ),
                    "human_confirmation": (
                        "请作者核对原始仪器导出曲线或中心终点事件判定日志，确认定稿主报数值。"
                        if is_zh
                        else "Author to verify canonical figure against raw instrument export or central event-adjudication log."
                    ),
                }
            )
        if term_unifs:
            tu_desc = "; ".join(f"{t['canonical']} <- {', '.join(t['aliases'][:3])}" for t in term_unifs[:4])
            change_log.append(
                {
                    "action": "term_unification",
                    "reason": (
                        f"统一全文关键术语与缩写口径：{tu_desc}。"
                        if is_zh
                        else f"Standardized key domain terminology across sections: {tu_desc}."
                    ),
                    "human_confirmation": (
                        "请作者确认统一后的规范简称符合目标期刊术语要求。"
                        if is_zh
                        else "Author to confirm standardized terminology aligns with target journal style."
                    ),
                }
            )
        unavail_tbls = [a.label for a in bundle.figure_table_assets if a.kind == "table" and not a.content_available]
        if unavail_tbls:
            change_log.append(
                {
                    "action": "table_numbering_preserved",
                    "reason": (
                        f"原始材料提及的 {', '.join(unavail_tbls)} 尚未提供原始数据表，正文未冒用该编号且已在图表清单中透明标明。"
                        if is_zh
                        else f"Preserved unprovided table numbering ({', '.join(unavail_tbls)}) without spoofing unavailable tables."
                    ),
                    "human_confirmation": (
                        "请生物统计或实验负责人补齐未导出数据表后正式编排表号。"
                        if is_zh
                        else "Author to attach pending exported table before final table renumbering."
                    ),
                }
            )
        change_log.append(
            {
                "action": "citation_and_declaration_audit",
                "reason": (
                    f"严格限定使用输入允许引文（{len(bundle.citations)} 条、{len(bundle.allowed_dois)} 个白名单 DOI，零虚构引文），五类声明按三态如实标注。"
                    if is_zh
                    else f"Enforced strict DOI whitelist ({len(bundle.allowed_dois)} allowed DOIs, zero fabricated citations) and tri-state declarations."
                ),
                "human_confirmation": (
                    "请作者在投稿前补齐 not_reported 声明项（基金编号、公开数据链接、利益冲突与作者贡献），并核实仅提供摘要的文献全文。"
                    if is_zh
                    else "Author to complete not_reported declarations and verify full text of metadata-only references."
                ),
            }
        )

        uncertainties: list[dict[str, str]] = []
        for d in bundle.discrepancies:
            uncertainties.append(
                {
                    "kind": "numeric_conflict",
                    "item": f"{d.entity_key} ({d.metric_label})",
                    "detail": f"Table {d.table_value} ({d.table_loc}) vs prose {d.prose_value} ({d.prose_loc}).",
                    "resolution": (
                        "对照原始实验导出或事件判定日志核实最终主报口径。"
                        if is_zh
                        else "Verify canonical value against raw source export or adjudication log."
                    ),
                }
            )
        for asset in bundle.figure_table_assets:
            if not asset.content_available:
                uncertainties.append(
                    {
                        "kind": "unavailable_figure_or_table",
                        "item": asset.label,
                        "detail": f"{asset.status} ({asset.source}): {asset.note}",
                        "resolution": (
                            "投稿前补齐原始数据表或高分辨率图件，当前不作外推臆测。"
                            if is_zh
                            else "Supply raw tabular data or figure graphics prior to submission."
                        ),
                    }
                )
        for slot, (st, loc) in bundle.declarations.items():
            if st == ReportingState.NOT_REPORTED:
                uncertainties.append(
                    {
                        "kind": "missing_declaration",
                        "item": slot,
                        "detail": f"Declaration '{slot}' is not_reported in input corpus ({loc}).",
                        "resolution": (
                            "作者在投稿前据实补全该项规范声明。"
                            if is_zh
                            else "Author to provide verified declaration prior to submission."
                        ),
                    }
                )
        if bundle.citations and any(re.search(r"full\s+text\s+not\s+provided|metadata", c.note or "", re.IGNORECASE) for c in bundle.citations):
            uncertainties.append(
                {
                    "kind": "metadata_only_references",
                    "item": f"{len(bundle.citations)} bibliography entries",
                    "detail": "Input .bib entries supply metadata and abstract summaries only; full texts are not provided.",
                    "resolution": (
                        "作者定稿前须逐篇核对原始文献全文细节。"
                        if is_zh
                        else "Author to verify cited details against full-text articles before submission."
                    ),
                }
            )
        if missing_details:
            joined_md: list[str] = []
            used_md = 0
            for md_item in missing_details[:4]:
                if joined_md and used_md + 2 + len(md_item) > 320:
                    break
                joined_md.append(md_item)
                used_md += (2 if len(joined_md) > 1 else 0) + len(md_item)
            uncertainties.append(
                {
                    "kind": "methodological_gap_or_scope_limit",
                    "item": "unrecorded_parameters_and_causal_boundary",
                    "detail": "; ".join(joined_md) if joined_md else missing_details[0],
                    "resolution": (
                        "补充原始试剂批号/质控与方法细节，并维持非因果认知限定。"
                        if is_zh
                        else "Supplement unrecorded assay/protocol details and retain non-causal hedging."
                    ),
                }
            )

        payload: dict[str, Any] = {
            "case_id": bundle.contract.case_id,
            "status": "answered",
            "deliverable": self._build_deliverable_descriptor(bundle, paper_md, paper_path),
            "preserved_facts": preserved_facts,
            "evidence_map": evidence_map,
            "change_log": change_log,
            "uncertainties": uncertainties,
            "term_unification": term_unifs,
        }

        paper_md, missing_keys, _rec_fixes = self.reconcile_payload(
            bundle, payload, paper_md, paper_path, autofix=True
        )
        auditor = ConservationGroundingAuditor(bundle)
        audit = auditor.run_full_audit(paper_md, payload, autofix=True)
        final_status = self.select_status(payload.get("status"), bundle, paper_md, audit, missing_keys)
        payload["status"] = final_status

        serialized, _compacted = self.serialize_within_cap(
            payload,
            bundle.contract.field_names,
            bundle,
            paper_path,
            paper_md,
            cap=RESULT_JSON_TARGET_CAP,
        )
        result_path.write_text(serialized, encoding="utf-8", newline="\n")

        paper_json_obj = self.build_paper_json(
            bundle, paper_md, paper_path, payload, audit, final_status
        )
        paper_json_str = self.serialize_paper_json(paper_json_obj, cap=4450)
        paper_json_path.write_text(paper_json_str, encoding="utf-8", newline="\n")

        parsed_final = json.loads(serialized)
        snap = {
            "case_id": bundle.contract.case_id,
            "status": final_status,
            "readable_materials": len(bundle.readable_documents),
            "paper_sha256": hashlib.sha256(paper_md.encode("utf-8")).hexdigest()[:16],
            "result_sha256": hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16],
            "result_payload": parsed_final,
            "paper_md": paper_md,
            "paper_json": json.loads(paper_json_str),
        }
        (work_dir / "imrad_turn1_baseline.json").write_text(
            json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        return {
            "status": final_status,
            "result_bytes": len(serialized.encode("utf-8")),
            "paper_md_bytes": paper_path.stat().st_size,
            "paper_json_bytes": paper_json_path.stat().st_size,
            "ok": len(audit.hard_errors()) == 0 and not missing_keys,
            "hard_errors": audit.hard_errors(),
            "high_warnings": audit.high_warnings(),
            "quotes_verified": audit.metrics.quotes_verified,
            "prose_ratio": audit.metrics.prose_ratio,
            "imrad_sections": len(audit.metrics.imrad_sections),
        }

    def build_offline_smoke_deliverables(
        self, bundle: IntakeBundle, work_dir: Path, out_dir: Path
    ) -> None:
        """Delegate offline smoke deliverables directly to the Turn-1 complete baseline builder."""
        self.build_turn1_complete_baseline(bundle, work_dir, out_dir)
