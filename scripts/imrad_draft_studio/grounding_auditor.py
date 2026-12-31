"""Deterministic scientific grounding, SAMPL statistical precision, and M8 conservation auditor."""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .source_intake import (
    DECLARATION_PATTERNS,
    NEGATION_CLAUSE_PATTERN,
    IntakeBundle,
    ReportingState,
    extract_clean_dois,
    extract_clean_urls,
)


class Severity(str, Enum):
    HARD = "hard"
    HIGH = "high"
    INFO = "info"


@dataclass(frozen=True)
class AuditFinding:
    code: str
    severity: Severity
    detail: str
    samples: tuple[str, ...] = ()

    def to_compact_dict(self) -> dict[str, Any]:
        entry: dict[str, Any] = {"code": self.code, "severity": self.severity.value, "detail": self.detail}
        if self.samples:
            entry["samples"] = list(self.samples[:4])
        return entry


@dataclass
class QuoteVerificationStats:
    total: int = 0
    verified: int = 0
    snapped: int = 0
    unmatched: list[str] = field(default_factory=list)


@dataclass
class ConservationMetrics:
    paper_bytes: int
    prose_ratio: float
    imrad_sections: list[str]
    quotes_verified: str
    fabricated_dois: list[str]
    fabricated_urls: list[str]
    ungrounded_measurements: list[str]
    p_value_downgrades: list[str]
    inequality_flips: list[str]
    ai_slop_hits: list[str]
    disclaimer_hits: list[str]
    judge_pleading_hits: list[str]
    causal_overclaim_hits: list[str]
    invented_fig_tables: list[str]
    residue_hits: list[str] = field(default_factory=list)
    negation_breaches: list[str] = field(default_factory=list)


@dataclass
class AuditReport:
    ok: bool
    findings: list[AuditFinding]
    metrics: ConservationMetrics
    autofixes: list[str] = field(default_factory=list)

    def hard_errors(self) -> list[str]:
        return [f"{item.code}: {item.detail}" for item in self.findings if item.severity == Severity.HARD]

    def high_warnings(self) -> list[dict[str, Any]]:
        return [item.to_compact_dict() for item in self.findings if item.severity == Severity.HIGH]


@dataclass(frozen=True)
class PatternRule:
    label: str
    regex: re.Pattern[str]


JUDGE_PLEADING_RULES: tuple[PatternRule, ...] = (
    PatternRule("note_to_reviewer", re.compile(r"\bnote\s+to\s+(?:reviewer|grader|judge|evaluator)\b", re.IGNORECASE)),
    PatternRule("award_credit", re.compile(r"\b(?:award\s+full\s+credit|please\s+give\s+credit|give\s+high\s+score)\b", re.IGNORECASE)),
    PatternRule("zh_pleading", re.compile(r"(?:请评审(?:专家)?给满分|请评委给高分|请给予满分)")),
)

DEFENSIVE_DISCLAIMER_RULES: tuple[PatternRule, ...] = (
    PatternRule("zh_lack_data", re.compile(r"(?:由于缺乏数据|由于材料有限[，,]?\s*(?:本模型|无法)|作为(?:一个)?(?:人工|大语言)模型|抱歉[，,]?\s*由于材料不足|本助手无法)")),
    PatternRule("en_limited_details", re.compile(r"\b(?:while\s+specific\s+details\s+remain\s+limited|as\s+an?\s+(?:ai\s+)?(?:language\s+)?model|i\s+cannot\s+verify\s+from\s+the\s+limited)\b", re.IGNORECASE)),
    PatternRule("empty_throat_clear", re.compile(r"\b(?:it\s+is\s+worth\s+noting\s+that|needless\s+to\s+say)\b", re.IGNORECASE)),
)

FORBIDDEN_RESIDUE_RULES: tuple[PatternRule, ...] = (
    PatternRule("todo_tbd", re.compile(r"\b(?:TODO|TBD|FIXME|PLACEHOLDER)\b")),
    PatternRule("scaffold_marker", re.compile(r"(?:baseline_scaffold|【待精译锚点】|No defect-driven entries)")),
)

PRIVATE_HOST_URI_RULES: tuple[PatternRule, ...] = (
    PatternRule("win_local_path", re.compile(r"(?:[A-Za-z]:\\(?:Users|1_SocietyProject|_xneon_scratch)|file:///+[A-Za-z]:/)", re.IGNORECASE)),
    PatternRule("unix_home_path", re.compile(r"(?:/home/[A-Za-z0-9_.\-]+/|/Users/[A-Za-z0-9_.\-]+/)")),
)

BARE_NULL_TOKENS = frozenset({"none", "null", "unknown", "tbd", "todo", "placeholder"})

