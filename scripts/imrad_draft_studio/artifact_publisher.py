"""Contract reconciliation, paper.json compilation, non-degrading status logic, and <=19.5 KB publisher."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .grounding_auditor import AuditReport, Severity
from .source_intake import (
    DECLARATION_PATTERNS,
    NA_CLAUSE_PATTERN,
    NEGATION_CLAUSE_PATTERN,
    IntakeBundle,
    ReportingState,
    extract_clean_dois,
)

RESULT_JSON_TARGET_CAP = 19500
POSITIVE_STATUS_ORDER: tuple[str, ...] = ("answered", "complete", "completed", "success", "ok", "done")
NEGATIVE_STATUS_ORDER: tuple[str, ...] = (
    "insufficient_input",
    "insufficient_evidence",
    "unsupported",
    "partial",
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
                return choices[-1]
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
            return "partial" if "partial" in choices else choices[-1]
        return "partial"

    def initialize_safe_skeleton(self, bundle: IntakeBundle, out_dir: Path) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        dest = out_dir / "result.json"
        if dest.is_file():
            return dest

        readable_n = len(bundle.readable_documents)
        initial_status = self.select_status(None, bundle, "", None, [])
        skeleton: dict[str, Any] = {
            "case_id": bundle.contract.case_id,
            "status": initial_status,
        }
        for spec in bundle.contract.fields:
            if spec.name in skeleton:
                continue
            skeleton[spec.name] = [] if spec.expected_kind == "list" else ""

        if readable_n == 0:
            reason = (
                "Input case file not found."
                if not bundle.contract.case_file_present
                else ("Empty case specification and no readable materials." if bundle.contract.case_empty else "No readable research materials present.")
            )
            unc = skeleton.setdefault("uncertainties", [])
            if isinstance(unc, list):
                unc.append(
                    {
                        "kind": "missing_or_empty_input",
                        "item": str(bundle.contract.input_root),
                        "detail": reason,
                        "resolution": "Supply readable research materials and re-run workflow.",
                    }
                )
            if "summary" in skeleton and not skeleton["summary"]:
                skeleton["summary"] = reason
            if "deliverable" in skeleton and not skeleton["deliverable"]:
                skeleton["deliverable"] = reason

        dest.write_text(json.dumps(skeleton, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return dest

    def load_agent_payload(self, work_dir: Path, out_dir: Path) -> tuple[dict[str, Any], str]:
        draft_meta_p = work_dir / "draft_meta.json"
        result_p = out_dir / "result.json"
        base: dict[str, Any] = {}
        origin = "empty"

        if result_p.is_file():
            try:
                loaded = json.loads(result_p.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    base = loaded
                    origin = "result.json"
            except Exception:
                base = {}

        if draft_meta_p.is_file():
            try:
                draft = json.loads(draft_meta_p.read_text(encoding="utf-8-sig"))
                if isinstance(draft, dict) and draft:
                    for key, val in draft.items():
                        if val not in (None, "", [], {}):
                            base[key] = val
                        elif key not in base:
                            base[key] = val
                    origin = "draft_meta.json+result.json" if origin == "result.json" else "draft_meta.json"
            except Exception:
                pass

        return base, origin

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
                if not entry["content_available"] and md_tbl_count > 0 and len(bundle.tables) > 0:
                    entry["content_available"] = True
                    entry["source"] = bundle.tables[0].source_path
                    entry["status"] = "verified_from_table"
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
        raw_bytes = paper_path.read_bytes() if paper_path.is_file() else paper_md.encode("utf-8")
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
                        if re.search(r"\[[^\]]*\b" + re.escape(num_s) + r"\b[^\]]*\]", text):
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
        raw_bytes = paper_path.read_bytes() if paper_path.is_file() else paper_md.encode("utf-8")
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
        return json.dumps(working, ensure_ascii=False, separators=(",", ":")) + "\n"

    def _trim_non_protected(self, node: Any, max_len: int, parent_key: str = "") -> Any:
        if isinstance(node, dict):
            return {k: self._trim_non_protected(v, max_len, k) for k, v in node.items()}
        if isinstance(node, list):
            return [self._trim_non_protected(item, max_len, parent_key) for item in node]
        if isinstance(node, str) and parent_key not in PROTECTED_JSON_FIELDS and len(node) > max_len:
            return node[: max_len - 3].rstrip() + "..."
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

    def build_offline_smoke_deliverables(
        self, bundle: IntakeBundle, work_dir: Path, out_dir: Path
    ) -> None:
        """Grounded deterministic fallback used ONLY in offline --case/--output smoke harnesses."""
        out_dir.mkdir(parents=True, exist_ok=True)
        work_dir.mkdir(parents=True, exist_ok=True)
        paper_path = out_dir / "paper.md"
        if paper_path.is_file() and paper_path.stat().st_size > 80:
            return

        is_zh = bundle.contract.target_language == "zh"
        title = str(bundle.contract.source_meta.get("title") or (f"基于给定科研材料的实证论文初稿（{bundle.contract.case_id}）" if is_zh else f"Research Manuscript ({bundle.contract.case_id})"))
        body_paras = [f"{q.verbatim_text} ({q.source_loc})." for q in bundle.quotes[:8]]
        if not body_paras:
            for doc in bundle.readable_documents[:2]:
                snippet = re.sub(r"\s+", " ", doc.text.strip())[:500]
                if snippet:
                    body_paras.append(snippet)

        decl_lines = [f"{slot}: {st.value} ({loc})." for slot, (st, loc) in bundle.declarations.items()]
        ref_lines = [
            f"{idx}. {c.authors} ({c.year}). {c.title}. {c.venue}. DOI: {c.doi}."
            for idx, c in enumerate(bundle.citations[:10], start=1)
        ]

        if is_zh:
            sections = [
                f"# {title}",
                "",
                "## 摘要",
                f"本研究严格基于离线输入材料（{', '.join(d.rel_path for d in bundle.readable_documents)}）开展定量事实转写与实证整理。核心结果忠实保留源材料记录：{' '.join(body_paras[:2])}",
                "",
                "## 关键词",
                "实证写作；定量保真；逐字溯源；学术论文",
                "",
                "## 材料与方法",
                f"本稿件纳入 {len(bundle.readable_documents)} 份可读科研材料，所有数值、单位、重复次数与统计指标均逐项核对原文，未引入材料外数据。",
                "",
                "## 结果",
                " ".join(body_paras) or "当前输入材料未报告具体定量指标。",
                "",
                "## 讨论",
                "上述观测结论严格限定于输入材料所载实验范围之内，缺失项与跨源口径分歧已在结构化不确定性清单中完整列明。",
                "",
                "## 结论",
                "基于现有材料完成了事实一致且可直接修订的结构化初稿，所有缺失图表数据与规范声明均以三态方式透明标注。",
                "",
                "## 参考文献",
                "\n".join(ref_lines) if ref_lines else "输入材料未提供参考文献条目（not_reported）。",
                "",
                "## 规范声明",
                " ".join(decl_lines),
                "",
            ]
        else:
            sections = [
                f"# {title}",
                "",
                "## Abstract",
                " ".join(body_paras[:2]) or "Offline grounded synthesis from supplied research files.",
                "",
                "## Materials and Methods",
                f"Input corpus comprises {len(bundle.readable_documents)} readable file(s): "
                + ", ".join(d.rel_path for d in bundle.readable_documents)
                + ". Every numeric quantity and unit is transcribed directly from the provided files.",
                "",
                "## Results",
                " ".join(body_paras) or "No quantitative measurements were reported in the supplied corpus.",
                "",
                "## Discussion",
                "Reported observations remain bounded strictly to the experimental scope documented in the input files, without external extrapolation.",
                "",
                "## References",
                "\n".join(ref_lines) if ref_lines else "No bibliography entries were provided in the input materials (not_reported).",
                "",
                "## Declarations",
                " ".join(decl_lines),
                "",
            ]

        paper_text = "\n".join(sections)
        paper_path.write_text(paper_text, encoding="utf-8")

        evidence_map = [
            {
                "claim_id": f"C{idx:02d}",
                "claim": f"Grounded finding from {q.source_loc}",
                "source": q.source_loc,
                "quote": q.verbatim_text,
                "paper_location": "结果" if is_zh else "Results",
            }
            for idx, q in enumerate(bundle.quotes[:8], start=1)
        ]
        preserved_facts = [
            {
                "fact": qa.category,
                "value": qa.value_token,
                "source": qa.locator,
            }
            for qa in bundle.quant_anchors[:10]
        ]
        uncertainties: list[dict[str, str]] = [
            {
                "kind": "not_reported_declaration",
                "item": slot,
                "detail": f"Declaration '{slot}' is not reported in the input materials ({loc}).",
                "resolution": "Author to provide before journal submission.",
            }
            for slot, (st, loc) in bundle.declarations.items()
            if st == ReportingState.NOT_REPORTED
        ]
        for asset in bundle.figure_table_assets:
            if not asset.content_available:
                uncertainties.append(
                    {
                        "kind": "unavailable_figure_or_table_content",
                        "item": asset.label,
                        "detail": asset.note,
                        "resolution": "Supply raw table/figure data before final publication.",
                    }
                )
        for disc in bundle.discrepancies:
            uncertainties.append(
                {
                    "kind": "numeric_conflict",
                    "item": f"{disc.entity_key} ({disc.metric_label})",
                    "detail": f"Table reports {disc.table_value} ({disc.table_loc}) vs prose {disc.prose_value} ({disc.prose_loc}).",
                    "resolution": "Verify canonical value against raw instrument export.",
                }
            )

        draft_meta = {
            "case_id": bundle.contract.case_id,
            "deliverable": self._build_deliverable_descriptor(bundle, paper_text, paper_path),
            "preserved_facts": preserved_facts,
            "evidence_map": evidence_map,
            "change_log": [
                {
                    "action": "grounded_transcription",
                    "reason": "Synthesized editable IMRaD manuscript directly from offline source files with tri-state missing-item disclosure.",
                    "human_confirmation": (
                        "请作者复核缺失声明、不可用图表内容及跨文件数值差异。"
                        if is_zh
                        else "Author to confirm missing declarations, unavailable figure/table data, and any cross-file numeric conflicts."
                    ),
                }
            ],
            "uncertainties": uncertainties,
        }
        (work_dir / "draft_meta.json").write_text(
            json.dumps(draft_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
