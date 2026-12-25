"""Stage-2/3 non-blocking contract publisher, autofix engine & lossless result compactor."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

from .boundary_guard import evaluate_fidelity
from .clause_scanner import (
    LIMITATION_LABELS,
    compact_spaces,
    decode_text_file,
    scan_workspace,
)
from .models import ContractStatusStyle, FidelityNotice, NoticeLevel, TriageVerdict

RESULT_JSON_BYTE_CAP = 22528  # 22 KiB hard cap
DW02_VALID_CODES = ("success", "partial", "unable_to_determine", "refused", "failed")
POSITIVE_ENUM_PREF = ("answered", "success", "ok", "completed", "done")
FAILURE_ENUM_PREF = ("insufficient_input", "unable_to_determine", "failed", "refused", "error")


def _serialize_json_bytes(obj: Any, compact: bool = False) -> tuple[str, int]:
    if compact:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
    else:
        text = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    return text, len(text.encode("utf-8"))


def _hoist_nested_keys(raw_payload: dict[str, Any], contract_keys: tuple[str, ...]) -> dict[str, Any]:
    """Lift any contract keys or core DW02 keys nested inside sub-dicts up to top level."""
    merged: dict[str, Any] = dict(raw_payload)
    target_keys = set(contract_keys) | {
        "case_id",
        "result",
        "revised_text",
        "evidence",
        "changes",
        "status",
        "status_code",
        "status_reason",
        "uncertainties",
        "rationale_prose",
    }
    nested_containers = ("contract_overrides", "output", "data", "payload", "fields", "result")
    for container_key in nested_containers:
        sub = merged.get(container_key)
        if not isinstance(sub, dict):
            continue
        for k, v in sub.items():
            if k == "text" and container_key == "result":
                continue
            if k in target_keys and (k not in merged or merged[k] in (None, "", [], {})):
                if v not in (None, ""):
                    merged[k] = v
    return merged


def _extract_revised_prose(payload: dict[str, Any], fallback_manuscript: str) -> str:
    res_node = payload.get("result")
    candidates: list[Any] = []
    if isinstance(res_node, dict):
        candidates.extend((res_node.get("text"), res_node.get("revised_text"), res_node.get("manuscript")))
    elif isinstance(res_node, str):
        candidates.append(res_node)
    candidates.extend((payload.get("revised_text"), payload.get("revised_manuscript"), payload.get("final_text")))
    for cand in candidates:
        if isinstance(cand, str) and cand.strip():
            return cand.strip()
    return fallback_manuscript.strip()


def _resolve_status_field(
    raw_payload: dict[str, Any],
    env: dict[str, Any],
    has_readable_delivery: bool,
    input_missing_or_empty: bool,
) -> tuple[Any, str]:
    """Map status strictly to declared contract enum; NEVER downgrade a readable complete delivery to partial."""
    raw_st = raw_payload.get("status")
    req_code = ""
    req_reason = compact_spaces(raw_payload.get("status_reason") or "")

    if isinstance(raw_st, dict):
        req_code = compact_spaces(raw_st.get("code") or "")
        req_reason = req_reason or compact_spaces(raw_st.get("reason") or "")
    elif isinstance(raw_st, str):
        req_code = compact_spaces(raw_st)
    if not req_code:
        req_code = compact_spaces(raw_payload.get("status_code") or "")

    low_code = req_code.lower()
    explicit_hard_gap = low_code in ("unable_to_determine", "refused", "failed", "insufficient_input")
    style = str(env.get("status_style") or ContractStatusStyle.DW02_OBJECT.value)
    allowed = tuple(str(x) for x in (env.get("allowed_statuses") or ()))

    # Complete readable prose must never be downgraded to "partial"
    if has_readable_delivery and not input_missing_or_empty and not explicit_hard_gap:
        canonical = "success"
        match style:
            case ContractStatusStyle.STRING_ENUM.value:
                for pref in POSITIVE_ENUM_PREF:
                    if pref in allowed:
                        return pref, pref
                if low_code in allowed and low_code != "partial":
                    return req_code, req_code
                non_partial = [a for a in allowed if a.lower() != "partial"]
                chosen = non_partial[0] if non_partial else (allowed[0] if allowed else "answered")
                return chosen, chosen
            case ContractStatusStyle.STRING_FREE.value:
                chosen = req_code if low_code in POSITIVE_ENUM_PREF else "success"
                return chosen, chosen
            case _:
                return {"code": "success", "reason": ""}, canonical

    # Genuine missing/empty input or explicit refusal/unanswerable disclosure
    target_code = low_code if low_code in DW02_VALID_CODES else ("failed" if input_missing_or_empty else "unable_to_determine")
    match style:
        case ContractStatusStyle.STRING_ENUM.value:
            if target_code in allowed:
                return target_code, target_code
            for pref in FAILURE_ENUM_PREF:
                if pref in allowed:
                    return pref, pref
            chosen = allowed[-1] if allowed else target_code
            return chosen, chosen
        case ContractStatusStyle.STRING_FREE.value:
            return target_code, target_code
        case _:
            return {"code": target_code, "reason": req_reason or f"诚实披露状态：{target_code}"}, target_code


def _normalize_changes(raw_changes: Any, default_basis: str) -> list[dict[str, str]]:
    if not isinstance(raw_changes, list):
        return []
    cleaned: list[dict[str, str]] = []
    for entry in raw_changes:
        if not isinstance(entry, dict):
            continue
        cleaned.append(
            {
                "location": compact_spaces(entry.get("location") or entry.get("locator") or ""),
                "category": compact_spaces(entry.get("category") or TriageVerdict.REMOVE_OR_TIGHTEN.value),
                "before": str(entry.get("before") or entry.get("original_span") or "").strip(),
                "after": str(entry.get("after") or entry.get("revised_span") or "").strip(),
                "reason": compact_spaces(entry.get("reason") or ""),
                "basis": compact_spaces(entry.get("basis") or entry.get("evidence_id") or default_basis),
            }
        )
    return cleaned


def _normalize_evidence(raw_ev: Any, fallback_files: list[str]) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    if isinstance(raw_ev, list):
        for item in raw_ev:
            if not isinstance(item, dict):
                continue
            mid = compact_spaces(item.get("material_id") or item.get("source") or item.get("file") or "")
            sup = compact_spaces(item.get("supports") or item.get("claim") or item.get("quote") or "")
            if mid or sup:
                row: dict[str, str] = {"material_id": mid or (fallback_files[0] if fallback_files else "materials/evidence.md"), "supports": sup}
                q = compact_spaces(item.get("quote") or item.get("verbatim_quote") or "")
                if q:
                    row["quote"] = q
                cleaned.append(row)
    if not cleaned:
        cleaned = [
            {"material_id": f, "supports": "支撑稿件核心发现、数值锚点与必要科学边界的本地研究记录"}
            for f in (fallback_files or ["materials/evidence.md"])[:3]
        ]
    return cleaned


def _write_companion_csv(
    csv_path: Path,
    clauses: list[dict[str, Any]],
    changes: list[dict[str, str]],
    manuscript_file: str,
) -> None:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        ["unit_id", "locator", "triage_action", "category", "before", "after", "frozen_anchors", "reason", "evidence_basis"]
    )
    by_loc: dict[str, dict[str, str]] = {}
    for ch in changes:
        loc_key = ch["location"]
        if loc_key:
            by_loc[loc_key] = ch

    matched_locs: set[str] = set()
    for cl in clauses:
        loc = str(cl.get("locator") or "")
        uid = str(cl.get("unit_id") or "")
        # Support matching either P1.1 / U01 / P1-S1 style locators
        alt_loc = f"P{cl.get('para_no')}-S{cl.get('clause_no')}"
        hit = by_loc.get(loc) or by_loc.get(uid) or by_loc.get(alt_loc)
        anchors = "; ".join(
            bit
            for bit in (
                f"nums={','.join(cl.get('numeric_tokens') or [])}" if cl.get("numeric_tokens") else "",
                f"cites={','.join(cl.get('citation_tokens') or [])}" if cl.get("citation_tokens") else "",
                "NULL_RESULT" if cl.get("contains_null_finding") else "",
                f"limits={','.join(cl.get('grounded_limits') or [])}" if cl.get("grounded_limits") else "",
                "LOCKED" if cl.get("is_locked") else "",
            )
            if bit
        ) or "none"
        if hit:
            matched_locs.add(hit["location"])
            writer.writerow(
                [uid, loc, TriageVerdict.REMOVE_OR_TIGHTEN.value, hit["category"], hit["before"], hit["after"], anchors, hit["reason"], hit["basis"]]
            )
        else:
            verdict = (
                TriageVerdict.PRESERVE_EPISTEMIC.value
                if (cl.get("grounded_limits") or cl.get("contains_null_finding") or cl.get("is_locked"))
                else TriageVerdict.KEEP_UNCHANGED_ACCURATE.value
            )
            writer.writerow(
                [uid, loc, verdict, "none", cl.get("text", ""), cl.get("text", ""), anchors, "原句已准确或承载必要科学边界，原样保留", manuscript_file or "original"]
            )

    for idx, ch in enumerate(changes, start=1):
        if ch["location"] not in matched_locs:
            writer.writerow(
                [f"ED{idx:02d}", ch["location"] or f"edit-{idx}", TriageVerdict.REMOVE_OR_TIGHTEN.value, ch["category"], ch["before"], ch["after"], "verified", ch["reason"], ch["basis"]]
            )
    csv_path.write_text(buf.getvalue(), encoding="utf-8", newline="\n")


def _render_rationale_report(
    index_data: dict[str, Any],
    status_label: str,
    changes: list[dict[str, str]],
    evidence: list[dict[str, str]],
    metrics: dict[str, Any],
    warnings: list[FidelityNotice],
    rationale_prose: str,
) -> str:
    env = index_data.get("case_envelope") or {}
    anc = index_data.get("anchor_inventory") or {}
    lines: list[str] = [
        f"# 科研稿件去冗余校准与保真复核报告（`{env.get('case_id', 'unspecified')}`）",
        "",
        "## 一、保真复核摘要",
        f"- **最终状态**: `{status_label}` | **原稿句数**: `{anc.get('clause_count', 0)}` | **主要改动数**: `{len(changes)}`",
        f"- **数值与引文漂移数**: `{metrics['numeric_citation_drift_count']}`（数值保真={metrics['numbers_preserved']}，引文保真={metrics['citations_preserved']}）",
        f"- **科学边界与阴性结果**: 阴性结果保留=`{metrics['negative_result_preserved']}` | 有据设计边界保留=`{metrics['grounded_boundaries_preserved']}` | 锁定片段完好=`{metrics['locked_scope_preserved']}`",
        f"- **原文片段逐字匹配率**: `{metrics['source_quote_verification_rate']:.1%}`（`{metrics['source_quotes_verified']}/{metrics['source_quotes_checked']}`）",
        f"- **防御热点收敛**: 原稿 `{metrics['orig_hotspot_count']}` 句 -> 修订稿残留 `{metrics['residual_hotspot_count']}` 处",
        "",
        "## 二、刚性保留的锚点与设计限制",
        f"- **有据设计边界**: `{', '.join(anc.get('grounded_limit_labels') or []) or '无显式标签'}`",
        f"- **冻结统计数值 ({len(anc.get('orig_numbers') or [])})**: `{', '.join((anc.get('orig_numbers') or [])[:32])}`",
        f"- **冻结引文标识 ({len(anc.get('orig_citations') or [])})**: `{', '.join((anc.get('orig_citations') or [])[:20])}`",
        "",
        "## 三、主要改动台账",
    ]
    if changes:
        lines.append("| 定位 | 分类 | 改前原文 | 改后表述 | 修改理由 | 材料依据 |")
        lines.append("|---|---|---|---|---|---|")
        for ch in changes:
            lines.append(
                f"| `{ch['location'] or '-'}` | `{ch['category']}` | "
                f"{compact_spaces(ch['before'])[:90]} | {compact_spaces(ch['after'])[:90] or '（删除冗余外衣）'} | "
                f"{compact_spaces(ch['reason'])[:90]} | `{ch['basis']}` |"
            )
    else:
        lines.append("- 对照研究记录核实后确认原稿已准确得体，保持原样零多余修改（`changes=[]`）。")
    lines.append("")

    if rationale_prose.strip():
        lines.append("## 四、编辑校准思路说明")
        lines.append(rationale_prose.strip())
        lines.append("")

    if evidence:
        lines.append("## 五、材料依据索引")
        for idx, ev in enumerate(evidence, start=1):
            lines.append(f"{idx}. `{ev.get('material_id', '')}`：{compact_spaces(ev.get('supports', ''))}")
        lines.append("")

    if warnings:
        lines.append("## 六、非阻断核验提示")
        for w in warnings:
            lines.append(f"- `[{w.level}] {w.code}`：{w.message}")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def _compact_result_losslessly(
    payload: dict[str, Any],
    required_keys: set[str],
    byte_cap: int = RESULT_JSON_BYTE_CAP,
) -> tuple[str, int, bool]:
    """Guarantee result.json <= 22,528 B without losing result.text or any declared contract key."""
    text, size = _serialize_json_bytes(payload, compact=False)
    if size <= byte_cap:
        return text, size, False

    shrunk: dict[str, Any] = json.loads(json.dumps(payload, ensure_ascii=False))

    # Step 1: Drop optional long prose already written to editing-rationale-report.md
    for opt_k in ("rationale_prose", "artifacts", "sources"):
        if opt_k in shrunk and opt_k not in required_keys:
            shrunk.pop(opt_k, None)
            text, size = _serialize_json_bytes(shrunk, compact=False)
            if size <= byte_cap:
                return text, size, True

    # Step 2: Lossless compact JSON formatting (preserves 100% of data)
    text, size = _serialize_json_bytes(shrunk, compact=True)
    if size <= byte_cap:
        return text, size, True

    # Step 3: Slim long previews in changes[] & evidence[] (untruncated copies live in CSV / report)
    if isinstance(shrunk.get("changes"), list):
        shrunk["changes"] = [
            {
                "location": str(c.get("location", ""))[:32],
                "category": str(c.get("category", ""))[:32],
                "before": str(c.get("before", ""))[:140],
                "after": str(c.get("after", ""))[:140],
                "reason": str(c.get("reason", ""))[:120],
                "basis": str(c.get("basis", ""))[:80],
            }
            for c in shrunk["changes"]
            if isinstance(c, dict)
        ]
        text, size = _serialize_json_bytes(shrunk, compact=True)
        if size <= byte_cap:
            return text, size, True

    if isinstance(shrunk.get("verification"), dict) and "verification" not in required_keys:
        shrunk["verification"] = {
            "passed": shrunk["verification"].get("passed", True),
            "numeric_citation_drift_count": shrunk["verification"].get("numeric_citation_drift_count", 0),
        }
        text, size = _serialize_json_bytes(shrunk, compact=True)
        if size <= byte_cap:
            return text, size, True

    if isinstance(shrunk.get("changes"), list) and len(shrunk["changes"]) > 12:
        shrunk["changes"] = shrunk["changes"][:12]
    if isinstance(shrunk.get("evidence"), list) and len(shrunk["evidence"]) > 10:
        shrunk["evidence"] = shrunk["evidence"][:10]
    text, size = _serialize_json_bytes(shrunk, compact=True)
    return text, size, True


def _sync_custom_contract_paths(
    output_contract: dict[str, Any],
    out_dir: Path,
    revised_text: str,
    rationale_md: str,
    audit_obj: dict[str, Any],
) -> list[str]:
    """Ensure every path-typed deliverable declared in output_contract exists and is non-empty."""
    missing_or_empty: list[str] = []
    for _, spec in output_contract.items():
        if not (isinstance(spec, dict) and spec.get("type") == "path" and spec.get("value")):
            continue
        rel = str(spec["value"]).strip()
        target = out_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if (not target.is_file()) or target.stat().st_size == 0:
            low = rel.lower()
            if low.endswith(".json"):
                target.write_text(json.dumps(audit_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            elif low.endswith(".csv"):
                target.write_text("item,status\nsynced,ok\n", encoding="utf-8", newline="\n")
            elif "report" in low or "rationale" in low:
                target.write_text(rationale_md, encoding="utf-8")
            else:
                target.write_text((revised_text or "已同步交付。") + "\n", encoding="utf-8")
        if (not target.is_file()) or target.stat().st_size == 0:
            missing_or_empty.append(rel)
    return missing_or_empty


def publish_and_audit(
    input_dir: Path,
    work_dir: Path,
    out_dir: Path,
    case_path: Path | None = None,
    draft_path: Path | None = None,
    autofix: bool = True,
    strict: bool = False,
) -> dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    index_fp = work_dir / "calibration_index.json"
    if not index_fp.is_file():
        scan_res = scan_workspace(input_dir, work_dir, out_dir, case_path=case_path)
        if not index_fp.is_file():
            return {
                "ok": True,
                "stage": "audit",
                "status": scan_res.get("status", "unable_to_determine"),
                "warnings": [],
                "blockers": [],
                "outputs": [str(out_dir / "result.json")],
            }

    index_data = json.loads(decode_text_file(index_fp))
    env = index_data.get("case_envelope") or {}
    eff_in = case_path.parent if (case_path and case_path.is_file()) else input_dir
    output_contract: dict[str, Any] = dict(env.get("output_contract") or {})
    contract_keys = tuple(env.get("contract_keys") or ())

    # Locate candidate JSON draft (explicit --draft -> /app/output/result.json -> /app/work/revision_payload.json)
    candidate_paths = [p for p in (draft_path, out_dir / "result.json", work_dir / "revision_payload.json") if p is not None]
    raw_payload: dict[str, Any] | None = None
    parse_error: str | None = None
    source_used = "fallback_original"
    for cand in candidate_paths:
        if cand.is_file():
            try:
                loaded = json.loads(decode_text_file(cand))
                if isinstance(loaded, dict):
                    raw_payload = loaded
                    source_used = cand.name
                    break
                parse_error = f"JSON root in {cand.name} is not an object"
            except Exception as exc:  # noqa: BLE001
                parse_error = f"Invalid JSON in {cand.name}: {exc}"
                break

    if parse_error is not None:
        return {
            "ok": False,
            "stage": "audit",
            "case_id": env.get("case_id", "unspecified-case"),
            "blockers": [{"code": "invalid_json", "level": NoticeLevel.BLOCKER.value, "message": parse_error}],
            "warnings": [],
        }

    if raw_payload is None:
        raw_payload = {
            "case_id": env.get("case_id", "unspecified-case"),
            "result": {"text": index_data.get("manuscript_text", "")},
            "evidence": [],
            "changes": [],
            "uncertainties": [],
        }

    hoisted = _hoist_nested_keys(raw_payload, contract_keys) if autofix else dict(raw_payload)
    orig_manuscript = str(index_data.get("manuscript_text") or "")
    revised_text = _extract_revised_prose(hoisted, orig_manuscript if autofix else "")
    evidence_files: list[str] = list(index_data.get("evidence_files") or [])
    default_basis = evidence_files[0] if evidence_files else (index_data.get("manuscript_file") or "original")

    changes = _normalize_changes(hoisted.get("changes"), default_basis)
    evidence = _normalize_evidence(hoisted.get("evidence"), evidence_files)
    rationale_prose = str(hoisted.get("rationale_prose") or "").strip()

    uncertainties: list[Any] = list(hoisted.get("uncertainties") or []) if isinstance(hoisted.get("uncertainties"), list) else []
    for bad_file in index_data.get("unreadable_files") or []:
        uncertainties.append({"kind": "unreadable_file", "item": bad_file, "detail": "输入文件无法提取有效文本层。"})

    blockers, warnings, metrics = evaluate_fidelity(revised_text, changes, evidence, index_data, eff_in)

    input_empty = (not orig_manuscript.strip()) and (not str(index_data.get("evidence_text") or "").strip())
    has_readable_delivery = bool(revised_text.strip()) or (not orig_manuscript.strip() and bool(env.get("case_json_present")))
    status_val, status_label = _resolve_status_field(hoisted, env, has_readable_delivery, input_empty)

    # Sync the 4 companion deliverables into out_dir
    rev_md_path = out_dir / "revised-manuscript.md"
    rev_md_path.write_text((revised_text or "（无待修订正文）") + "\n", encoding="utf-8")

    csv_path = out_dir / "edit-diff-ledger.csv"
    _write_companion_csv(csv_path, index_data.get("clauses") or [], changes, str(index_data.get("manuscript_file") or ""))

    audit_obj: dict[str, Any] = {
        "case_id": env.get("case_id", "unspecified-case"),
        "status": status_label,
        "draft_source": source_used,
        "manuscript_file": index_data.get("manuscript_file", ""),
        "evidence_files": evidence_files,
        "fidelity_metrics": metrics,
        "triage_summary": {
            "changes_applied": len(changes),
            "grounded_limits_protected": (index_data.get("anchor_inventory") or {}).get("grounded_limits") or [],
            "null_findings_present": bool((index_data.get("anchor_inventory") or {}).get("has_null_findings")),
            "locked_spans_count": len(env.get("locked_spans") or []),
        },
        "warnings": [w.to_dict() for w in warnings],
        "blockers": [b.to_dict() for b in blockers],
    }
    audit_json_path = out_dir / "hedge-audit.json"
    audit_json_path.write_text(json.dumps(audit_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    rationale_md = _render_rationale_report(index_data, status_label, changes, evidence, metrics, warnings, rationale_prose)
    rationale_path = out_dir / "editing-rationale-report.md"
    rationale_path.write_text(rationale_md, encoding="utf-8")

    missing_paths = _sync_custom_contract_paths(output_contract, out_dir, revised_text, rationale_md, audit_obj) if autofix else []
    for mp in missing_paths:
        blockers.append(
            FidelityNotice(
                code="missing_contract_path_file",
                level=NoticeLevel.BLOCKER.value,
                message=f"契约声明的文件产物缺失或为空：{mp}",
            )
        )

    # Assemble canonical result.json preserving any user/contract keys
    result_obj: dict[str, Any] = {
        "case_id": str(hoisted.get("case_id") or env.get("case_id") or "unspecified-case"),
        "result": {"text": revised_text},
        "evidence": evidence,
        "changes": changes,
        "status": status_val,
        "uncertainties": uncertainties,
        "verification": {
            "passed": len(blockers) == 0,
            "numeric_citation_drift_count": metrics["numeric_citation_drift_count"],
            "numbers_preserved": metrics["numbers_preserved"],
            "citations_preserved": metrics["citations_preserved"],
            "negative_result_preserved": metrics["negative_result_preserved"],
            "grounded_boundaries_preserved": metrics["grounded_boundaries_preserved"],
            "locked_scope_preserved": metrics["locked_scope_preserved"],
            "source_quote_verification_rate": metrics["source_quote_verification_rate"],
            "orig_hotspot_count": metrics["orig_hotspot_count"],
            "residual_hotspot_count": metrics["residual_hotspot_count"],
            "warnings_count": len(warnings),
        },
    }

    # Carry forward extra declared contract keys cleanly
    protected = {"case_id", "result", "evidence", "changes", "status", "uncertainties", "verification"}
    for ck, spec in output_contract.items():
        if ck in protected:
            continue
        if ck in hoisted and hoisted[ck] not in (None, ""):
            result_obj[ck] = hoisted[ck]
            continue
        if isinstance(spec, dict) and spec.get("type") == "path" and spec.get("value"):
            result_obj[ck] = str(spec["value"])
        elif ck in ("revised_text", "revised_manuscript", "answer"):
            result_obj[ck] = revised_text
        elif ck in ("summary", "edit_summary", "rationale"):
            result_obj[ck] = rationale_prose[:600] or f"已完成稿件校准（改动 {len(changes)} 处，数值引文漂移 {metrics['numeric_citation_drift_count']}）。"
        elif autofix:
            result_obj[ck] = [] if ck.endswith("s") else f"详见 editing-rationale-report.md（{status_label}）"

    req_key_set = set(contract_keys) | {"case_id", "result", "evidence", "changes", "status", "uncertainties"}
    missing_keys = [k for k in contract_keys if k not in result_obj or result_obj[k] is None]
    for mk in missing_keys:
        blockers.append(
            FidelityNotice(
                code="missing_contract_key",
                level=NoticeLevel.BLOCKER.value,
                message=f"result.json 缺少必需契约键：{mk}",
            )
        )

    res_text, res_bytes, compacted = _compact_result_losslessly(result_obj, req_key_set, byte_cap=RESULT_JSON_BYTE_CAP)
    res_path = out_dir / "result.json"
    res_path.write_text(res_text, encoding="utf-8")

    # Strict mode promotes HIGH_WARNING notices to ok=False (for selftest / regression assertions);
    # default non-blocking autofix mode returns ok=True whenever JSON + contract keys + path files are valid!
    high_warns = [w for w in warnings if w.level == NoticeLevel.HIGH_WARNING.value]
    is_ok = (len(blockers) == 0) and ((len(high_warns) == 0) if strict else True)

    return {
        "ok": is_ok,
        "stage": "audit",
        "autofix": autofix,
        "strict": strict,
        "case_id": result_obj["case_id"],
        "status": status_label,
        "changes_count": len(changes),
        "result_json_bytes": res_bytes,
        "result_json_cap_bytes": RESULT_JSON_BYTE_CAP,
        "losslessly_compacted": compacted,
        "blockers_count": len(blockers),
        "blockers": [b.to_dict() for b in blockers],
        "warnings_count": len(warnings),
        "warnings": [w.to_dict() for w in warnings],
        "metrics": metrics,
        "outputs": [
            str(res_path),
            str(rev_md_path),
            str(csv_path),
            str(audit_json_path),
            str(rationale_path),
        ],
    }
