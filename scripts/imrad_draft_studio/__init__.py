"""Clean-room IMRaD manuscript drafting, conservation auditing, and publishing engine."""
from __future__ import annotations

from .artifact_publisher import RESULT_JSON_TARGET_CAP, ManuscriptPublisher
from .grounding_auditor import (
    AuditFinding,
    AuditReport,
    ConservationGroundingAuditor,
    ConservationMetrics,
    QuoteVerificationStats,
    Severity,
)
from .source_intake import (
    DOSSIER_CHUNK_BYTE_CAP,
    DOSSIER_INDEX_BYTE_CAP,
    CitationEntry,
    ContractFieldSpec,
    DedupCluster,
    DiscrepancyAlert,
    FigureTableAsset,
    IntakeBundle,
    ManuscriptIntakeEngine,
    ParsedTable,
    QuantitativeAnchor,
    QuoteAnchor,
    ReportingState,
    RuntimeContract,
    SourceDocument,
    UnionFindDedup,
)

SKILL_SLUG = "scientific-imrad-manuscript-studio"
ENGINE_VERSION = "4.5.0"

__all__ = [
    "SKILL_SLUG",
    "ENGINE_VERSION",
    "RESULT_JSON_TARGET_CAP",
    "DOSSIER_CHUNK_BYTE_CAP",
    "DOSSIER_INDEX_BYTE_CAP",
    "AuditFinding",
    "AuditReport",
    "CitationEntry",
    "ConservationGroundingAuditor",
    "ConservationMetrics",
    "ContractFieldSpec",
    "DedupCluster",
    "DiscrepancyAlert",
    "FigureTableAsset",
    "IntakeBundle",
    "ManuscriptIntakeEngine",
    "ManuscriptPublisher",
    "ParsedTable",
    "QuantitativeAnchor",
    "QuoteAnchor",
    "QuoteVerificationStats",
    "ReportingState",
    "RuntimeContract",
    "Severity",
    "SourceDocument",
    "UnionFindDedup",
]
