"""Modular rule-driven fidelity verification guards for ProseCalibrator."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Callable

from .clause_scanner import (
    LIMITATION_LABELS,
    compact_spaces,
    decode_text_file,
    extract_citation_tokens,
    extract_numeric_tokens,
    has_null_finding,
    scan_hedge_hotspots,
    scan_limitation_types,
)
from .models import FidelityNotice, NoticeLevel

ABSOLUTE_CAUSAL_RE = re.compile(
    r"(?:"
    r"彻底证明(?:了)?因果|确凿证明.{0,10}因果|完全适用于所有(?:人群|条件|场景|土壤|地区)|毫无例外地(?:有效|成立)|绝对确保|"
    r"\b(?:proves?\s+conclusively|definitively\s+causes?|establishes?\s+direct\s+causation|"
    r"guarantees?\s+(?:in\s+all|universal)|universally\s+applicable\s+to\s+all|eliminates?\s+all\s+doubt)\b"
    r")",
    re.I,
)

FALSE_CONFOUNDER_CLEARANCE_RE = re.compile(
    r"(?:"
    r"已(?:完全|彻底)排除(?:了)?(?:所有|一切)?混杂(?:因素)?|不存在任何(?:混杂|干扰)因素|"
    r"\b(?:completely\s+free\s+of\s+confounding|all\s+confounders?\s+were\s+eliminated)\b"
    r")",
    re.I,
)

NULL_TO_ZERO_EFFECT_RE = re.compile(
    r"(?:证明(?:了)?完全无效应|确证无任何作用|\bproves?\s+(?:complete\s+)?absence\s+of\s+effect\b)",
    re.I,
)

BRACKET_RANGE_RE = re.compile(r"\[\s*(\d+(?:\s*[-–—,，]\s*\d+)*)\s*\]")
PUNCT_MAP = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "−": "-", "–": "-", "—": "-"})


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").translate(PUNCT_MAP)).strip().lower()


def _core_digit(token: str) -> str:
    hit = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", token)
    return hit.group(0).lower() if hit else token.lower()


def _bracket_id_set(cites: tuple[str, ...]) -> set[int]:
    expanded: set[int] = set()
    for c in cites:
        for grp in BRACKET_RANGE_RE.findall(c):
            for tok in re.split(r"[,，]", grp):
                tok = tok.strip()
                if tok.isdigit():
                    expanded.add(int(tok))
                elif (m := re.match(r"^(\d+)\s*[-–—]\s*(\d+)$", tok)) and 0 < int(m.group(2)) - int(m.group(1)) <= 60:
                    expanded.update(range(int(m.group(1)), int(m.group(2)) + 1))
    return expanded


@dataclass
class GuardState:
    orig_text: str
    ev_text: str
    rev_clean: str
    orig_norm: str
    rev_norm: str
    corpus_norm: str
    env: dict[str, Any]
    anc: dict[str, Any]
    changes: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    blockers: list[FidelityNotice] = field(default_factory=list)
    warnings: list[FidelityNotice] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)


def _rule_structure(st: GuardState) -> None:
    if st.orig_text.strip() and not st.rev_clean:
        st.blockers.append(FidelityNotice("empty_revised_prose", NoticeLevel.BLOCKER.value, "修订正文为空；必须交付完整的修订后正文。"))
    elif st.rev_clean.startswith("{") and ('"changes"' in st.rev_clean or '"result"' in st.rev_clean):
        st.blockers.append(FidelityNotice("json_dumped_into_prose", NoticeLevel.BLOCKER.value, "result.text 不能填入 JSON 源码或改动清单。"))
    elif st.orig_text.strip() and len(st.rev_clean) < max(24, int(len(st.orig_text.strip()) * 0.22)):
        st.warnings.append(
            FidelityNotice(
                "short_revised_prose",
                NoticeLevel.HIGH_WARNING.value,
                f"修订正文长度（{len(st.rev_clean)} 字符）低于原稿的 22%（原稿 {len(st.orig_text.strip())} 字符）。",
            )
        )


def _rule_numbers(st: GuardState) -> None:
    orig_nums = list(st.anc.get("orig_numbers") or [])
    rev_nums = extract_numeric_tokens(st.rev_clean)
    rev_set = set(rev_nums)
    rev_cores = {_core_digit(x) for x in rev_nums}
    rev_dense = re.sub(r"\s+", "", st.rev_clean).replace("℃", "°C").replace("−", "-").replace("≤", "<=").replace("≥", ">=").lower()

    dropped = [n for n in orig_nums if n not in rev_set and n not in rev_dense and _core_digit(n) not in rev_cores]
    if dropped:
        st.warnings.append(FidelityNotice("numeric_anchor_dropped", NoticeLevel.HIGH_WARNING.value, f"原稿数值未在修订正文中检测到：{dropped[:12]}"))

    ev_nums = extract_numeric_tokens(st.ev_text)
    known = {_core_digit(x) for x in (*orig_nums, *ev_nums)}
    src_dense = re.sub(r"\s+", "", st.orig_text + "\n" + st.ev_text).replace("−", "-").lower()
    fabricated = [
        rn
        for rn in rev_nums
        if (("." in _core_digit(rn)) or ("%" in rn) or rn.startswith(("p=", "p<", "p>", "r=", "n=", "hr=", "or=")))
        and _core_digit(rn) not in known
        and _core_digit(rn) not in src_dense
    ]
    if fabricated:
        st.warnings.append(FidelityNotice("fabricated_numeric_value", NoticeLevel.HIGH_WARNING.value, f"出现原稿与记录均未记载的数值：{fabricated[:10]}"))

    st.stats["dropped_nums"] = dropped
    st.stats["fabricated_nums"] = fabricated


def _rule_citations(st: GuardState) -> None:
    orig_cites = list(st.anc.get("orig_citations") or [])
    rev_cites = extract_citation_tokens(st.rev_clean)
    rev_norm_set = {_norm(c) for c in rev_cites}
    rev_ids = _bracket_id_set(rev_cites)

    dropped = [
        oc
        for oc in orig_cites
        if _norm(oc) not in rev_norm_set and not ((exp := _bracket_id_set((oc,))) and exp <= rev_ids)
    ]
    if dropped:
        st.warnings.append(FidelityNotice("citation_anchor_dropped", NoticeLevel.HIGH_WARNING.value, f"原稿引文标识缺失：{dropped[:10]}"))
    st.stats["dropped_cites"] = dropped


def _rule_null_and_boundaries(st: GuardState) -> None:
    null_ok = (not st.anc.get("has_null_findings")) or has_null_finding(st.rev_clean)
    if not null_ok:
        st.warnings.append(FidelityNotice("negative_result_erased", NoticeLevel.HIGH_WARNING.value, "原稿含阴性或无显著差异结果，但修订正文未检出。"))
    if NULL_TO_ZERO_EFFECT_RE.search(st.rev_clean) and not NULL_TO_ZERO_EFFECT_RE.search(st.orig_text):
        st.warnings.append(FidelityNotice("null_overstated_as_zero_effect", NoticeLevel.HIGH_WARNING.value, "请勿将“无显著差异”改写为“证明完全无效应”。"))

    rev_limits = set(scan_limitation_types(st.rev_clean))
    dropped_limits = [k for k in (st.anc.get("grounded_limits") or []) if k not in rev_limits]
    if dropped_limits:
        desc = ", ".join(f"{k}({LIMITATION_LABELS.get(k, k)})" for k in dropped_limits)
        st.warnings.append(FidelityNotice("grounded_boundary_deleted", NoticeLevel.HIGH_WARNING.value, f"材料记载的设计边界未保留：{desc}"))

    st.stats["null_ok"] = null_ok
    st.stats["dropped_limits"] = dropped_limits


def _rule_strength_and_locks(st: GuardState) -> None:
    overclaims = (
        [m.group(0) for m in ABSOLUTE_CAUSAL_RE.finditer(st.rev_clean) if _norm(m.group(0)) not in st.orig_norm]
        if st.anc.get("observational_guard")
        else []
    )
    if overclaims:
        st.warnings.append(FidelityNotice("observational_causal_overclaim", NoticeLevel.HIGH_WARNING.value, f"观察性/非随机研究新增绝对因果或普适断言：{overclaims}"))

    clearances = [m.group(0) for m in FALSE_CONFOUNDER_CLEARANCE_RE.finditer(st.rev_clean) if _norm(m.group(0)) not in st.orig_norm]
    if clearances:
        st.warnings.append(FidelityNotice("false_confounder_clearance", NoticeLevel.ADVISORY.value, f"删去无据混杂臆测时不应反手宣称已排除所有混杂：{clearances}"))

    broken_locks = [str(sp)[:100] for sp in (st.env.get("locked_spans") or []) if str(sp).strip() and _norm(str(sp)) not in st.rev_norm]
    if broken_locks:
        st.warnings.append(FidelityNotice("locked_span_modified", NoticeLevel.HIGH_WARNING.value, f"锁定或原样保留片段被改动：{broken_locks}"))

    st.stats["overclaims"] = overclaims
    st.stats["broken_locks"] = broken_locks


def _rule_quotes_and_hotspots(st: GuardState) -> None:
    checked = 0
    verified = 0
    for idx, ch in enumerate(st.changes):
        if isinstance(ch, dict) and len(bef := compact_spaces(ch.get("before") or "")) >= 4:
            checked += 1
            if _norm(bef).strip("\"'`") in st.orig_norm:
                verified += 1
            else:
                st.warnings.append(FidelityNotice("change_before_mismatch", NoticeLevel.HIGH_WARNING.value, f"changes[{idx}].before 未在原稿中逐字匹配：{bef[:90]!r}"))

    for idx, ev in enumerate(st.evidence):
        if isinstance(ev, dict) and len(qt := compact_spaces(ev.get("quote") or ev.get("verbatim_quote") or "")) >= 8:
            checked += 1
            if _norm(qt).strip("\"'`") in st.corpus_norm:
                verified += 1
            else:
                st.warnings.append(FidelityNotice("evidence_quote_mismatch", NoticeLevel.ADVISORY.value, f"evidence[{idx}].quote 未在输入材料中逐字匹配：{qt[:90]!r}"))

    residual = scan_hedge_hotspots(st.rev_clean)
    if residual:
        st.warnings.append(FidelityNotice("residual_defensive_hotspot", NoticeLevel.ADVISORY.value, f"修订正文残留 {len(residual)} 处启发式防御热点。"))

    st.stats["quotes_checked"] = checked
    st.stats["quotes_verified"] = verified
    st.stats["residual"] = residual


GUARD_PIPELINE: tuple[Callable[[GuardState], None], ...] = (
    _rule_structure,
    _rule_numbers,
    _rule_citations,
    _rule_null_and_boundaries,
    _rule_strength_and_locks,
    _rule_quotes_and_hotspots,
)


def _load_corpus_norm(index_data: dict[str, Any], input_dir: Path) -> str:
    parts = [str(index_data.get("manuscript_text") or ""), str(index_data.get("evidence_text") or ""), str(index_data.get("task_md_text") or "")]
    if input_dir.is_dir():
        for fp in sorted(input_dir.rglob("*")):
            if fp.is_file() and fp.suffix.lower() in (".txt", ".md", ".tex", ".json", ".yaml", ".yml", ".csv", ".tsv") and fp.stat().st_size <= 512 * 1024:
                try:
                    parts.append(decode_text_file(fp))
                except Exception:  # noqa: BLE001
                    pass
    return _norm("\n".join(parts))


def evaluate_fidelity(
    revised_text: str,
    changes: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    index_data: dict[str, Any],
    input_dir: Path,
) -> tuple[list[FidelityNotice], list[FidelityNotice], dict[str, Any]]:
    orig_text = str(index_data.get("manuscript_text") or "")
    rev_clean = (revised_text or "").strip()
    state = GuardState(
        orig_text=orig_text,
        ev_text=str(index_data.get("evidence_text") or ""),
        rev_clean=rev_clean,
        orig_norm=_norm(orig_text),
        rev_norm=_norm(rev_clean),
        corpus_norm=_load_corpus_norm(index_data, input_dir),
        env=dict(index_data.get("case_envelope") or {}),
        anc=dict(index_data.get("anchor_inventory") or {}),
        changes=changes,
        evidence=evidence,
    )
    for check_fn in GUARD_PIPELINE:
        check_fn(state)

    dropped_n = state.stats.get("dropped_nums") or []
    fab_n = state.stats.get("fabricated_nums") or []
    dropped_c = state.stats.get("dropped_cites") or []
    residual = state.stats.get("residual") or ()
    q_chk = int(state.stats.get("quotes_checked") or 0)
    q_ver = int(state.stats.get("quotes_verified") or 0)
    hi_cnt = sum(1 for w in state.warnings if w.level == NoticeLevel.HIGH_WARNING.value)

    metrics = {
        "hard_blocker_count": len(state.blockers),
        "high_warning_count": hi_cnt,
        "advisory_warning_count": len(state.warnings) - hi_cnt,
        "numeric_citation_drift_count": len(dropped_n) + len(fab_n) + len(dropped_c),
        "numbers_preserved": len(dropped_n) == 0,
        "fabricated_numbers_count": len(fab_n),
        "citations_preserved": len(dropped_c) == 0,
        "negative_result_preserved": bool(state.stats.get("null_ok", True)),
        "grounded_boundaries_preserved": len(state.stats.get("dropped_limits") or []) == 0,
        "observational_overclaim_count": len(state.stats.get("overclaims") or []),
        "locked_scope_preserved": len(state.stats.get("broken_locks") or []) == 0,
        "source_quotes_checked": q_chk,
        "source_quotes_verified": q_ver,
        "source_quote_verification_rate": round(q_ver / q_chk, 4) if q_chk else 1.0,
        "orig_hotspot_count": int(state.anc.get("hotspot_clause_count") or 0),
        "residual_hotspot_count": len(residual),
        "residual_hotspots": [{"pattern": h.pattern, "excerpt": h.excerpt} for h in residual],
    }
    return state.blockers, state.warnings, metrics
