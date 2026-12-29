"""Deterministic research-material ingestion and compact writing-brief generator."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

try:
    import fitz as _pymupdf
except ImportError:
    _pymupdf = None

try:
    import pypdf as _pypdf
except ImportError:
    _pypdf = None

try:
    import docx as _python_docx
except ImportError:
    _python_docx = None

try:
    import openpyxl as _openpyxl
except ImportError:
    _openpyxl = None


class ReportingState(str, Enum):
    """Tri-state reporting status separating absent evidence from inapplicability."""

    REPORTED = "reported"
    NOT_REPORTED = "not_reported"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class ContractFieldSpec:
    name: str
    description: str
    expected_kind: str
    explicit_path: str | None = None
    required: bool = True


@dataclass(frozen=True)
class RuntimeContract:
    case_id: str
    case_id_explicit: bool
    fields: tuple[ContractFieldSpec, ...]
    status_choices: tuple[str, ...]
    task_text: str
    target_language: str
    source_meta: dict[str, Any]
    input_root: Path
    case_file_present: bool
    case_empty: bool

    @property
    def field_names(self) -> list[str]:
        return [spec.name for spec in self.fields]


@dataclass(frozen=True)
class SourceDocument:
    rel_path: str
    format_tag: str
    size_bytes: int
    sha256_prefix: str
    readable: bool
    qualitative_image: bool
    line_count: int
    text: str
    note: str = ""


@dataclass(frozen=True)
class ParsedTable:
    source_path: str
    table_label: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class CitationEntry:
    cite_key: str
    authors: str
    year: str
    title: str
    venue: str
    volume_pages: str
    doi: str
    note: str
    source_loc: str


@dataclass(frozen=True)
class QuantitativeAnchor:
    value_token: str
    context_line: str
    locator: str
    category: str


@dataclass(frozen=True)
class DiscrepancyAlert:
    entity_key: str
    metric_label: str
    unit_hint: str
    table_value: str
    table_loc: str
    prose_value: str
    prose_loc: str


@dataclass(frozen=True)
class FigureTableAsset:
    kind: str
    label: str
    content_available: bool
    source: str
    status: str
    note: str = ""
    graphic_file_available: bool = False
    backing_data_available: bool = False
    caption_source: str = ""


@dataclass(frozen=True)
class QuoteAnchor:
    qid: str
    source_loc: str
    verbatim_text: str


@dataclass
class IntakeBundle:
    contract: RuntimeContract
    documents: list[SourceDocument] = field(default_factory=list)
    tables: list[ParsedTable] = field(default_factory=list)
    citations: list[CitationEntry] = field(default_factory=list)
    quant_anchors: list[QuantitativeAnchor] = field(default_factory=list)
    discrepancies: list[DiscrepancyAlert] = field(default_factory=list)
    quotes: list[QuoteAnchor] = field(default_factory=list)
    declarations: dict[str, tuple[ReportingState, str]] = field(default_factory=dict)
    figure_table_assets: list[FigureTableAsset] = field(default_factory=list)
    figure_table_refs: tuple[str, ...] = ()
    allowed_dois: tuple[str, ...] = ()
    allowed_urls: tuple[str, ...] = ()
    full_read_files: tuple[str, ...] = ()

    @property
    def readable_documents(self) -> list[SourceDocument]:
        return [doc for doc in self.documents if doc.readable]

    def to_manifest_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.contract.case_id,
            "case_id_explicit": self.contract.case_id_explicit,
            "target_language": self.contract.target_language,
            "case_file_present": self.contract.case_file_present,
            "case_empty": self.contract.case_empty,
            "contract_fields": [asdict(spec) for spec in self.contract.fields],
            "status_choices": list(self.contract.status_choices),
            "documents": [
                {
                    "rel_path": doc.rel_path,
                    "format_tag": doc.format_tag,
                    "size_bytes": doc.size_bytes,
                    "sha256_prefix": doc.sha256_prefix,
                    "readable": doc.readable,
                    "qualitative_image": doc.qualitative_image,
                    "line_count": doc.line_count,
                    "note": doc.note,
                }
                for doc in self.documents
            ],
            "table_count": len(self.tables),
            "citation_count": len(self.citations),
            "discrepancies": [asdict(item) for item in self.discrepancies],
            "allowed_dois": list(self.allowed_dois),
            "allowed_urls": list(self.allowed_urls),
            "figure_table_refs": list(self.figure_table_refs),
            "figure_table_assets": [asdict(asset) for asset in self.figure_table_assets],
            "declarations": {
                slot: {"state": st.value, "locator": loc}
                for slot, (st, loc) in self.declarations.items()
            },
            "quotes": [asdict(q) for q in self.quotes],
            "full_read_files": list(self.full_read_files),
        }


TEXT_SUFFIXES = frozenset(
    {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".bib", ".tex", ".yaml", ".yml", ".ris"}
)
BINARY_DOC_SUFFIXES = frozenset({".pdf", ".docx", ".xlsx"})
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp", ".svg"})
CONTROL_FILENAMES = frozenset(
    {"case.json", "input.json", "example-input.json", "task.md", "result.json", "target-fields.json"}
)
EXCLUDED_TEMPLATE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\.example\.json$", re.IGNORECASE),
    re.compile(r"\.template\.json$", re.IGNORECASE),
    re.compile(r"\.schema\.json$", re.IGNORECASE),
    re.compile(r"agent_judg?e?ment.*\.json$", re.IGNORECASE),
    re.compile(r"judg?e?ment.*template", re.IGNORECASE),
)

LIST_FIELD_KEYWORDS = (
    "evidence",
    "map",
    "fact",
    "change",
    "log",
    "uncertaint",
    "missing",
    "conflict",
    "citation",
    "reference",
    "list",
    "issue",
)

INLINE_CONTENT_KEYS = frozenset(
    {
        "materials",
        "material",
        "content",
        "draft",
        "notes",
        "lab_notes",
        "references",
        "bibliography",
        "tables",
        "data",
        "figures",
        "abstract",
        "text",
        "manuscript",
        "source_text",
        "experiments",
        "results",
        "paper",
        "sections",
    }
)

# Strictly legal ASCII DOI characters only — stops immediately before CJK/Unicode punctuation or quotes/braces
DOI_PATTERN = re.compile(r"10\.\d{4,9}/[A-Za-z0-9._;()/:\-]+")
URL_PATTERN = re.compile(r"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%\-]+")

STATUS_PIPE_PATTERN = re.compile(
    r"\b((?:answered|complete|completed|success|ok|partial|insufficient_evidence|"
    r"insufficient_input|unsupported|blocked|failed)(?:\s*[|/]\s*"
    r"(?:answered|complete|completed|success|ok|partial|insufficient_evidence|"
    r"insufficient_input|unsupported|blocked|failed))+)\b",
    re.IGNORECASE,
)
FIG_TABLE_PATTERN = re.compile(
    r"\b((?:Supplementary\s+Table|Supplementary\s+Figure|Figure|Fig\.?|Table)\s*S?\d+[A-Za-z]?)\b"
    r"|((?:附图|附表|图|表)\s*S?\d+[A-Za-z]?)",
    re.IGNORECASE,
)
STAT_ANCHOR_PATTERN = re.compile(
    r"(?:p\s*[=<>≤≥]\s*0?\.\d+|n\s*=\s*\d+|R\^?2\s*=\s*0?\.\d+|R²\s*=\s*0?\.\d+|95%\s*CI|"
    r"±\s*\d+(?:\.\d+)?|LOD\s*=\s*\d+(?:\.\d+)?|IQR|ANOVA|Welch|t\s*=\s*[-+]?\d|F\s*\(|χ2)",
    re.IGNORECASE,
)
UNIT_MEAS_PATTERN = re.compile(
    r"[-+]?\d+(?:\.\d+)?\s*(?:±\s*\d+(?:\.\d+)?\s*)?(?:%|mg\s*P/g|mg/[A-Za-z0-9²2]+|m[²2]/g|"
    r"g/L|mol/L|mmol/L|mM\b|µM|μM|uM\b|nM\b|µM/s|μM/s|uM/s|U/mg|°C|K\b|A/g|mAh/g|"
    r"cycles|h\b|min\b|ms\b|d\b|nm\b|µm\b|mm\b|cm\b|kPa|MPa|eV|W/m|wt%)",
    re.IGNORECASE,
)
BIB_ENTRY_PATTERN = re.compile(r"@(\w+)\s*\{\s*([^,\s]+)\s*,(.+?)(?=\n\s*@|\Z)", re.DOTALL)
BIB_FIELD_PATTERN = re.compile(r"(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\"|(\d+))")

DECLARATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ethics_approval", re.compile(r"(?:伦理审批|伦理批号|伦理批准|伦理审查|IRB|IACUC|ethics\s+approv|institutional\s+review)", re.IGNORECASE)),
    ("funding", re.compile(r"(?:基金资助|基金编号|资助编号|资助项目|grant\s+no|funding|NSFC|National\s+Natural\s+Science)", re.IGNORECASE)),
    ("data_availability", re.compile(r"(?:公开原始数据|数据仓库链接|数据可得|数据共享|data\s+availab|zenodo|figshare|github\.com/|repository)", re.IGNORECASE)),
    ("conflict_of_interest", re.compile(r"(?:利益冲突|competing\s+interest|conflict\s+of\s+interest|declare\s+no\s+competing)", re.IGNORECASE)),
    ("author_contributions", re.compile(r"(?:作者贡献|author\s+contribution|CRediT|conceptualization|writing\s*[-–]\s*original)", re.IGNORECASE)),
)

NEGATION_CLAUSE_PATTERN = re.compile(
    r"(?:未包含|未提供|未报告|未提及|未给出|未记录|未附|未披露|缺乏|缺少|缺失|尚无|暂无|"
    r"无(?:相关)?(?:伦理|基金|资助|编号|批号|链接|声明|公开)|"
    r"\bnot\s+(?:reported|provided|stated|included|supplied|recorded|available|disclosed)\b|"
    r"\b(?:absent|missing|unavailable|omitted)\b|"
    r"\bno\s+(?:ethics|funding|grant|repository|data\s+availability|author\s+contribution))",
    re.IGNORECASE,
)
NA_CLAUSE_PATTERN = re.compile(
    r"(?:不适用|无需伦理|免于伦理|\bnot\s+applicable\b|\bn/a\b|\bexempt\s+from\s+ethics\b)",
    re.IGNORECASE,
)
QUALITATIVE_FIG_PATTERN = re.compile(
    r"(?:仅提供定性|定性形貌|未附.*(?:原始表|数据表|统计)|qualitative\s+only|no\s+quantitative\s+table)",
    re.IGNORECASE,
)
CJK_CHAR_PATTERN = re.compile(r"[\u4e00-\u9fff]")

UNIT_FAMILY_TABLE: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("um_per_s", re.compile(r"(?:[µμu]M\s*[/_\-]\s*s|uM_s|umol\s*[/_\-]\s*L\s*[/_\-]\s*s)", re.IGNORECASE)),
    ("u_per_mg", re.compile(r"(?:U\s*[/_\-]\s*mg)", re.IGNORECASE)),
    ("mg_per_g", re.compile(r"(?:mg\s*P\s*[/_\-]\s*g|mg\s*[/_\-]\s*g)", re.IGNORECASE)),
    ("mg_per_cm2", re.compile(r"(?:mg\s*[/_\-]\s*cm[²2])", re.IGNORECASE)),
    ("m2_per_g", re.compile(r"(?:m[²2]\s*[/_\-]\s*g)", re.IGNORECASE)),
    ("mm", re.compile(r"(?:\bmM\b|_mM\b|mmol\s*[/_\-]\s*L)")),
    ("um", re.compile(r"(?:[µμu]M(?!\s*[/_\-]\s*s)|_uM\b)")),
    ("a_per_g", re.compile(r"(?:A\s*[/_\-]\s*g)", re.IGNORECASE)),
    ("mah_per_g", re.compile(r"(?:mAh\s*[/_\-]\s*g)", re.IGNORECASE)),
    ("mol_per_l", re.compile(r"(?:mol\s*[/_\-]\s*L)", re.IGNORECASE)),
    ("percent", re.compile(r"(?:%|_pct\b|percent)", re.IGNORECASE)),
    ("celsius", re.compile(r"(?:°C|_degC\b)")),
)


def normalize_doi(raw: str) -> str:
    """Clean trailing ASCII punctuation and unbalanced closing parens from an extracted DOI."""
    cleaned = raw.strip().rstrip(".,;:]}'\">")
    while cleaned.endswith(")") and cleaned.count("(") < cleaned.count(")"):
        cleaned = cleaned[:-1].rstrip(".,;:]}'\">")
    return cleaned.lower()


def extract_clean_dois(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in DOI_PATTERN.finditer(text or ""):
        doi = normalize_doi(match.group(0))
        if "/" in doi and len(doi.split("/", 1)[1]) >= 2 and doi not in seen:
            seen.add(doi)
            found.append(doi)
    return found


def normalize_url(raw: str) -> str:
    cleaned = raw.strip().rstrip(".,;:]}'\">")
    while cleaned.endswith(")") and cleaned.count("(") < cleaned.count(")"):
        cleaned = cleaned[:-1].rstrip(".,;:]}'\">")
    return cleaned


def extract_clean_urls(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in URL_PATTERN.finditer(text or ""):
        url = normalize_url(match.group(0))
        if url.lower() not in seen:
            seen.add(url.lower())
            found.append(url)
    return found


def normalize_unit_family(text: str) -> str:
    for fam, pat in UNIT_FAMILY_TABLE:
        if pat.search(text or ""):
            return fam
    return ""


def _should_exclude_template_file(path: Path) -> bool:
    name = path.name
    for pat in EXCLUDED_TEMPLATE_PATTERNS:
        if pat.search(name):
            return True
    return False


class ManuscriptIntakeEngine:
    """Reads runtime contract + heterogeneous research corpus and builds a concise writing brief."""

    def discover_case_file(self, input_target: Path) -> tuple[Path | None, Path]:
        if input_target.is_file():
            return input_target, input_target.parent
        if input_target.is_dir():
            for candidate in ("case.json", "input.json", "example-input.json"):
                probe = input_target / candidate
                if probe.is_file():
                    return probe, input_target
            return None, input_target
        return None, input_target.parent if input_target.suffix else input_target

    def _infer_field_kind(self, name: str, raw_spec: Any) -> tuple[str, str, str | None]:
        desc = ""
        explicit_path: str | None = None
        expected_kind = "list" if any(tok in name.lower() for tok in LIST_FIELD_KEYWORDS) else "string"

        if isinstance(raw_spec, str):
            desc = raw_spec.strip()
            low = desc.lower()
            if "list" in low or "array" in low or "列表" in desc or "映射" in desc:
                expected_kind = "list"
            elif "object" in low or "dict" in low:
                expected_kind = "dict"
        elif isinstance(raw_spec, dict):
            desc = str(raw_spec.get("description") or raw_spec.get("desc") or "").strip()
            raw_type = str(raw_spec.get("type") or "").strip().lower()
            if raw_type in ("array", "list"):
                expected_kind = "list"
            elif raw_type in ("object", "dict"):
                expected_kind = "dict"
            elif raw_type == "path":
                expected_kind = "path"
                val = raw_spec.get("value") or raw_spec.get("path")
                if isinstance(val, str) and val.strip():
                    explicit_path = val.strip()
        return desc, expected_kind, explicit_path

    def _detect_target_language(self, case_obj: dict[str, Any], task_text: str) -> str:
        signal = "\n".join(
            [
                str(case_obj.get("task_instruction") or ""),
                str(case_obj.get("topic_title") or ""),
                json.dumps(case_obj.get("output_contract") or {}, ensure_ascii=False),
                task_text,
            ]
        )
        if re.search(r"(?:write\s+in\s+english|english\s+manuscript|用英文撰写|英文论文)", signal, re.IGNORECASE):
            return "en"
        cjk_hits = len(CJK_CHAR_PATTERN.findall(signal))
        return "zh" if cjk_hits >= 10 else "en"

    def parse_contract(self, input_target: Path) -> RuntimeContract:
        case_file, root_dir = self.discover_case_file(input_target)
        case_obj: dict[str, Any] = {}
        case_present = bool(case_file and case_file.is_file())
        case_empty = True

        if case_present and case_file is not None:
            try:
                loaded = json.loads(case_file.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    case_obj = loaded
                    case_empty = len(loaded) == 0
            except Exception:
                case_obj = {}
                case_empty = True

        task_parts: list[str] = []
        if case_obj.get("task_instruction"):
            task_parts.append(str(case_obj["task_instruction"]))
        if root_dir.is_dir():
            task_md_path = root_dir / "task.md"
            if task_md_path.is_file():
                task_parts.append(task_md_path.read_text(encoding="utf-8-sig", errors="replace"))
        task_text = "\n\n".join(p.strip() for p in task_parts if p and p.strip())

        ordered_specs: dict[str, ContractFieldSpec] = {}
        status_choices: list[str] = []

        def register(key_raw: str, raw_spec: Any = None, required: bool = True) -> None:
            key = str(key_raw).strip()
            if not key:
                return
            desc, kind, exp_path = self._infer_field_kind(key, raw_spec)
            if key not in ordered_specs:
                ordered_specs[key] = ContractFieldSpec(
                    name=key,
                    description=desc,
                    expected_kind=kind,
                    explicit_path=exp_path,
                    required=required,
                )

        oc = case_obj.get("output_contract")
        if isinstance(oc, dict):
            props = oc.get("properties")
            fields_node = oc.get("fields")
            if isinstance(props, dict):
                req_set = {str(x) for x in (oc.get("required") or [])}
                for fname, fspec in props.items():
                    register(fname, fspec, required=(not req_set or fname in req_set))
                st_spec = props.get("status")
                if isinstance(st_spec, dict) and isinstance(st_spec.get("enum"), list):
                    status_choices.extend(str(v).strip().lower() for v in st_spec["enum"] if str(v).strip())
            elif isinstance(fields_node, dict):
                for fname, fspec in fields_node.items():
                    register(fname, fspec)
            elif isinstance(fields_node, list):
                for entry in fields_node:
                    if isinstance(entry, str):
                        register(entry)
                    elif isinstance(entry, dict):
                        register(entry.get("name") or entry.get("key") or entry.get("field") or "", entry)
            else:
                meta_keys = {"required", "required_keys", "fields", "type", "description"}
                if not (isinstance(oc.get("required_keys"), list) and set(oc.keys()) <= meta_keys):
                    for fname, fspec in oc.items():
                        if fname in ("required", "required_keys"):
                            continue
                        register(fname, fspec)
                st_spec = oc.get("status")
                if isinstance(st_spec, dict) and isinstance(st_spec.get("enum"), list):
                    status_choices.extend(str(v).strip().lower() for v in st_spec["enum"] if str(v).strip())

            for rk in list(oc.get("required") or []) + list(oc.get("required_keys") or []):
                register(str(rk))
        elif isinstance(oc, list):
            for entry in oc:
                if isinstance(entry, str):
                    register(entry)
                elif isinstance(entry, dict):
                    register(entry.get("name") or entry.get("key") or entry.get("field") or "", entry)

        tf_path = root_dir / "target-fields.json"
        if root_dir.is_dir() and tf_path.is_file():
            try:
                tf_obj = json.loads(tf_path.read_text(encoding="utf-8-sig"))
                if isinstance(tf_obj, list):
                    for item in tf_obj:
                        register(item if isinstance(item, str) else str(item.get("name") or item.get("field") or ""), item)
                elif isinstance(tf_obj, dict):
                    for k, v in tf_obj.items():
                        register(k, v)
            except Exception:
                pass

        if not status_choices:
            probe_blob = json.dumps(oc, ensure_ascii=False) + "\n" + task_text
            match = STATUS_PIPE_PATTERN.search(probe_blob)
            if match:
                for token in re.split(r"[|/]", match.group(1)):
                    clean = token.strip().lower()
                    if clean and clean not in status_choices:
                        status_choices.append(clean)

        raw_cid = case_obj.get("case_id") if case_obj.get("case_id") is not None else case_obj.get("id")
        cid_explicit = raw_cid is not None and str(raw_cid).strip() != ""
        case_id = str(raw_cid).strip() if cid_explicit else "unspecified_case"
        src_meta = case_obj.get("source") if isinstance(case_obj.get("source"), dict) else {}
        target_lang = self._detect_target_language(case_obj, task_text)

        return RuntimeContract(
            case_id=case_id,
            case_id_explicit=cid_explicit,
            fields=tuple(ordered_specs.values()),
            status_choices=tuple(status_choices),
            task_text=task_text,
            target_language=target_lang,
            source_meta=src_meta,
            input_root=root_dir,
            case_file_present=case_present,
            case_empty=case_empty,
        )

    def _extract_docx_text(self, path: Path) -> str:
        if _python_docx is not None:
            try:
                doc = _python_docx.Document(str(path))
                chunks = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
                for tbl in doc.tables:
                    for row in tbl.rows:
                        vals = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                        if any(vals):
                            chunks.append(" | ".join(vals))
                return "\n\n".join(chunks)
            except Exception:
                pass
        try:
            with zipfile.ZipFile(path) as archive:
                root = ET.fromstring(archive.read("word/document.xml"))
            paras: list[str] = []
            for p_node in root.iter():
                if p_node.tag.endswith("}p"):
                    text_val = "".join(t.text or "" for t in p_node.iter() if t.tag.endswith("}t")).strip()
                    if text_val:
                        paras.append(text_val)
            return "\n\n".join(paras)
        except Exception:
            return ""

    def _extract_xlsx_text(self, path: Path) -> str:
        if _openpyxl is not None:
            try:
                wb = _openpyxl.load_workbook(str(path), data_only=True, read_only=True)
                lines: list[str] = []
                for name in wb.sheetnames:
                    lines.append(f"## Sheet: {name}")
                    ws = wb[name]
                    for row in ws.iter_rows(values_only=True):
                        if any(cell is not None for cell in row):
                            lines.append(", ".join("" if cell is None else str(cell) for cell in row))
                wb.close()
                return "\n".join(lines)
            except Exception:
                pass
        try:
            with zipfile.ZipFile(path) as archive:
                shared: list[str] = []
                if "xl/sharedStrings.xml" in archive.namelist():
                    sroot = ET.fromstring(archive.read("xl/sharedStrings.xml"))
                    for si in sroot.iter():
                        if si.tag.endswith("}si"):
                            shared.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t")))
                lines = []
                for member in sorted(archive.namelist()):
                    if member.startswith("xl/worksheets/sheet") and member.endswith(".xml"):
                        wroot = ET.fromstring(archive.read(member))
                        for r_node in wroot.iter():
                            if not r_node.tag.endswith("}row"):
                                continue
                            cells: list[str] = []
                            for c_node in r_node:
                                if not c_node.tag.endswith("}c"):
                                    continue
                                c_type = c_node.attrib.get("t", "")
                                v_node = next((ch for ch in c_node if ch.tag.endswith("}v")), None)
                                raw_v = (v_node.text or "") if v_node is not None else ""
                                if c_type == "s" and raw_v.isdigit() and int(raw_v) < len(shared):
                                    cells.append(shared[int(raw_v)])
                                else:
                                    cells.append(raw_v)
                            if any(c.strip() for c in cells):
                                lines.append(", ".join(cells))
                return "\n".join(lines)
        except Exception:
            return ""

    def _extract_pdf_text(self, path: Path) -> str:
        if _pymupdf is not None:
            try:
                doc = _pymupdf.open(str(path))
                pages = [(page.get_text("text") or "").strip() for page in doc]
                doc.close()
                joined = "\n\n".join(p for p in pages if p)
                if joined:
                    return joined
            except Exception:
                pass
        if _pypdf is not None:
            try:
                reader = _pypdf.PdfReader(str(path))
                pages = [(page.extract_text() or "").strip() for page in reader.pages]
                joined = "\n\n".join(p for p in pages if p)
                if joined:
                    return joined
            except Exception:
                pass
        try:
            proc = subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True, timeout=15)
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except Exception:
            pass
        return ""

    def ingest_corpus(self, root_dir: Path) -> list[SourceDocument]:
        docs: list[SourceDocument] = []
        if not root_dir.is_dir():
            return docs
        for path in sorted(root_dir.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            if path.name.lower() in CONTROL_FILENAMES:
                continue
            if _should_exclude_template_file(path):
                continue
            rel = path.relative_to(root_dir).as_posix()
            suffix = path.suffix.lower()
            raw_bytes = path.read_bytes()
            sha12 = hashlib.sha256(raw_bytes).hexdigest()[:12]
            size_b = len(raw_bytes)

            if suffix in IMAGE_SUFFIXES:
                docs.append(
                    SourceDocument(
                        rel_path=rel,
                        format_tag=suffix.lstrip("."),
                        size_bytes=size_b,
                        sha256_prefix=sha12,
                        readable=False,
                        qualitative_image=True,
                        line_count=0,
                        text="",
                        note="Qualitative image asset only; do not infer quantitative measurements from pixels.",
                    )
                )
                continue

            extracted = ""
            note = ""
            if suffix in TEXT_SUFFIXES:
                extracted = raw_bytes.decode("utf-8-sig", errors="replace")
            elif suffix == ".docx":
                extracted = self._extract_docx_text(path)
                if not extracted.strip():
                    note = "DOCX text extraction yielded empty text."
            elif suffix == ".xlsx":
                extracted = self._extract_xlsx_text(path)
                if not extracted.strip():
                    note = "XLSX text extraction yielded empty text."
            elif suffix == ".pdf":
                extracted = self._extract_pdf_text(path)
                if not extracted.strip():
                    note = "PDF appears scanned or lacks an extractable text layer."
            else:
                continue

            is_readable = bool(extracted.strip())
            docs.append(
                SourceDocument(
                    rel_path=rel,
                    format_tag=suffix.lstrip("."),
                    size_bytes=size_b,
                    sha256_prefix=sha12,
                    readable=is_readable,
                    qualitative_image=False,
                    line_count=len(extracted.splitlines()) if is_readable else 0,
                    text=extracted,
                    note=note,
                )
            )
        return docs

    def extract_tables(self, docs: list[SourceDocument]) -> list[ParsedTable]:
        tables: list[ParsedTable] = []
        for doc in docs:
            if not doc.readable:
                continue
            if doc.format_tag in ("csv", "tsv"):
                delim = "\t" if doc.format_tag == "tsv" else ","
                rows = [
                    tuple(cell.strip() for cell in row)
                    for row in csv.reader(io.StringIO(doc.text), delimiter=delim)
                    if any(cell.strip() for cell in row)
                ]
                if len(rows) >= 2:
                    tables.append(
                        ParsedTable(
                            source_path=doc.rel_path,
                            table_label=Path(doc.rel_path).stem,
                            headers=rows[0],
                            rows=tuple(rows[1:]),
                        )
                    )
            elif doc.format_tag in ("md", "txt"):
                lines = doc.text.splitlines()
                idx = 0
                tbl_seq = 0
                while idx + 2 <= len(lines):
                    cur = lines[idx].strip()
                    nxt = lines[idx + 1].strip() if idx + 1 < len(lines) else ""
                    if "|" in cur and re.match(r"^\|?[\s:\-]+\|[\s:\-|]+$", nxt):
                        headers = tuple(c.strip() for c in cur.strip("|").split("|"))
                        body_rows: list[tuple[str, ...]] = []
                        j = idx + 2
                        while j < len(lines) and "|" in lines[j] and lines[j].strip():
                            body_rows.append(tuple(c.strip() for c in lines[j].strip().strip("|").split("|")))
                            j += 1
                        if body_rows:
                            tbl_seq += 1
                            tables.append(
                                ParsedTable(
                                    source_path=f"{doc.rel_path}:L{idx + 1}",
                                    table_label=f"{Path(doc.rel_path).stem}_table_{tbl_seq}",
                                    headers=headers,
                                    rows=tuple(body_rows),
                                )
                            )
                        idx = j
                        continue
                    idx += 1
        return tables

    def extract_citations(self, docs: list[SourceDocument]) -> list[CitationEntry]:
        entries: list[CitationEntry] = []
        seen_keys: set[str] = set()
        seen_dois: set[str] = set()
        for doc in docs:
            if not doc.readable:
                continue
            if doc.format_tag == "bib" or re.search(r"@(?:article|inproceedings|book|misc|incollection)\s*\{", doc.text, re.IGNORECASE):
                for match in BIB_ENTRY_PATTERN.finditer(doc.text):
                    ckey = match.group(2).strip()
                    body = match.group(3)
                    fmap: dict[str, str] = {}
                    for fm in BIB_FIELD_PATTERN.finditer(body):
                        val = fm.group(2) if fm.group(2) is not None else (fm.group(3) if fm.group(3) is not None else (fm.group(4) or ""))
                        fmap[fm.group(1).lower()] = re.sub(r"\s+", " ", val.replace("{", "").replace("}", "").strip())
                    raw_doi = fmap.get("doi", "")
                    clean_doi = normalize_doi(raw_doi) if raw_doi and DOI_PATTERN.search(raw_doi) else "not_reported"
                    if clean_doi != "not_reported":
                        seen_dois.add(clean_doi)
                    vol_pages = " ".join(p for p in [fmap.get("volume", ""), fmap.get("pages", "")] if p)
                    if ckey not in seen_keys:
                        seen_keys.add(ckey)
                        entries.append(
                            CitationEntry(
                                cite_key=ckey,
                                authors=fmap.get("author", "not_reported"),
                                year=fmap.get("year", "not_reported"),
                                title=fmap.get("title", "not_reported"),
                                venue=fmap.get("journal") or fmap.get("booktitle") or "not_reported",
                                volume_pages=vol_pages or "not_reported",
                                doi=clean_doi,
                                note=fmap.get("note", ""),
                                source_loc=doc.rel_path,
                            )
                        )
            for lno, line in enumerate(doc.text.splitlines(), start=1):
                clean = line.strip()
                if not clean:
                    continue
                for doi in extract_clean_dois(clean):
                    if doi in seen_dois:
                        continue
                    seen_dois.add(doi)
                    yr_m = re.search(r"\b((?:19|20)\d{2})\b", clean)
                    entries.append(
                        CitationEntry(
                            cite_key=f"ref_{len(entries) + 1}",
                            authors=clean[:60],
                            year=yr_m.group(1) if yr_m else "not_reported",
                            title=clean[:110],
                            venue="see_source",
                            volume_pages="not_reported",
                            doi=doi,
                            note="",
                            source_loc=f"{doc.rel_path}:L{lno}",
                        )
                    )
        return entries

    def _parse_mean_sd(self, cell: str) -> tuple[float | None, str]:
        m = re.search(r"([-+]?\d+(?:\.\d+)?)(?:\s*(?:±|\+/-)\s*(\d+(?:\.\d+)?))?", cell.replace(",", ""))
        if not m:
            return None, ""
        try:
            return float(m.group(1)), m.group(0).strip()
        except ValueError:
            return None, ""

    def _header_metric_stem(self, header: str) -> str:
        stem = re.split(r"[\s_\-(/]+", header.strip())[0]
        return stem if len(stem) >= 2 else ""

    def detect_cross_source_discrepancies(
        self, tables: list[ParsedTable], docs: list[SourceDocument]
    ) -> list[DiscrepancyAlert]:
        alerts: list[DiscrepancyAlert] = []
        seen: set[tuple[str, str, str]] = set()
        prose_docs = [d for d in docs if d.readable and d.format_tag in ("md", "txt", "tex")]
        if not tables or not prose_docs:
            return alerts

        for tbl in tables:
            if len(tbl.headers) < 2:
                continue
            tbl_file = tbl.source_path.split(":")[0]
            for r_idx, row in enumerate(tbl.rows, start=2):
                if len(row) < 2:
                    continue
                entity = row[0].strip()
                if not entity or len(entity) < 2 or len(entity) > 40:
                    continue
                ent_pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(entity) + r"(?![A-Za-z0-9])", re.IGNORECASE)
                for c_idx in range(1, min(len(row), len(tbl.headers))):
                    hdr = tbl.headers[c_idx].strip()
                    cell = row[c_idx].strip()
                    t_num, _ = self._parse_mean_sd(cell)
                    if t_num is None or abs(t_num) < 1e-6:
                        continue
                    unit_fam = normalize_unit_family(hdr + " " + cell)
                    metric_stem = self._header_metric_stem(hdr)
                    if not unit_fam and not metric_stem:
                        continue

                    for pdoc in prose_docs:
                        if pdoc.rel_path == tbl_file:
                            continue
                        for lno, line in enumerate(pdoc.text.splitlines(), start=1):
                            if not ent_pat.search(line):
                                continue
                            candidates: list[tuple[float, str]] = []
                            # Strategy A: explicit metric = value [± sd] [unit]
                            if metric_stem and metric_stem.lower() not in ("sample", "catalyst", "group", "replicates", "linear"):
                                m_pat = re.compile(
                                    r"\b" + re.escape(metric_stem) + r"\s*(?:=|≈|:|为|is)?\s*([-+]?\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*([A-Za-z%µμ°²2/_.\-]{0,12})",
                                    re.IGNORECASE,
                                )
                                for mm in m_pat.finditer(line):
                                    p_val, _ = self._parse_mean_sd(mm.group(1))
                                    if p_val is not None:
                                        span_txt = (mm.group(1) + " " + mm.group(2)).strip()
                                        if not unit_fam or not mm.group(2) or normalize_unit_family(mm.group(2)) in ("", unit_fam):
                                            candidates.append((p_val, span_txt))

                            # Strategy B: value [± sd] followed by matching normalized unit family
                            if unit_fam:
                                for fam_name, upat in UNIT_FAMILY_TABLE:
                                    if fam_name != unit_fam:
                                        continue
                                    for um in upat.finditer(line):
                                        prefix = line[max(0, um.start() - 24) : um.start()]
                                        vm = re.search(r"([-+]?\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*$", prefix)
                                        if vm:
                                            p_val, _ = self._parse_mean_sd(vm.group(1))
                                            if p_val is not None:
                                                candidates.append((p_val, (vm.group(1) + " " + um.group(0)).strip()))

                            for p_num, raw_span in candidates:
                                rel_diff = abs(p_num - t_num) / max(abs(t_num), 1e-9)
                                if 0.005 < rel_diff < 0.65:
                                    sig = (entity.lower(), (metric_stem or unit_fam).lower(), f"{t_num:g}:{p_num:g}")
                                    if sig not in seen:
                                        seen.add(sig)
                                        alerts.append(
                                            DiscrepancyAlert(
                                                entity_key=entity,
                                                metric_label=hdr,
                                                unit_hint=unit_fam or hdr,
                                                table_value=cell,
                                                table_loc=f"{tbl.source_path}:row{r_idx} ({hdr})",
                                                prose_value=raw_span,
                                                prose_loc=f"{pdoc.rel_path}:L{lno}",
                                            )
                                        )
        return alerts[:12]

    def extract_quantitative_anchors(self, docs: list[SourceDocument]) -> list[QuantitativeAnchor]:
        anchors: list[QuantitativeAnchor] = []
        seen: set[str] = set()
        for doc in docs:
            if not doc.readable or doc.format_tag == "bib":
                continue
            for lno, raw_line in enumerate(doc.text.splitlines(), start=1):
                line = re.sub(r"\s+", " ", raw_line.strip())
                if not line or line.startswith("#"):
                    continue
                stat_hits = STAT_ANCHOR_PATTERN.findall(line)
                meas_hits = UNIT_MEAS_PATTERN.findall(line)
                if stat_hits:
                    key = f"{doc.rel_path}:{lno}:stat"
                    if key not in seen:
                        seen.add(key)
                        anchors.append(
                            QuantitativeAnchor(
                                value_token=", ".join(stat_hits[:3]),
                                context_line=line[:145],
                                locator=f"{doc.rel_path}:L{lno}",
                                category="sampl_stat",
                            )
                        )
                elif meas_hits:
                    key = f"{doc.rel_path}:{lno}:meas"
                    if key not in seen:
                        seen.add(key)
                        anchors.append(
                            QuantitativeAnchor(
                                value_token=", ".join(meas_hits[:3]),
                                context_line=line[:145],
                                locator=f"{doc.rel_path}:L{lno}",
                                category="measurement",
                            )
                        )
                if len(anchors) >= 28:
                    return anchors
        return anchors

    def scan_declarations_tristate(self, docs: list[SourceDocument]) -> dict[str, tuple[ReportingState, str]]:
        result: dict[str, tuple[ReportingState, str]] = {}
        for slot, pattern in DECLARATION_PATTERNS:
            found_state = ReportingState.NOT_REPORTED
            found_loc = "absent_from_materials"
            for doc in docs:
                if not doc.readable or doc.format_tag in ("bib", "csv", "tsv"):
                    continue
                for lno, line in enumerate(doc.text.splitlines(), start=1):
                    if not pattern.search(line):
                        continue
                    for clause in re.split(r"[。！？.!?;；]+", line):
                        if not pattern.search(clause):
                            continue
                        if NA_CLAUSE_PATTERN.search(clause):
                            found_state = ReportingState.NOT_APPLICABLE
                            found_loc = f"not_applicable@{doc.rel_path}:L{lno}"
                            break
                        if NEGATION_CLAUSE_PATTERN.search(clause):
                            found_state = ReportingState.NOT_REPORTED
                            found_loc = f"explicitly_absent@{doc.rel_path}:L{lno}"
                            break
                        found_state = ReportingState.REPORTED
                        found_loc = f"{doc.rel_path}:L{lno}"
                        break
                    if found_state != ReportingState.NOT_REPORTED or found_loc.startswith("explicitly_absent@"):
                        break
                if found_state == ReportingState.REPORTED:
                    break
            result[slot] = (found_state, found_loc)
        return result

    def build_figure_table_assets(
        self, docs: list[SourceDocument], tables: list[ParsedTable]
    ) -> list[FigureTableAsset]:
        assets: list[FigureTableAsset] = []
        seen: set[tuple[str, str]] = set()
        image_docs = [d for d in docs if d.qualitative_image]
        table_files = {t.source_path.split(":")[0] for t in tables}

        for doc in docs:
            if not doc.readable or doc.format_tag == "bib":
                continue
            for lno, line in enumerate(doc.text.splitlines(), start=1):
                for m in FIG_TABLE_PATTERN.finditer(line):
                    raw_label = re.sub(r"\s+", " ", (m.group(1) or m.group(2) or "").strip())
                    if not raw_label:
                        continue
                    is_table = bool(re.match(r"^(?:supplementary\s+)?(?:table|附表|表)", raw_label, re.IGNORECASE))
                    kind = "table" if is_table else "figure"
                    num_m = re.search(r"S?\d+[A-Za-z]?", raw_label)
                    norm_id = f"{'Table' if is_table else 'Figure'} {num_m.group(0)}" if num_m else raw_label
                    sig = (kind, norm_id.lower())
                    if sig in seen:
                        continue
                    seen.add(sig)

                    if is_table:
                        matched_tbl = next(
                            (t for t in tables if t.source_path in line or Path(t.source_path).name in line),
                            None,
                        )
                        if matched_tbl is None and tables and (len(tables) == 1 or "summary" in " ".join(table_files).lower() or "csv" in line.lower()):
                            matched_tbl = tables[0]
                        if matched_tbl is not None:
                            assets.append(
                                FigureTableAsset(
                                    kind="table",
                                    label=norm_id,
                                    content_available=True,
                                    source=matched_tbl.source_path,
                                    caption_source=f"{doc.rel_path}:L{lno}",
                                    status="verified_from_table",
                                    note=f"Backed by structured table ({len(matched_tbl.rows)} rows).",
                                    graphic_file_available=False,
                                    backing_data_available=True,
                                )
                            )
                        else:
                            assets.append(
                                FigureTableAsset(
                                    kind="table",
                                    label=norm_id,
                                    content_available=False,
                                    source=f"{doc.rel_path}:L{lno}",
                                    status="referenced_but_content_unavailable",
                                    note="Referenced in text without raw tabular data rows in input corpus.",
                                    graphic_file_available=False,
                                    backing_data_available=False,
                                )
                            )
                    else:
                        has_backing = bool(
                            any(tf in line or Path(tf).name in line for tf in table_files)
                            or STAT_ANCHOR_PATTERN.search(line)
                            or UNIT_MEAS_PATTERN.search(line)
                        )
                        if image_docs:
                            assets.append(
                                FigureTableAsset(
                                    kind="figure",
                                    label=norm_id,
                                    content_available=True,
                                    source=f"{doc.rel_path}:L{lno}",
                                    status="qualitative_image_present",
                                    note="Image asset present; quantitative readout still requires data table.",
                                    graphic_file_available=True,
                                    backing_data_available=has_backing,
                                )
                            )
                        elif QUALITATIVE_FIG_PATTERN.search(line):
                            assets.append(
                                FigureTableAsset(
                                    kind="figure",
                                    label=norm_id,
                                    content_available=False,
                                    source=f"{doc.rel_path}:L{lno}",
                                    status="qualitative_caption_only",
                                    note="Qualitative caption only; no quantitative table or bitmap data supplied.",
                                    graphic_file_available=False,
                                    backing_data_available=False,
                                )
                            )
                        elif has_backing:
                            assets.append(
                                FigureTableAsset(
                                    kind="figure",
                                    label=norm_id,
                                    content_available=False,
                                    source=f"{doc.rel_path}:L{lno}",
                                    status="caption_and_backing_data_available_no_graphic",
                                    note="Caption and backing quantitative data/CSV supplied, but no rendered graphic image file is included.",
                                    graphic_file_available=False,
                                    backing_data_available=True,
                                )
                            )
                        else:
                            assets.append(
                                FigureTableAsset(
                                    kind="figure",
                                    label=norm_id,
                                    content_available=False,
                                    source=f"{doc.rel_path}:L{lno}",
                                    status="referenced_but_content_unavailable",
                                    note="Figure referenced in text without rendered graphic file or backing quantitative data.",
                                    graphic_file_available=False,
                                    backing_data_available=False,
                                )
                            )
        return assets

    def collect_verbatim_anchors(self, docs: list[SourceDocument]) -> list[QuoteAnchor]:
        quotes: list[QuoteAnchor] = []
        seen_norm: set[str] = set()
        for doc in docs:
            if not doc.readable or doc.format_tag in ("bib",):
                continue
            for lno, raw_line in enumerate(doc.text.splitlines(), start=1):
                line = raw_line.strip()
                if not line or line.startswith(("#", "---", "```")):
                    continue
                if re.match(r"^\|?[\s:\-]+\|[\s:\-|]+$", line):
                    continue
                segments = re.split(r"(?<=[。！？.!?])\s*", line) if len(line) > 135 else [line]
                for seg in segments:
                    seg_clean = seg.strip()
                    if len(seg_clean) < 16:
                        continue
                    if len(seg_clean) > 135:
                        seg_clean = seg_clean[:135].rstrip()
                    norm_key = re.sub(r"\s+", " ", seg_clean.lower())
                    if norm_key in seen_norm:
                        continue
                    has_signal = bool(
                        STAT_ANCHOR_PATTERN.search(seg_clean)
                        or UNIT_MEAS_PATTERN.search(seg_clean)
                        or FIG_TABLE_PATTERN.search(seg_clean)
                        or DOI_PATTERN.search(seg_clean)
                        or re.search(r"\d", seg_clean)
                    )
                    if has_signal or len(quotes) < 4:
                        seen_norm.add(norm_key)
                        quotes.append(
                            QuoteAnchor(
                                qid=f"Q{len(quotes) + 1:02d}",
                                source_loc=f"{doc.rel_path}:L{lno}",
                                verbatim_text=seg_clean,
                            )
                        )
                    if len(quotes) >= 20:
                        return quotes
        return quotes

    def _extract_inline_case_document(self, input_target: Path) -> SourceDocument | None:
        case_file, _ = self.discover_case_file(input_target)
        if case_file is None or not case_file.is_file():
            return None
        try:
            loaded = json.loads(case_file.read_text(encoding="utf-8-sig"))
        except Exception:
            return None
        if not isinstance(loaded, dict):
            return None
        payload_slice: dict[str, Any] = {}
        for k, v in loaded.items():
            if k.lower() in INLINE_CONTENT_KEYS and v not in (None, "", [], {}):
                payload_slice[k] = v
        src_val = loaded.get("source")
        if isinstance(src_val, dict) and len(json.dumps(src_val, ensure_ascii=False)) > 140:
            payload_slice["source"] = src_val
        if not payload_slice:
            return None
        rendered = json.dumps(payload_slice, ensure_ascii=False, indent=2)
        raw_bytes = rendered.encode("utf-8")
        return SourceDocument(
            rel_path=case_file.name,
            format_tag="json",
            size_bytes=len(raw_bytes),
            sha256_prefix=hashlib.sha256(raw_bytes).hexdigest()[:12],
            readable=True,
            qualitative_image=False,
            line_count=len(rendered.splitlines()),
            text=rendered,
            note="Embedded research material extracted from case specification.",
        )

    def build_bundle(self, input_target: Path) -> IntakeBundle:
        contract = self.parse_contract(input_target)
        docs = self.ingest_corpus(contract.input_root)
        inline_doc = self._extract_inline_case_document(input_target)
        if inline_doc is not None:
            docs.append(inline_doc)
        tables = self.extract_tables(docs)
        citations = self.extract_citations(docs)
        discrepancies = self.detect_cross_source_discrepancies(tables, docs)
        quant_anchors = self.extract_quantitative_anchors(docs)
        declarations = self.scan_declarations_tristate(docs)
        ft_assets = self.build_figure_table_assets(docs, tables)
        quotes = self.collect_verbatim_anchors(docs)

        all_text = "\n".join(d.text for d in docs if d.readable) + "\n" + contract.task_text
        allowed_dois = tuple(sorted(set(extract_clean_dois(all_text)) | {c.doi for c in citations if c.doi != "not_reported"}))
        allowed_urls = tuple(sorted(set(extract_clean_urls(all_text))))
        fig_refs = tuple(sorted({asset.label for asset in ft_assets}))

        # Include ALL readable small/medium text files (<= 25 KB corpus) so the agent can parallel-read_file directly with zero hidden nuance
        readable_text_docs = [
            d for d in docs if d.readable and d.format_tag in ("md", "txt", "csv", "tsv", "bib", "tex", "json")
        ]
        total_text_bytes = sum(d.size_bytes for d in readable_text_docs)
        if total_text_bytes <= 30000:
            full_read = tuple(d.rel_path for d in readable_text_docs[:10])
        else:
            full_read = tuple(d.rel_path for d in readable_text_docs if d.size_bytes <= 15000)[:8]

        return IntakeBundle(
            contract=contract,
            documents=docs,
            tables=tables,
            citations=citations,
            quant_anchors=quant_anchors,
            discrepancies=discrepancies,
            quotes=quotes,
            declarations=declarations,
            figure_table_assets=ft_assets,
            figure_table_refs=fig_refs,
            allowed_dois=allowed_dois,
            allowed_urls=allowed_urls,
            full_read_files=full_read,
        )

    def render_brief_markdown(self, bundle: IntakeBundle, max_bytes: int = 11500) -> str:
        c = bundle.contract
        lang_directive = (
            "Chinese (中文 IMRaD 正文；英文原句在 quote 字段严格保留原语种逐字原文)"
            if c.target_language == "zh"
            else "English (IMRaD prose; preserve source language verbatim inside quote fields)"
        )

        # Priority sections (NEVER mid-truncated): 1 Contract/Task, 2 Inventory, 3 Conflicts, 4 Tables, 5 Citations/DOIs, 6 Figures/Declarations
        core_sections: list[str] = []

        sec1 = [
            "# Writing Brief (Deterministic Intake Summary)",
            "",
            "## 1. Runtime Contract, Language & Full Task Instructions",
            f"- `case_id`: `{c.case_id}` (explicit={c.case_id_explicit})",
            f"- Target manuscript language: **{lang_directive}**",
            f"- `output_contract` root keys ({len(c.fields)}): "
            + (", ".join(f"`{f.name}` ({f.expected_kind})" for f in c.fields) if c.fields else "(none declared)"),
            f"- `status` choices: `{list(c.status_choices) if c.status_choices else ['answered', 'partial', 'insufficient_input']}`",
            "- Solvable case status rule: use positive status (`answered` or top positive enum) when materials are readable and all contract keys are filled; never downgrade to `partial` due to absent declarations or disclosed conflicts.",
        ]
        if c.task_text:
            sec1.append("")
            sec1.append("### Task Specification")
            sec1.append(c.task_text.strip()[:2400])
        core_sections.append("\n".join(sec1))

        sec2 = ["## 2. Material Inventory & Direct Read Paths"]
        if not bundle.documents:
            sec2.append("- WARNING: No readable material files found under input directory.")
        else:
            for doc in bundle.documents:
                st = "READABLE" if doc.readable else ("QUALITATIVE_IMAGE" if doc.qualitative_image else "UNREADABLE")
                extra = f" | {doc.note}" if doc.note else ""
                sec2.append(
                    f"- `/input/{doc.rel_path}` ({doc.format_tag}, {doc.line_count} lines, {doc.size_bytes} B, {st}, sha={doc.sha256_prefix}){extra}"
                )
        if bundle.full_read_files:
            sec2.append(
                "- **Parallel `read_file` list** (read all directly in Step 2 so 0 details are missed): "
                + ", ".join(f"`/input/{p}`" for p in bundle.full_read_files)
            )
        core_sections.append("\n".join(sec2))

        if bundle.discrepancies:
            sec3 = ["## 3. Cross-File Numeric Conflicts (Disclose Both Sides!)"]
            for item in bundle.discrepancies:
                sec3.append(
                    f"- **{item.entity_key} / {item.metric_label}**: Table `{item.table_value}` @ `{item.table_loc}` "
                    f"vs Prose `{item.prose_value}` @ `{item.prose_loc}` -> report table primary, parenthesize prose value, log both in `change_log` (with actionable `human_confirmation`) & `uncertainties`."
                )
            core_sections.append("\n".join(sec3))

        if bundle.tables:
            sec4 = ["## 4. Structured Data Tables"]
            for tbl in bundle.tables[:6]:
                sec4.append(f"### {tbl.table_label} (`{tbl.source_path}`)")
                sec4.append("| " + " | ".join(tbl.headers) + " |")
                sec4.append("| " + " | ".join("---" for _ in tbl.headers) + " |")
                for row in tbl.rows[:15]:
                    padded = list(row) + [""] * max(0, len(tbl.headers) - len(row))
                    sec4.append("| " + " | ".join(padded[: len(tbl.headers)]) + " |")
            core_sections.append("\n".join(sec4))

        if bundle.citations or bundle.allowed_dois:
            sec5 = [f"## 5. Allowed Citations & DOI Whitelist ({len(bundle.allowed_dois)} DOIs — Zero Fabrication)"]
            for ce in bundle.citations[:24]:
                note_part = f" | Note: {ce.note[:95]}" if ce.note else ""
                sec5.append(
                    f"- `{ce.cite_key}` ({ce.year}) | DOI: `{ce.doi}` | {ce.authors[:55]} — {ce.title[:85]} ({ce.venue}, {ce.volume_pages}) [{ce.source_loc}]{note_part}"
                )
            if bundle.allowed_dois:
                sec5.append("- Exact allowed DOIs: " + ", ".join(f"`{d}`" for d in bundle.allowed_dois))
            core_sections.append("\n".join(sec5))

        sec6 = ["## 6. Figures/Tables Availability & Declarations Tri-State"]
        if bundle.figure_table_assets:
            for asset in bundle.figure_table_assets:
                if asset.kind == "figure":
                    sec6.append(
                        f"- `{asset.label}` (figure): graphic_file_available={asset.graphic_file_available}, "
                        f"backing_data_available={asset.backing_data_available}, status=`{asset.status}` @ `{asset.source}` — {asset.note}"
                    )
                else:
                    sec6.append(
                        f"- `{asset.label}` (table): content_available={asset.content_available}, "
                        f"backing_data_available={asset.backing_data_available}, status=`{asset.status}` @ `{asset.source}` — {asset.note}"
                    )
        else:
            sec6.append("- Figures/Tables mentioned in corpus: none")
        decl_parts = [f"`{k}`={st.value} ({loc})" for k, (st, loc) in bundle.declarations.items()]
        sec6.append("- Declarations pre-scan: " + "; ".join(decl_parts))
        core_sections.append("\n".join(sec6))

        rendered_core = "\n\n".join(core_sections) + "\n"
        remaining = max_bytes - len(rendered_core.encode("utf-8"))

        # Optional high-value sections filled within remaining byte budget (never truncating core!)
        extras: list[str] = []
        if remaining > 500 and bundle.quant_anchors:
            q_lines = ["## 7. Quantitative & SAMPL Anchors (Conserve Exactly)"]
            for qa in bundle.quant_anchors[:14]:
                cand = f"- [{qa.category}] `{qa.locator}` (`{qa.value_token}`): {qa.context_line}"
                if len(("\n".join(q_lines + [cand]) + "\n").encode("utf-8")) > max(400, remaining // 2):
                    break
                q_lines.append(cand)
            if len(q_lines) > 1:
                block = "\n".join(q_lines)
                extras.append(block)
                remaining -= len((block + "\n\n").encode("utf-8"))

        if remaining > 400 and bundle.quotes:
            v_lines = ["## 8. Verbatim Quote Anchor Bank (`{source, quote}`)"]
            for q in bundle.quotes[:16]:
                cand = f"- `{q.qid}` [`{q.source_loc}`]: \"{q.verbatim_text}\""
                if len(("\n".join(v_lines + [cand]) + "\n").encode("utf-8")) > remaining - 80:
                    break
                v_lines.append(cand)
            if len(v_lines) > 1:
                extras.append("\n".join(v_lines))

        full_text = (rendered_core + ("\n" + "\n\n".join(extras) + "\n" if extras else "")).strip()
        return full_text + "\n\n<!-- END OF WRITING BRIEF (COMPLETE) -->\n"

    def write_intake_artifacts(self, bundle: IntakeBundle, work_dir: Path) -> tuple[Path, Path]:
        work_dir.mkdir(parents=True, exist_ok=True)
        brief_path = work_dir / "writing_brief.md"
        manifest_path = work_dir / "intake_manifest.json"
        brief_path.write_text(self.render_brief_markdown(bundle), encoding="utf-8")
        manifest_path.write_text(
            json.dumps(bundle.to_manifest_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return brief_path, manifest_path
