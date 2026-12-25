"""Typed domain models for ProseCalibrator."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class HedgePattern(str, Enum):
    STRAWMAN_RETRACTION = "strawman_retraction"
    STACKED_HEDGES = "stacked_hedges"
    HOLLOW_FRAMING = "hollow_framing"
    UNGROUNDED_SKEPTICISM = "ungrounded_skepticism"


class LimitationType(str, Enum):
    NON_RANDOMIZED = "non_randomized"
    OBSERVATIONAL = "observational"
    SMALL_SAMPLE = "small_sample"
    SINGLE_SITE = "single_site"
    ATTRITION_MISSING = "attrition_missing"
    SELF_REPORTED = "self_reported"
    UNBLINDED = "unblinded"
    SHORT_HORIZON = "short_horizon"
    BENCH_OR_IN_VITRO = "bench_or_in_vitro"
    REPORTED_CONFOUNDING = "reported_confounding"
    UNDERPOWERED = "underpowered"


class TriageVerdict(str, Enum):
    REMOVE_OR_TIGHTEN = "remove_or_tighten"
    PRESERVE_EPISTEMIC = "preserve_epistemic"
    KEEP_UNCHANGED_ACCURATE = "keep_unchanged_accurate"


class NoticeLevel(str, Enum):
    BLOCKER = "blocker"
    HIGH_WARNING = "high_warning"
    ADVISORY = "advisory"


class ContractStatusStyle(str, Enum):
    DW02_OBJECT = "dw02_object"
    STRING_ENUM = "string_enum"
    STRING_FREE = "string_free"


@dataclass(frozen=True)
class HotspotHit:
    pattern: str
    excerpt: str


@dataclass(frozen=True)
class ClauseRecord:
    unit_id: str
    locator: str
    para_no: int
    clause_no: int
    text: str
    numeric_tokens: tuple[str, ...] = ()
    citation_tokens: tuple[str, ...] = ()
    contains_null_finding: bool = False
    grounded_limits: tuple[str, ...] = ()
    suspect_ungrounded_limits: tuple[str, ...] = ()
    hotspots: tuple[HotspotHit, ...] = ()
    is_locked: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit_id": self.unit_id,
            "locator": self.locator,
            "para_no": self.para_no,
            "clause_no": self.clause_no,
            "text": self.text,
            "numeric_tokens": list(self.numeric_tokens),
            "citation_tokens": list(self.citation_tokens),
            "contains_null_finding": self.contains_null_finding,
            "grounded_limits": list(self.grounded_limits),
            "suspect_ungrounded_limits": list(self.suspect_ungrounded_limits),
            "hotspots": [asdict(h) for h in self.hotspots],
            "is_locked": self.is_locked,
        }


@dataclass(frozen=True)
class FidelityNotice:
    code: str
    level: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "level": self.level, "message": self.message}


@dataclass(frozen=True)
class CaseEnvelope:
    case_id: str
    question_id: str
    instruction: str
    case_json_present: bool
    output_contract: dict[str, Any] = field(default_factory=dict)
    contract_keys: tuple[str, ...] = ()
    status_style: str = ContractStatusStyle.DW02_OBJECT.value
    allowed_statuses: tuple[str, ...] = ()
    locked_spans: tuple[str, ...] = ()
    has_lock_or_translation_rule: bool = False
    declared_materials: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "question_id": self.question_id,
            "instruction": self.instruction,
            "case_json_present": self.case_json_present,
            "output_contract": self.output_contract,
            "contract_keys": list(self.contract_keys),
            "status_style": self.status_style,
            "allowed_statuses": list(self.allowed_statuses),
            "locked_spans": list(self.locked_spans),
            "has_lock_or_translation_rule": self.has_lock_or_translation_rule,
            "declared_materials": list(self.declared_materials),
        }