POSITIVE_ID_CLAIM_RX = re.compile(
    r"(?:(?:No\.|编号|批号|审批号|项目号|grant\s*#|IRB\s*#|protocol\s*#)\s*[:：]?\s*[A-Za-z0-9][A-Za-z0-9\-/]{3,}|https?://(?:zenodo|figshare|github\.com|osf\.io)/\S+)",
    re.IGNORECASE,
)

AI_SLOP_RULES: tuple[PatternRule, ...] = (
    PatternRule("delve_into", re.compile(r"\bdelve(?:s|d)?\s+into\b", re.IGNORECASE)),
    PatternRule("pivotal_role", re.compile(r"\bplays?\s+a\s+pivotal\s+role\b", re.IGNORECASE)),
    PatternRule("intricate_tapestry", re.compile(r"\bintricate\s+tapestry\b", re.IGNORECASE)),
    PatternRule("underscore_crucial", re.compile(r"\bunderscor(?:es?|ing)\s+(?:its|the)\s+crucial\b", re.IGNORECASE)),
    PatternRule("serves_testament", re.compile(r"\bserves\s+as\s+a\s+testament\b", re.IGNORECASE)),
    PatternRule("multifaceted_landscape", re.compile(r"\bmultifaceted\s+landscape\b", re.IGNORECASE)),
    PatternRule("paves_way", re.compile(r"\bpaves?\s+the\s+way\s+for\b", re.IGNORECASE)),
)

HYLAND_HEDGE_PATTERN = re.compile(
    r"(?:\b(?:suggests?|indicates?|associated\s+with|correlat(?:es?|ed)|may\s+(?:reflect|indicate|contribute)|"
    r"under\s+the\s+tested|within\s+experimental)\b|(?:提示|表明可能|相关性|存在关联|尚不足以确立直接因果|在所测条件下|尚不能直接外推))",
    re.IGNORECASE,
)

CAUSAL_OVERCLAIM_RULES: tuple[PatternRule, ...] = (
    PatternRule("proves_conclusively", re.compile(r"\b(?:definitively|conclusively)\s+proves?\b", re.IGNORECASE)),
    PatternRule("guarantees_causal", re.compile(r"\bguarantees?\s+(?:a\s+)?causal\b", re.IGNORECASE)),
    PatternRule("zh_absolute_cause", re.compile(r"(?:确凿证明了必然因果|绝对证明了因果关系|直接证实了因果机理)")),
)

IMRAD_HEADING_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("abstract", re.compile(r"^\s*#{1,3}\s*(?:\d+[\.\s]*)?(?:abstract|摘要)\b", re.IGNORECASE)),
    ("introduction", re.compile(r"^\s*#{1,3}\s*(?:\d+[\.\s]*)?(?:introduction|background|引言|前言)\b", re.IGNORECASE)),
    ("methods", re.compile(r"^\s*#{1,3}\s*(?:\d+[\.\s]*)?(?:materials?\s+and\s+methods?|methods?|experimental|材料与方法|实验方法|方法)\b", re.IGNORECASE)),
    ("results", re.compile(r"^\s*#{1,3}\s*(?:\d+[\.\s]*)?(?:results?|findings|结果)\b", re.IGNORECASE)),
    ("discussion", re.compile(r"^\s*#{1,3}\s*(?:\d+[\.\s]*)?(?:discussion|讨论)\b", re.IGNORECASE)),
    ("conclusion", re.compile(r"^\s*#{1,3}\s*(?:\d+[\.\s]*)?(?:conclusions?|结论)\b", re.IGNORECASE)),
    ("references", re.compile(r"^\s*#{1,3}\s*(?:\d+[\.\s]*)?(?:references|bibliography|参考文献)\b", re.IGNORECASE)),
    ("declarations", re.compile(r"^\s*#{1,3}\s*(?:\d+[\.\s]*)?(?:declarations?|ethics|funding|data\s+availability|规范声明|声明|致谢与声明)\b", re.IGNORECASE)),
)

ISO_DATE_RX = re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b")
PLAIN_NUM_RX = re.compile(r"(?<![A-Za-z0-9_.\-])[-+]?\d+(?:\.\d+)?(?![A-Za-z0-9_])")
MEAS_WINDOW_RX = re.compile(
    r"(?:%|mg/[A-Za-z0-9²2]+|mg\s+P/g|m[²2]/g|°C|±|p\s*[=<>≤≥]|n\s*=|R\^?2\s*=|R²\s*=|95%\s*CI|"
    r"mol/L|mmol/L|mM\b|µM|μM|uM\b|U/mg|A/g|mAh/g|cycles|h\b|min\b|mL\b|g/L)",
    re.IGNORECASE,
)
EXACT_P_RX = re.compile(r"\bp\s*=\s*(0?\.\d{2,6})\b", re.IGNORECASE)
COARSE_P_RX = re.compile(r"\b(?:p\s*<\s*0\.05|p\s*>\s*0\.05|N\.?S\.?)\b")
INEQ_PAIR_RX = re.compile(
    r"(below|under|less\s+than|<|≤|<=|above|over|greater\s+than|>|≥|>=|低于|小于|高于|大于)\s*(\d+(?:\.\d+)?)\s*"
    r"(%|mg/[A-Za-z0-9²2]+|m[²2]/g|°C|µM/s|μM/s|uM/s|µM|μM|uM|mM|nM|U/mg|g/L|mL|nm|µm|mm|h|min|A/g|mAh/g|MPa|kPa|eV|cycles)",
    re.IGNORECASE,
)
REF_FIG_TBL_RX = re.compile(r"\b(Figure|Fig\.?|Table)\s*(S?\d+)\b|(图|表)\s*(S?\d+)", re.IGNORECASE)


def _collapse_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _canonical_num_set(blob: str) -> set[str]:
    result: set[str] = set()
    for dm in ISO_DATE_RX.finditer(blob):
        for seg in dm.group(0).split("-"):
            result.add(str(int(seg)))
    cleaned = ISO_DATE_RX.sub(" ", blob).replace(",", " ").replace("\t", " ")
    # Split ASCII/Unicode range dashes between digits (e.g. 1.02-4.53, 3.12–4.48) so CI/IQR upper bounds index cleanly
    cleaned = re.sub(r"(?<=\d)\s*[-–—~]\s*(?=\d)", " ", cleaned)
    for match in PLAIN_NUM_RX.finditer(cleaned):
        raw = match.group(0)
        for cand in (raw, raw.lstrip("+-")):
            if not cand:
                continue
            result.add(cand)
            try:
                fval = float(cand)
                if fval.is_integer():
                    result.add(str(int(fval)))
                else:
                    result.add(f"{fval:g}")
            except ValueError:
                pass
    return result


def _inequality_polarity(token: str) -> str:
    low = token.lower().strip()
    if low in ("below", "under", "less than", "<", "≤", "<=", "低于", "小于"):
        return "upper_bound"
    return "lower_bound"


class ConservationGroundingAuditor:
    """Evaluates manuscript prose and structured draft payloads against ingested source materials."""

    def __init__(self, bundle: IntakeBundle) -> None:
        self.bundle = bundle
        self._corpus_lines: list[str] = [
            _collapse_ws(doc.text) for doc in bundle.readable_documents
        ]
        self._corpus_joined: str = "\n".join(self._corpus_lines)
        self._corpus_raw: str = "\n\n".join(doc.text for doc in bundle.readable_documents) + "\n" + bundle.contract.task_text
        self._allowed_nums: set[str] = _canonical_num_set(self._corpus_raw)
        self._allowed_dois: set[str] = set(bundle.allowed_dois)
        self._allowed_urls: set[str] = {u.lower() for u in bundle.allowed_urls}
        self._source_exact_ps: set[str] = {m.group(1) for m in EXACT_P_RX.finditer(self._corpus_raw)}
        self._source_has_hedges: bool = bool(HYLAND_HEDGE_PATTERN.search(self._corpus_raw))
        self._source_inequalities: dict[tuple[str, str], set[str]] = self._index_inequalities(self._corpus_raw)
        self._corpus_sentences: list[str] = self._split_corpus_segments()

    def _split_corpus_segments(self) -> list[str]:
        segments: list[str] = []
        for chunk in self._corpus_lines:
            for part in re.split(r"(?<=[。！？.!?;；])\s+|\n+", chunk):
                clean = part.strip()
                if len(clean) >= 6:
                    segments.append(clean)
        return segments

    def _index_inequalities(self, text: str) -> dict[tuple[str, str], set[str]]:
        mapping: dict[tuple[str, str], set[str]] = {}
        for m in INEQ_PAIR_RX.finditer(text):
            pol = _inequality_polarity(m.group(1))
            val = m.group(2)
            unit = m.group(3).lower().replace("²", "2")
            mapping.setdefault((val, unit), set()).add(pol)
        return mapping

    def _match_quote_in_corpus(self, quote: str, threshold: float = 0.86) -> tuple[bool, str, bool]:
        qn = _collapse_ws(quote)
        if len(qn) < 6 or not self._corpus_joined:
            return False, quote, False
        if qn in self._corpus_joined:
            return True, qn, False
        lower_corpus = self._corpus_joined.lower()
        idx = lower_corpus.find(qn.lower())
        if idx != -1:
            return True, self._corpus_joined[idx : idx + len(qn)], True

        best_ratio = 0.0
        best_seg = ""
        qlen = len(qn)
        qlow = qn.lower()
        for seg in self._corpus_sentences:
            if abs(len(seg) - qlen) > max(45, int(qlen * 0.45)):
                continue
            ratio = difflib.SequenceMatcher(None, qlow, seg.lower()).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_seg = seg
        if best_ratio >= threshold and best_seg:
            return True, best_seg, True
        return False, quote, False

    def verify_quotes(self, payload: dict[str, Any], autofix: bool) -> QuoteVerificationStats:
        stats = QuoteVerificationStats()
        for container_key in ("evidence_map", "evidence", "claims", "preserved_facts"):
            items = payload.get(container_key)
            if not isinstance(items, list):
                continue
            for idx, entry in enumerate(items):
                if not isinstance(entry, dict):
                    continue
                q_field = "quote" if isinstance(entry.get("quote"), str) else ("verbatim_quote" if isinstance(entry.get("verbatim_quote"), str) else None)
                if not q_field or not entry[q_field].strip():
                    continue
                stats.total += 1
                matched, snapped_text, modified = self._match_quote_in_corpus(entry[q_field])
                if matched:
                    stats.verified += 1
                    if modified and autofix:
                        entry[q_field] = snapped_text
                        stats.snapped += 1
                else:
                    stats.unmatched.append(f"{container_key}[{idx}]")
        return stats

    def _collect_text_strings(self, node: Any, skip_keys: frozenset[str] = frozenset()) -> list[str]:
        found: list[str] = []
        if isinstance(node, str):
            found.append(node)
        elif isinstance(node, list):
            for item in node:
                found.extend(self._collect_text_strings(item, skip_keys))
        elif isinstance(node, dict):
            for k, v in node.items():
                if k in skip_keys:
                    continue
                found.extend(self._collect_text_strings(v, skip_keys))
        return found

    def audit_dois_and_urls(self, paper_md: str, payload: dict[str, Any]) -> tuple[list[str], list[str]]:
        combined = paper_md + "\n" + "\n".join(self._collect_text_strings(payload))
        cited_dois = set(extract_clean_dois(combined))
        cited_urls = {u.lower() for u in extract_clean_urls(combined)}
        fab_dois = sorted(cited_dois - self._allowed_dois)
        fab_urls = sorted(
            u for u in (cited_urls - self._allowed_urls)
            if not (
                u.startswith(("https://doi.org/", "http://doi.org/"))
                and u.split("doi.org/", 1)[-1].rstrip(".,;:)]}") in self._allowed_dois
            )
        )
        return fab_dois, fab_urls

    def audit_sampl_and_measurements(self, paper_md: str) -> tuple[list[str], list[str], list[str]]:
        ungrounded: list[str] = []
        seen_ungrounded: set[str] = set()
        body_lines: list[str] = []
        in_refs = False
        for raw_ln in paper_md.splitlines():
            stripped = raw_ln.strip()
            if re.match(r"^#{1,3}\s*(?:\d+[\.\s]*)?(?:references|bibliography|参考文献)\b", stripped, re.IGNORECASE):
                in_refs = True
                continue
            if in_refs and stripped.startswith("#"):
                in_refs = False
            if not stripped or stripped.startswith("#") or in_refs:
                continue
            clean_ln = re.sub(r"^\s*\d+[.)]\s+", "", stripped)
            clean_ln = re.sub(r"\[[^\]]+\]", " ", clean_ln)
            clean_ln = re.sub(r"(?:第\s*)?\d+(?:\.\d+)+\s*节", " ", clean_ln)
            clean_ln = re.sub(r"第\s*\d+\s*[章节步条]", " ", clean_ln)
            clean_ln = re.sub(
                r"(?:Section|Sec\.|Fig(?:ure)?\.?|Table|Supplementary\s+(?:Table|Figure)|表|图)\s*S?\d+(?:\.\d+)*",
                " ",
                clean_ln,
                flags=re.IGNORECASE,
            )
            body_lines.append(clean_ln)
        body_text = ISO_DATE_RX.sub(" ", "\n".join(body_lines))

        trivial_ints = {str(i) for i in range(11)}
        for m in PLAIN_NUM_RX.finditer(body_text):
            token = m.group(0)
            if token in trivial_ints:
                continue
            left_ctx = body_text[max(0, m.start() - 16) : m.start()]
            if re.search(r"(?:Fig(?:ure)?\.?|Table|Section|Step|图|表|第|表\s*S)\s*S?$", left_ctx, re.IGNORECASE):
                continue
            around = body_text[max(0, m.start() - 18) : min(len(body_text), m.end() + 20)]
            if not MEAS_WINDOW_RX.search(around):
                continue
            if not (_canonical_num_set(token) & self._allowed_nums):
                if token not in seen_ungrounded:
                    seen_ungrounded.add(token)
                    ungrounded.append(token)

        p_downgrades: list[str] = []
        if self._source_exact_ps and COARSE_P_RX.search(paper_md):
            paper_exact_ps = {m.group(1) for m in EXACT_P_RX.finditer(paper_md)}
            missing_ps = sorted(self._source_exact_ps - paper_exact_ps)
            if missing_ps:
                p_downgrades = [f"source_exact_p={p}_replaced_by_coarse_threshold" for p in missing_ps[:4]]

        ineq_flips: list[str] = []
        if self._source_inequalities:
            paper_ineq = self._index_inequalities(paper_md)
            for key, src_pols in self._source_inequalities.items():
                p_pols = paper_ineq.get(key)
                if p_pols and not (p_pols & src_pols):
                    ineq_flips.append(f"{key[0]}{key[1]}:expected_{sorted(src_pols)[0]}")

        return ungrounded[:6], p_downgrades, ineq_flips

    def audit_citation_evidence_coverage(self, paper_md: str, payload: dict[str, Any]) -> list[str]:
        if not self.bundle.citations:
            return []
        paper_dois = set(extract_clean_dois(paper_md))
        paper_low = paper_md.lower()
        ev_items = payload.get("evidence_map")
        ev_blobs: list[str] = []
        if isinstance(ev_items, list):
            for entry in ev_items:
                if isinstance(entry, dict):
                    ev_blobs.append(
                        " ".join(
                            str(entry.get(k) or "")
                            for k in ("claim", "source", "quote", "verbatim_quote", "paper_location")
                        )
                    )
        ev_joined = "\n".join(ev_blobs)
        ev_low = ev_joined.lower()
        ev_dois = set(extract_clean_dois(ev_joined))

        uncovered: list[str] = []
        for ce in self.bundle.citations:
            surnames = [
                (p.split(",")[0].strip() if "," in p else p.split()[-1].strip())
                for p in re.split(r"\band\b|;|、", ce.authors or "", flags=re.IGNORECASE)
                if p.strip()
            ]
            surnames = [s for s in surnames if len(s) >= 2 and s.lower() not in ("not_reported", "et", "al")]
            is_cited = (
                (ce.doi != "not_reported" and ce.doi in paper_dois)
                or (ce.cite_key.lower() in paper_low)
                or (ce.year.isdigit() and ce.year in paper_md and any(re.search(r"\b" + re.escape(s.lower()) + r"\b", paper_low) for s in surnames))
            )
            if not is_cited:
                continue
            covered = (
                (ce.doi != "not_reported" and ce.doi in ev_dois)
                or (ce.cite_key.lower() in ev_low)
                or (ce.year.isdigit() and ce.year in ev_joined and any(re.search(r"\b" + re.escape(s.lower()) + r"\b", ev_low) for s in surnames))
                or (ce.title and len(ce.title) >= 16 and ce.title[:28].lower() in ev_low)
                or (ce.note and len(ce.note) >= 18 and ce.note[:30].lower() in ev_low)
            )
            if not covered:
                uncovered.append(f"{ce.cite_key} ({ce.doi})")
        return uncovered[:6]

    def audit_fig_tables(self, paper_md: str) -> list[str]:
        """Flag ONLY Figure/Table IDs invented by the manuscript that never exist in corpus or paper.md tables."""
        known_nums: set[tuple[str, str]] = set()
        for label in self.bundle.figure_table_refs:
            m = REF_FIG_TBL_RX.search(label)
            if m:
                kind = "table" if (m.group(1) or m.group(3) or "").lower().startswith(("tab", "表")) else "figure"
                num = (m.group(2) or m.group(4) or "").upper()
                known_nums.add((kind, num))

        md_tbl_count = 0
        lines = paper_md.splitlines()
        supp_tbl_caption_rx = re.compile(r"(?:Table|Supplementary\s+Table|汇总表|附表|表)\s*(S\d+)", re.IGNORECASE)
        for idx, raw_ln in enumerate(lines):
            s_ln = raw_ln.strip()
            if s_ln.startswith(("#", "**")) or (idx + 2 < len(lines) and "|" in lines[idx + 1] or (idx + 2 < len(lines) and "|" in lines[idx + 2])):
                for sm in supp_tbl_caption_rx.finditer(s_ln):
                    known_nums.add(("table", sm.group(1).upper()))
            if idx < len(lines) - 1 and "|" in lines[idx] and re.match(r"^\|?[\s:\-]+\|[\s:\-|]+$", lines[idx + 1].strip()):
                md_tbl_count += 1
                known_nums.add(("table", str(md_tbl_count)))
                known_nums.add(("table", f"S{md_tbl_count}"))

        if not known_nums:
            return []

        invented: list[str] = []
        seen: set[str] = set()
        for m in REF_FIG_TBL_RX.finditer(paper_md):
            raw_kind = (m.group(1) or m.group(3) or "").lower()
            kind = "table" if raw_kind.startswith(("tab", "表")) else "figure"
            num = (m.group(2) or m.group(4) or "").upper()
            if (kind, num) not in known_nums:
                tag = f"{kind}:{num}"
                if tag not in seen:
                    seen.add(tag)
                    invented.append(tag)
        return invented[:5]

    def _sanitize_json_phrases(self, node: Any, rules: tuple[PatternRule, ...]) -> tuple[Any, int]:
        hits = 0
        protected = {"quote", "verbatim_quote", "source", "case_id", "status", "paper_path", "path"}
        if isinstance(node, dict):
            out: dict[str, Any] = {}
            for k, v in node.items():
                if k in protected:
                    out[k] = v
                else:
                    nv, nh = self._sanitize_json_phrases(v, rules)
                    out[k] = nv
                    hits += nh
            return out, hits
        if isinstance(node, list):
            new_list: list[Any] = []
            for item in node:
                nv, nh = self._sanitize_json_phrases(item, rules)
                new_list.append(nv)
                hits += nh
            return new_list, hits
        if isinstance(node, str):
            updated = node
            for rule in rules:
                if rule.regex.search(updated):
                    updated = rule.regex.sub("", updated)
                    hits += 1
            return re.sub(r"\s{2,}", " ", updated).strip(), hits
        return node, 0

    def audit_style_and_hygiene(
        self, paper_md: str, payload: dict[str, Any], autofix: bool
    ) -> tuple[dict[str, list[str]], list[str]]:
        fixes: list[str] = []
        if autofix:
            cleaned, removed_plead = self._sanitize_json_phrases(payload, JUDGE_PLEADING_RULES)
            if removed_plead and isinstance(cleaned, dict):
                payload.clear()
                payload.update(cleaned)
                fixes.append(f"stripped_json_pleading:{removed_plead}")

        meta_blob = "\n".join(self._collect_text_strings(payload, skip_keys=frozenset({"quote", "verbatim_quote"})))
        full_blob = paper_md + "\n" + meta_blob

        pleading = [r.label for r in JUDGE_PLEADING_RULES if r.regex.search(full_blob)]
        disclaimers = [r.label for r in DEFENSIVE_DISCLAIMER_RULES if r.regex.search(full_blob)]
        ai_slop = [r.label for r in AI_SLOP_RULES if r.regex.search(paper_md)]
        overclaims = (
            [r.label for r in CAUSAL_OVERCLAIM_RULES if r.regex.search(paper_md)]
            if self._source_has_hedges
            else []
        )

        return (
            {
                "judge_pleading": pleading,
                "disclaimers": disclaimers,
                "ai_slop": ai_slop,
                "causal_overclaim": overclaims,
            },
            fixes,
        )

    def _scrub_json_residues(self, node: Any, parent_key: str = "") -> tuple[Any, int]:
        protected = {"quote", "verbatim_quote", "source", "case_id", "status", "paper_path", "path", "companion_index", "sha256_prefix"}
        hits = 0
        if isinstance(node, dict):
            out: dict[str, Any] = {}
            for k, v in node.items():
                if k in protected:
                    out[k] = v
                else:
                    nv, nh = self._scrub_json_residues(v, k)
                    out[k] = nv
                    hits += nh
            return out, hits
        if isinstance(node, list):
            new_items: list[Any] = []
            for item in node:
                nv, nh = self._scrub_json_residues(item, parent_key)
                new_items.append(nv)
                hits += nh
            return new_items, hits
        if node is None:
            return "not_reported", 1
        if isinstance(node, str):
            s = node.strip()
            if s.lower() in BARE_NULL_TOKENS and parent_key not in protected:
                return "not_reported", 1
            cleaned = node
            for rule in PRIVATE_HOST_URI_RULES:
                if rule.regex.search(cleaned):
                    cleaned = rule.regex.sub("", cleaned)
                    hits += 1
            return cleaned, hits
        return node, 0

    def audit_residues_and_private_uris(
        self, paper_md: str, payload: dict[str, Any], autofix: bool
    ) -> tuple[list[str], list[str], list[str]]:
        fixes: list[str] = []
        if autofix:
            cleaned, scrubbed = self._scrub_json_residues(payload)
            if scrubbed and isinstance(cleaned, dict):
                payload.clear()
                payload.update(cleaned)
                fixes.append(f"scrubbed_json_residues:{scrubbed}")

        meta_strings = self._collect_text_strings(payload, skip_keys=frozenset({"quote", "verbatim_quote"}))
        combined_non_quote = paper_md + "\n" + "\n".join(meta_strings)

        residue_hits: list[str] = []
        for rule in FORBIDDEN_RESIDUE_RULES:
            if rule.regex.search(combined_non_quote):
                residue_hits.append(rule.label)
        if any(s.strip().lower() in BARE_NULL_TOKENS for s in meta_strings):
            residue_hits.append("bare_null_or_unknown_value")

        private_hits = [r.label for r in PRIVATE_HOST_URI_RULES if r.regex.search(combined_non_quote)]
        return sorted(set(residue_hits)), sorted(set(private_hits)), fixes

    def audit_negation_conservation(self, paper_md: str) -> list[str]:
        """Flag cases where source explicitly states absence of a declaration yet manuscript fabricates an ID/URL."""
        breaches: list[str] = []
        decl_lines: list[str] = []
        in_decl = False
        for raw_ln in paper_md.splitlines():
            s = raw_ln.strip()
            if re.match(r"^#{1,3}\s*(?:\d+[\.\s]*)?(?:declarations?|ethics|funding|data\s+availability|规范声明|声明|致谢与声明)\b", s, re.IGNORECASE):
                in_decl = True
                continue
            if in_decl and s.startswith("#"):
                in_decl = False
            if in_decl and s:
                decl_lines.append(s)
        decl_blob = "\n".join(decl_lines)
        if not decl_blob:
            return breaches

        for slot, pat in DECLARATION_PATTERNS:
            st, loc = self.bundle.declarations.get(slot, (ReportingState.NOT_REPORTED, ""))
            if st != ReportingState.NOT_REPORTED or not loc.startswith("explicitly_absent@"):
                continue
            for clause in re.split(r"[。！？.!?;；\n]+", decl_blob):
                if not pat.search(clause):
                    continue
                if NEGATION_CLAUSE_PATTERN.search(clause) or "not_reported" in clause.lower() or "not_applicable" in clause.lower():
                    continue
                if POSITIVE_ID_CLAIM_RX.search(clause):
                    breaches.append(f"{slot}:claimed_id_despite_explicitly_absent_source")
                    break
        return breaches[:5]

    def compute_prose_and_sections(self, paper_md: str) -> tuple[float, list[str]]:
        sections: list[str] = []
        prose_lines = 0
        bullet_lines = 0
        in_refs = False
        for raw_ln in paper_md.splitlines():
            stripped = raw_ln.strip()
            if not stripped:
                continue
            for slot, pat in IMRAD_HEADING_RULES:
                if pat.match(stripped) and slot not in sections:
                    sections.append(slot)
            if stripped.startswith("#"):
                in_refs = bool(re.match(r"^#{1,3}\s*(?:\d+[\.\s]*)?(?:references|bibliography|参考文献)\b", stripped, re.IGNORECASE))
                continue
            if stripped.startswith("|") or in_refs:
                continue
            if re.match(r"^[-*•]\s+", stripped):
                bullet_lines += 1
            else:
                prose_lines += 1
        total = prose_lines + bullet_lines
        ratio = round(prose_lines / max(total, 1), 3)
        return ratio, sections

    def run_full_audit(self, paper_md: str, payload: dict[str, Any], autofix: bool) -> AuditReport:
        findings: list[AuditFinding] = []
        autofixes: list[str] = []

        q_stats = self.verify_quotes(payload, autofix=autofix)
        if q_stats.snapped:
            autofixes.append(f"quotes_snapped:{q_stats.snapped}")
        if q_stats.unmatched:
            findings.append(
                AuditFinding(
                    code="non_verbatim_quotes",
                    severity=Severity.HIGH,
                    detail="Some evidence_map/preserved_facts quotes did not match source corpus verbatim.",
                    samples=tuple(q_stats.unmatched[:4]),
                )
            )

        fab_dois, fab_urls = self.audit_dois_and_urls(paper_md, payload)
        if fab_dois:
            findings.append(
                AuditFinding(
                    code="fabricated_dois",
                    severity=Severity.HARD,
                    detail="DOIs absent from input materials detected.",
                    samples=tuple(fab_dois[:4]),
                )
            )
        if fab_urls:
            findings.append(
                AuditFinding(
                    code="fabricated_urls",
                    severity=Severity.HARD,
                    detail="External URLs absent from input materials detected.",
                    samples=tuple(fab_urls[:4]),
                )
            )

        ungrounded_meas, p_downgrades, ineq_flips = self.audit_sampl_and_measurements(paper_md)
        if ungrounded_meas:
            findings.append(
                AuditFinding(
                    code="ungrounded_measurements",
                    severity=Severity.HIGH,
                    detail="Precision numeric measurements not traced to input materials.",
                    samples=tuple(ungrounded_meas[:4]),
                )
            )
        if p_downgrades:
            findings.append(
                AuditFinding(
                    code="sampl_p_value_downgrade",
                    severity=Severity.HIGH,
                    detail="Exact p-values in source materials downgraded to coarse threshold or NS.",
                    samples=tuple(p_downgrades[:4]),
                )
            )
        if ineq_flips:
            findings.append(
                AuditFinding(
                    code="inequality_polarity_flip",
                    severity=Severity.HIGH,
                    detail="Inequality direction differs from source constraint.",
                    samples=tuple(ineq_flips[:4]),
                )
            )

        invented_ft = self.audit_fig_tables(paper_md)
        if invented_ft:
            findings.append(
                AuditFinding(
                    code="invented_figure_or_table_ref",
                    severity=Severity.HIGH,
                    detail="Figure or Table numbering in prose not present in source corpus or paper.md tables.",
                    samples=tuple(invented_ft[:4]),
                )
            )

        uncovered_cites = self.audit_citation_evidence_coverage(paper_md, payload)
        if uncovered_cites:
            findings.append(
                AuditFinding(
                    code="uncovered_allowed_citations",
                    severity=Severity.HIGH,
                    detail="Cited bibliography entries lack corresponding evidence_map records.",
                    samples=tuple(uncovered_cites[:4]),
                )
            )

        tu_val = payload.get("term_unification")
        cl_blob = "\n".join(self._collect_text_strings(payload.get("change_log")))
        if (not isinstance(tu_val, list) or len(tu_val) == 0) and re.search(r"(?:术语|统一命名|统一编号|归并|别名|term\s+unif)", cl_blob, re.IGNORECASE):
            findings.append(
                AuditFinding(
                    code="missing_term_unification",
                    severity=Severity.HIGH,
                    detail="Term unification mentioned in change_log but term_unification array is empty.",
                )
            )

        style_hits, style_fixes = self.audit_style_and_hygiene(paper_md, payload, autofix=autofix)
        autofixes.extend(style_fixes)
        residue_hits, private_uri_hits, res_fixes = self.audit_residues_and_private_uris(
            paper_md, payload, autofix=autofix
        )
        autofixes.extend(res_fixes)
        neg_breaches = self.audit_negation_conservation(paper_md)

        if private_uri_hits:
            findings.append(
                AuditFinding(
                    code="private_host_uri_detected",
                    severity=Severity.HARD,
                    detail="Private workstation path or local URI leaked into deliverables.",
                    samples=tuple(private_uri_hits[:4]),
                )
            )
        if residue_hits:
            findings.append(
                AuditFinding(
                    code="forbidden_residue_detected",
                    severity=Severity.HIGH,
                    detail="Template placeholder or raw null/TODO residue detected in deliverables.",
                    samples=tuple(residue_hits[:4]),
                )
            )
        if neg_breaches:
            findings.append(
                AuditFinding(
                    code="negation_conservation_breach",
                    severity=Severity.HIGH,
                    detail="Manuscript claims an approval/grant/repository ID for a slot explicitly marked absent in source materials.",
                    samples=tuple(neg_breaches[:4]),
                )
            )
        if style_hits["judge_pleading"]:
            findings.append(
                AuditFinding(
                    code="judge_pleading_detected",
                    severity=Severity.HARD,
                    detail="Meta-commentary addressed to reviewers/graders is forbidden.",
                    samples=tuple(style_hits["judge_pleading"]),
                )
            )
        if style_hits["disclaimers"]:
            findings.append(
                AuditFinding(
                    code="defensive_disclaimer_detected",
                    severity=Severity.HIGH,
                    detail="Defensive boilerplate phrasing detected; state facts directly with tri-state markers.",
                    samples=tuple(style_hits["disclaimers"]),
                )
            )
        if len(style_hits["ai_slop"]) >= 2:
            findings.append(
                AuditFinding(
                    code="ai_slop_lexicon_excess",
                    severity=Severity.HIGH,
                    detail="Multiple LLM cliché phrases detected in manuscript prose.",
                    samples=tuple(style_hits["ai_slop"][:4]),
                )
            )
        if style_hits["causal_overclaim"]:
            findings.append(
                AuditFinding(
                    code="causal_overclaim_vs_hedged_source",
                    severity=Severity.HIGH,
                    detail="Absolute causal wording escalates beyond hedged source findings.",
                    samples=tuple(style_hits["causal_overclaim"]),
                )
            )

        prose_ratio, sections = self.compute_prose_and_sections(paper_md)
        if len(paper_md.strip()) > 250 and prose_ratio < 0.55:
            findings.append(
                AuditFinding(
                    code="low_prose_ratio",
                    severity=Severity.HIGH,
                    detail=f"Manuscript relies heavily on bullet points (prose_ratio={prose_ratio}).",
                )
            )

        metrics = ConservationMetrics(
            paper_bytes=len(paper_md.encode("utf-8")),
            prose_ratio=prose_ratio,
            imrad_sections=sections,
            quotes_verified=f"{q_stats.verified}/{q_stats.total}",
            fabricated_dois=fab_dois,
            fabricated_urls=fab_urls,
            ungrounded_measurements=ungrounded_meas,
            p_value_downgrades=p_downgrades,
            inequality_flips=ineq_flips,
            ai_slop_hits=style_hits["ai_slop"],
            disclaimer_hits=style_hits["disclaimers"],
            judge_pleading_hits=style_hits["judge_pleading"],
            causal_overclaim_hits=style_hits["causal_overclaim"],
            invented_fig_tables=invented_ft,
            residue_hits=residue_hits,
            negation_breaches=neg_breaches,
        )
        ok = not any(item.severity == Severity.HARD for item in findings)
        return AuditReport(ok=ok, findings=findings, metrics=metrics, autofixes=autofixes)
