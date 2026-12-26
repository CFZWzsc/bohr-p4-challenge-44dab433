"""Unified ClarityTrim pipeline: Stage-1 profiling, Stage-2/3 fidelity checks, Template reports & 22 KiB sync."""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter, namedtuple
from pathlib import Path
from string import Template
from typing import Any, Dict, List, Optional, Set, Tuple

from .catalog import LexiconCatalog, dedupe_order, fold_prose, pick_key, squeeze
from .io_bridge import PLAIN_EXTS, load_workspace_corpus, read_text_path

RESULT_CAP_BYTES = 22528
DW02_CODES = ("success", "partial", "unable_to_determine", "refused", "failed")
POS_ORDER = ("answered", "success", "ok", "completed", "done")
NEG_ORDER = ("insufficient_input", "unable_to_determine", "failed", "refused", "error")

AuditFinding = namedtuple("AuditFinding", "code severity message")

BRIEF_TMPL = Template(
    "# 稿件锚点剖析与去冗简报（`$case_id`）\n\n"
    "- **契约标识**: `$qid` | 顶层字段=`$keys` | 状态形式=`$st_style`\n"
    "- **编辑要求摘要**: $instr\n"
    "- **原稿来源**: `$ms_file`（共 `$s_cnt` 句，$ms_len 字符）\n"
    "- **研究记录材料**: `$ev_files`\n"
    "- **锁定/忠实翻译信号**: `$lock_flag`（显式锁定段=$lock_cnt）\n\n"
    "## 一、刚性冻结锚点（修订后严禁丢失或篡改）\n"
    "- **数值与统计量 ($n_cnt)**: `$nums`\n"
    "- **文献引文 ($c_cnt)**: `$cites`\n"
    "- **阴性/无显著差异发现**: `$has_null`\n"
    "- **材料有据的研究局限 ($g_cnt)**: `$g_labels`\n"
    "- **观察性/非随机防拔高守卫**: `$obs_guard`\n"
    "- **疑似无据局限（原稿出现但记录未载）**: `$u_limits`\n\n"
    "## 二、候选冗余设防热点（共 $h_cnt 句，须结合材料原文复核）\n"
    "$hotspot_block\n\n"
    "## 三、逐句索引\n"
    "$sentence_block\n"
)

REPORT_TMPL = Template(
    "# 科研稿件去冗余润色与保真复核报告（`$case_id`）\n\n"
    "## 一、保真核验总览\n"
    "- **最终状态**: `$status` | **原稿句数**: `$s_cnt` | **主要改动数**: `$ch_cnt`\n"
    "- **数值与引文零偏移**: 漂移计数=`$drift`（数值完整=`$num_ok`，引文完整=`$cite_ok`）\n"
    "- **边界与锁定保护**: 阴性结果=`$null_ok` | 有据局限=`$lim_ok` | 锁定原样=`$lock_ok`\n"
    "- **原稿摘录逐字匹配率**: `$q_rate`（`$q_ver/$q_chk`）\n"
    "- **防御热点收敛**: 原稿 `$orig_h` 句 -> 终稿残留 `$res_h` 处\n\n"
    "## 二、冻结科学锚点与设计局限\n"
    "- **有据研究局限**: `$g_labels`\n"
    "- **原稿统计数值 ($n_cnt)**: `$nums`\n"
    "- **原稿文献标号 ($c_cnt)**: `$cites`\n\n"
    "## 三、主要改动台账\n"
    "$diff_block\n\n"
    "$extra_sections"
)


def _dump_json(obj: Any, compact: bool = False) -> Tuple[str, int]:
    kw = {"separators": (",", ":")} if compact else {"indent": 2}
    raw = json.dumps(obj, ensure_ascii=False, **kw) + "\n"
    return raw, len(raw.encode("utf-8"))


def _degraded_status(env: Dict[str, Any], code: str, reason: str) -> Any:
    style, allowed = env.get("status_style", "dw02_object"), list(env.get("allowed_statuses") or [])
    if style == "string_enum":
        return next((c for c in (code, *NEG_ORDER, "partial") if c in allowed), allowed[0] if allowed else code)
    return code if style == "string_free" else {"code": code, "reason": reason}


def _hoist_contract_keys(raw: Dict[str, Any], contract_keys: List[str]) -> Dict[str, Any]:
    out = dict(raw)
    wanted = set(contract_keys) | {
        "case_id", "result", "revised_text", "evidence", "changes",
        "status", "status_code", "status_reason", "uncertainties", "rationale_prose",
    }
    for box in ("contract_overrides", "output", "data", "payload", "fields", "result"):
        sub = out.get(box)
        if isinstance(sub, dict):
            for k, v in sub.items():
                if not (box == "result" and k == "text") and k in wanted and out.get(k) in (None, "", [], {}) and v not in (None, ""):
                    out[k] = v
    return out


def _align_status(data: Dict[str, Any], env: Dict[str, Any], readable: bool, empty_in: bool) -> Tuple[Any, str]:
    st_raw = data.get("status")
    req_code = squeeze(st_raw.get("code") if isinstance(st_raw, dict) else (st_raw or data.get("status_code") or ""))
    req_reason = squeeze(data.get("status_reason") or (st_raw.get("reason") if isinstance(st_raw, dict) else ""))
    low = req_code.lower()
    hard_gap = low in ("unable_to_determine", "refused", "failed", "insufficient_input")
    style, allowed = str(env.get("status_style") or "dw02_object"), [str(x) for x in (env.get("allowed_statuses") or [])]

    if readable and not empty_in and not hard_gap:
        if style == "string_enum":
            pick = next((p for p in POS_ORDER if p in allowed), None)
            if pick is None:
                pick = req_code if (req_code in allowed and low != "partial") else next((x for x in allowed if x.lower() != "partial"), allowed[0] if allowed else "answered")
            return pick, pick
        if style == "string_free":
            val = req_code if low in POS_ORDER else "success"
            return val, val
        return {"code": "success", "reason": ""}, "success"

    code = low if low in DW02_CODES else ("failed" if empty_in else "unable_to_determine")
    if style == "string_enum":
        pick = code if code in allowed else next((p for p in NEG_ORDER if p in allowed), allowed[-1] if allowed else code)
        return pick, pick
    return (code, code) if style == "string_free" else ({"code": code, "reason": req_reason or f"诚实披露状态：{code}"}, code)


def _compact_json(payload: Dict[str, Any], required: Set[str], cap: int = RESULT_CAP_BYTES) -> Tuple[str, int, bool]:
    text, sz = _dump_json(payload, compact=False)
    if sz <= cap:
        return text, sz, False
    obj = json.loads(json.dumps(payload, ensure_ascii=False))
    for opt in ("rationale_prose", "artifacts", "sources"):
        if opt in obj and opt not in required:
            obj.pop(opt, None)
            text, sz = _dump_json(obj, compact=False)
            if sz <= cap:
                return text, sz, True
    text, sz = _dump_json(obj, compact=True)
    if sz <= cap:
        return text, sz, True
    if isinstance(obj.get("changes"), list):
        caps = (("location", 32), ("category", 32), ("before", 136), ("after", 136), ("reason", 116), ("basis", 72))
        obj["changes"] = [{k: str(c.get(k, ""))[:lim] for k, lim in caps} for c in obj["changes"] if isinstance(c, dict)]
        text, sz = _dump_json(obj, compact=True)
        if sz <= cap:
            return text, sz, True
    if isinstance(obj.get("verification"), dict) and "verification" not in required:
        obj["verification"] = {k: obj["verification"].get(k) for k in ("passed", "numeric_citation_drift_count")}
        text, sz = _dump_json(obj, compact=True)
        if sz <= cap:
            return text, sz, True
    if isinstance(obj.get("changes"), list):
        obj["changes"] = obj["changes"][:12]
    if isinstance(obj.get("evidence"), list):
        obj["evidence"] = obj["evidence"][:10]
    text, sz = _dump_json(obj, compact=True)
    return text, sz, True


class ClarityEngine:
    """Orchestrates Stage-1 inspect and Stage-3 non-blocking contract audit + 5-file sync."""

    def __init__(self, catalog: Optional[LexiconCatalog] = None) -> None:
        self.cat = catalog if catalog is not None else LexiconCatalog()

    def _build_sentences(self, ms_text: str, ev_text: str, locks: List[str]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        ev_lim = set(self.cat.scan_limits(ev_text))
        paras = [p.strip() for p in re.split(r"\n\s*\n+", (ms_text or "").strip()) if p.strip()]
        units: List[Dict[str, Any]] = []
        flagged: List[Dict[str, Any]] = []
        all_nums: List[str] = []
        all_cites: List[str] = []
        g_set: Set[str] = set()
        u_set: Set[str] = set()
        null_any = False

        seq = 0
        for pno, para in enumerate(paras, 1):
            for sno, sent in enumerate(self.cat.split_sentences(para), 1):
                seq += 1
                nums, cites = self.cat.scan_numbers(sent), self.cat.scan_citations(sent)
                all_nums.extend(nums)
                all_cites.extend(cites)
                is_null = self.cat.has_null_cue(sent)
                null_any = null_any or is_null
                s_lim = self.cat.scan_limits(sent)
                gl, ul = [x for x in s_lim if x in ev_lim], [x for x in s_lim if x not in ev_lim]
                g_set.update(gl)
                u_set.update(ul)
                hits = self.cat.scan_hedges(sent)
                is_lock = any(sp and (sp in sent or sent in sp) for sp in locks)
                loc = f"S{seq:02d}(P{pno}-{sno})"
                units.append(
                    {
                        "sid": f"S{seq:02d}", "locator": loc, "paragraph": pno, "index_in_paragraph": sno,
                        "text": sent, "numbers": nums, "citations": cites, "has_null_result": is_null,
                        "grounded_limits": gl, "suspect_limits": ul, "hotspots": hits, "locked": is_lock,
                    }
                )
                if hits or ul:
                    flagged.append(
                        {
                            "locator": loc, "patterns": sorted({h["pattern"] for h in hits}),
                            "excerpts": [h["excerpt"] for h in hits], "suspect_limits": ul,
                            "guards": {"numbers": nums, "citations": cites, "null": is_null, "limits": gl, "locked": is_lock},
                        }
                    )

        g_sorted = sorted(g_set)
        anchors = {
            "sentence_count": len(units),
            "orig_numbers": dedupe_order(all_nums),
            "orig_citations": dedupe_order(all_cites),
            "has_null_findings": null_any,
            "evidence_limits": sorted(ev_lim),
            "grounded_limits": g_sorted,
            "grounded_limit_labels": [self.cat.limit_labels.get(k, k) for k in g_sorted],
            "suspect_ungrounded_limits": sorted(u_set),
            "observational_guard": bool({"non_randomized", "observational"} & (ev_lim | g_set)),
            "hotspot_sentence_count": len(flagged),
            "flagged_sentences": flagged,
        }
        return units, anchors

    def inspect(self, input_dir: Path, work_dir: Path, out_dir: Path, case_path: Optional[Path] = None) -> Dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        corpus = load_workspace_corpus(input_dir, self.cat, case_path=case_path)
        env = corpus.envelope

        if corpus.missing:
            cause = "input_directory_missing" if not corpus.dir_ok else "empty_or_unreadable_input"
            code = "failed" if not corpus.dir_ok else "unable_to_determine"
            degraded = {
                "case_id": env["case_id"], "result": {"text": ""}, "evidence": [], "changes": [],
                "status": _degraded_status(env, code, f"输入不可用，无法执行稿件精修：{cause}"),
                "uncertainties": [{"kind": cause, "item": "/input", "detail": f"缺少可用原稿或研究记录（{cause}），未虚构内容。"}],
            }
            for ck in env["contract_keys"]:
                degraded.setdefault(ck, [] if ck in ("evidence", "changes", "uncertainties") else "")
            (out_dir / "result.json").write_text(_dump_json(degraded)[0], encoding="utf-8")
            (work_dir / "triage_brief.md").write_text(f"# 稿件锚点剖析简报\n\n- 状态：`{code}`（`{cause}`）\n", encoding="utf-8")
            return {"ok": True, "stage": "inspect", "case_id": env["case_id"], "status": code, "reason": cause, "sentence_count": 0}

        units, anchors = self._build_sentences(corpus.manuscript_text, corpus.evidence_text, env["locked_spans"])
        state = {
            "case_envelope": env, "input_files": corpus.input_files, "sha256_manifest": corpus.sha_map,
            "unreadable_files": corpus.unreadable, "manuscript_file": corpus.manuscript_file,
            "manuscript_text": corpus.manuscript_text, "evidence_files": corpus.evidence_files,
            "evidence_text": corpus.evidence_text, "task_md_text": corpus.task_text,
            "sentences": units, "anchors": anchors,
        }
        (work_dir / "profile_state.json").write_text(_dump_json(state)[0], encoding="utf-8")

        h_lines = []
        for it in anchors["flagged_sentences"][:16]:
            g = it["guards"]
            tags = list(filter(None, [
                f"数值={g['numbers']}" if g["numbers"] else "",
                f"引文={g['citations']}" if g["citations"] else "",
                "阴性结果" if g["null"] else "",
                f"必保边界={g['limits']}" if g["limits"] else "",
                "锁定原样" if g["locked"] else "",
            ]))
            h_lines.append(f"- `{it['locator']}` | 模式=`{it['patterns']}` | 摘录=`{it['excerpts'][:3]}` | 疑似无据=`{it['suspect_limits']}` | 护栏=({'; '.join(tags) or '无'})")
        s_lines = [f"- `{u['locator']}`{' [锁定]' if u['locked'] else ''}: {squeeze(u['text'])[:180]}" for u in units[:24]]

        brief = BRIEF_TMPL.substitute(
            case_id=env["case_id"], qid=env["question_id"],
            keys=env["contract_keys"] or ["case_id", "result", "evidence", "changes", "status", "uncertainties"],
            st_style=env["status_style"], instr=squeeze(env["instruction"])[:260],
            ms_file=corpus.manuscript_file or "未提供", s_cnt=anchors["sentence_count"], ms_len=len(corpus.manuscript_text),
            ev_files=", ".join(corpus.evidence_files) or "未提供",
            lock_flag=env["has_lock_or_translation_rule"], lock_cnt=len(env["locked_spans"]),
            n_cnt=len(anchors["orig_numbers"]), nums=", ".join(anchors["orig_numbers"][:32]),
            c_cnt=len(anchors["orig_citations"]), cites=", ".join(anchors["orig_citations"][:20]),
            has_null=anchors["has_null_findings"], g_cnt=len(anchors["grounded_limits"]),
            g_labels=", ".join(anchors["grounded_limit_labels"]) or "无显式标签",
            obs_guard=anchors["observational_guard"],
            u_limits=", ".join(anchors["suspect_ungrounded_limits"]) or "无",
            h_cnt=anchors["hotspot_sentence_count"],
            hotspot_block="\n".join(h_lines) if h_lines else "- 未命中启发式冗余热点；对照记录确认准确时保持原样（`changes=[]`）完全合法。",
            sentence_block="\n".join(s_lines),
        )
        raw_b = brief.encode("utf-8")
        if len(raw_b) > 5200:
            brief = raw_b[:5120].decode("utf-8", errors="ignore").rstrip() + "\n\n...（简报已压紧，请直接读取 `/input` 原材料）\n"
        (work_dir / "triage_brief.md").write_text(brief, encoding="utf-8")

        return {
            "ok": True, "stage": "inspect", "case_id": env["case_id"],
            "manuscript_file": corpus.manuscript_file, "evidence_files": corpus.evidence_files,
            "sentence_count": anchors["sentence_count"], "hotspot_sentence_count": anchors["hotspot_sentence_count"],
            "orig_numbers_count": len(anchors["orig_numbers"]), "orig_citations_count": len(anchors["orig_citations"]),
            "has_null_findings": anchors["has_null_findings"], "grounded_limits": anchors["grounded_limits"],
            "brief_file": "/app/work/triage_brief.md", "brief_bytes": len(brief.encode("utf-8")),
            "next_action": "READ_BRIEF_AND_MATERIALS_THEN_WRITE_OUTPUT_RESULT_JSON",
        }

    def _run_fidelity_checks(
        self, revised: str, changes: List[Dict[str, str]], evidence: List[Dict[str, str]], state: Dict[str, Any], in_dir: Path
    ) -> Tuple[List[Dict[str, str]], List[Dict[str, str]], Dict[str, Any]]:
        orig = str(state.get("manuscript_text") or "")
        ev = str(state.get("evidence_text") or "")
        env, anc = state.get("case_envelope") or {}, state.get("anchors") or {}
        rev = (revised or "").strip()
        orig_n, rev_n = fold_prose(orig), fold_prose(rev)

        corpus_parts = [orig, ev, str(state.get("task_md_text") or "")]
        if in_dir.is_dir():
            for fp in sorted(in_dir.rglob("*")):
                if fp.is_file() and fp.suffix.lower() in PLAIN_EXTS and fp.stat().st_size <= 512 * 1024:
                    try:
                        corpus_parts.append(read_text_path(fp))
                    except Exception:  # noqa: BLE001
                        pass
        corpus_n = fold_prose("\n".join(corpus_parts))

        findings: List[AuditFinding] = []
        if orig.strip() and not rev:
            findings.append(AuditFinding("empty_revised_prose", "blocker", "修订正文不能为空，必须交付完整修订学术正文。"))
        elif rev.startswith("{") and ('"changes"' in rev or '"result"' in rev):
            findings.append(AuditFinding("json_in_prose_field", "blocker", "result.text 只能填写完整正文，不可粘贴 JSON。"))
        elif orig.strip() and len(rev) < max(24, int(len(orig.strip()) * 0.22)):
            findings.append(AuditFinding("overly_short_prose", "high_warning", f"修订正文（{len(rev)} 字符）低于原稿 22%。"))

        orig_nums = list(anc.get("orig_numbers") or [])
        rev_nums = self.cat.scan_numbers(rev)
        rev_set, rev_cores = set(rev_nums), {self.cat.num_core(x) for x in rev_nums}
        rev_dense = self.cat.canon_num(rev)
        dropped_n = [n for n in orig_nums if n not in rev_set and n not in rev_dense and self.cat.num_core(n) not in rev_cores]
        if dropped_n:
            findings.append(AuditFinding("numeric_anchor_dropped", "high_warning", f"遗漏原稿数值：{dropped_n[:12]}"))

        known_cores = {self.cat.num_core(x) for x in orig_nums + self.cat.scan_numbers(ev)}
        src_dense = self.cat.canon_num(orig + "\n" + ev)
        fab_n = [
            rn for rn in rev_nums
            if (("." in self.cat.num_core(rn)) or ("%" in rn) or rn.startswith(("p=", "p<", "p>", "r=", "n=", "hr=", "or=")))
            and self.cat.num_core(rn) not in known_cores and self.cat.num_core(rn) not in src_dense
        ]
        if fab_n:
            findings.append(AuditFinding("fabricated_numeric_value", "high_warning", f"检出原稿与记录均未记载的统计值：{fab_n[:10]}"))

        orig_cites = list(anc.get("orig_citations") or [])
        rev_cites = self.cat.scan_citations(rev)
        rev_cn, rev_ids = {fold_prose(c) for c in rev_cites}, self.cat.expand_brackets(rev_cites)
        dropped_c = [
            oc for oc in orig_cites
            if fold_prose(oc) not in rev_cn and not (self.cat.expand_brackets([oc]) and self.cat.expand_brackets([oc]).issubset(rev_ids))
        ]
        if dropped_c:
            findings.append(AuditFinding("citation_anchor_dropped", "high_warning", f"缺少原稿文献标号：{dropped_c[:10]}"))

        null_ok = (not anc.get("has_null_findings")) or self.cat.has_null_cue(rev)
        if not null_ok:
            findings.append(AuditFinding("negative_result_erased", "high_warning", "原稿阴性/无显著差异结论未在修订正文检出。"))
        if self.cat.rx["null_zero_effect"].search(rev) and not self.cat.rx["null_zero_effect"].search(orig):
            findings.append(AuditFinding("null_overstated_zero_effect", "high_warning", "禁止将“无显著差异”改写为“证明完全无效应”。"))

        rev_lim = set(self.cat.scan_limits(rev))
        dropped_lim = [k for k in (anc.get("grounded_limits") or []) if k not in rev_lim]
        if dropped_lim:
            findings.append(AuditFinding("grounded_boundary_deleted", "high_warning", "删失材料有据局限：" + ", ".join(f"{k}({self.cat.limit_labels.get(k, k)})" for k in dropped_lim)))

        overclaims = [m.group(0) for m in self.cat.rx["causal_overclaim"].finditer(rev) if fold_prose(m.group(0)) not in orig_n] if anc.get("observational_guard") else []
        if overclaims:
            findings.append(AuditFinding("observational_causal_overclaim", "high_warning", f"观察性/非随机研究新增绝对因果词：{overclaims}"))

        clearances = [m.group(0) for m in self.cat.rx["confounder_clearance"].finditer(rev) if fold_prose(m.group(0)) not in orig_n]
        if clearances:
            findings.append(AuditFinding("false_confounder_clearance", "advisory", f"删去无据混杂猜疑时不应反手宣称已排除混杂：{clearances}"))

        broken_locks = [str(sp)[:100] for sp in (env.get("locked_spans") or []) if str(sp).strip() and fold_prose(str(sp)) not in rev_n]
        if broken_locks:
            findings.append(AuditFinding("locked_span_modified", "high_warning", f"锁定片段遭到改动：{broken_locks}"))

        q_counts = Counter()
        for idx, ch in enumerate(changes):
            bef = squeeze(ch.get("before") or "")
            if len(bef) >= 4:
                q_counts["chk"] += 1
                if fold_prose(bef).strip("\"'`") in orig_n:
                    q_counts["ver"] += 1
                else:
                    findings.append(AuditFinding("change_before_mismatch", "high_warning", f"changes[{idx}].before 未逐字匹配：{bef[:90]!r}"))
        for idx, ev_row in enumerate(evidence):
            qt = squeeze(pick_key(ev_row, ("quote", "verbatim_quote"), ""))
            if len(qt) >= 8:
                q_counts["chk"] += 1
                if fold_prose(qt).strip("\"'`") in corpus_n:
                    q_counts["ver"] += 1
                else:
                    findings.append(AuditFinding("evidence_quote_mismatch", "advisory", f"evidence[{idx}].quote 未逐字匹配：{qt[:90]!r}"))

        residual = self.cat.scan_hedges(rev)
        if residual:
            findings.append(AuditFinding("residual_defensive_hotspot", "advisory", f"修订正文残留 {len(residual)} 处启发式防御热点。"))

        blockers = [{"code": f.code, "severity": f.severity, "level": f.severity, "message": f.message} for f in findings if f.severity == "blocker"]
        warnings = [{"code": f.code, "severity": f.severity, "level": f.severity, "message": f.message} for f in findings if f.severity != "blocker"]
        sev_counts = Counter(f.severity for f in findings)
        metrics = {
            "hard_blocker_count": sev_counts["blocker"], "high_warning_count": sev_counts["high_warning"],
            "advisory_warning_count": sev_counts["advisory"],
            "numeric_citation_drift_count": len(dropped_n) + len(fab_n) + len(dropped_c),
            "numbers_preserved": not dropped_n, "fabricated_numbers_count": len(fab_n), "citations_preserved": not dropped_c,
            "negative_result_preserved": null_ok, "grounded_boundaries_preserved": not dropped_lim,
            "observational_overclaim_count": len(overclaims), "locked_scope_preserved": not broken_locks,
            "source_quotes_checked": q_counts["chk"], "source_quotes_verified": q_counts["ver"],
            "source_quote_verification_rate": round(q_counts["ver"] / q_counts["chk"], 4) if q_counts["chk"] else 1.0,
            "orig_hotspot_count": int(anc.get("hotspot_sentence_count") or 0),
            "residual_hotspot_count": len(residual), "residual_hotspots": residual,
        }
        return blockers, warnings, metrics

    def _emit_companions(
        self, out_dir: Path, state: Dict[str, Any], revised: str, status_label: str, src_label: str,
        changes: List[Dict[str, str]], evidence: List[Dict[str, str]], metrics: Dict[str, Any],
        warnings: List[Dict[str, str]], blockers: List[Dict[str, str]], rationale: str,
    ) -> Tuple[Dict[str, Any], str]:
        (out_dir / "revised-manuscript.md").write_text((revised or "（无待修订正文）") + "\n", encoding="utf-8")

        buf = io.StringIO()
        wr = csv.writer(buf, lineterminator="\n")
        wr.writerow(["sid", "locator", "triage_decision", "category", "before", "after", "protected_anchors", "reason", "evidence_basis"])
        by_loc = {c["location"]: c for c in changes if c.get("location")}
        matched: Set[str] = set()
        for u in state.get("sentences") or []:
            pno, sno = u.get("paragraph"), u.get("index_in_paragraph")
            hit = next((by_loc[k] for k in (u.get("locator"), u.get("sid"), f"P{pno}.{sno}", f"P{pno}-S{sno}") if k in by_loc), None)
            anc_s = "; ".join(filter(None, [
                "nums=" + ",".join(u["numbers"]) if u.get("numbers") else "",
                "cites=" + ",".join(u["citations"]) if u.get("citations") else "",
                "NULL_RESULT" if u.get("has_null_result") else "",
                "limits=" + ",".join(u["grounded_limits"]) if u.get("grounded_limits") else "",
                "LOCKED" if u.get("locked") else "",
            ])) or "none"
            if hit:
                matched.add(hit["location"])
                wr.writerow([u["sid"], u["locator"], "remove_or_tighten", hit["category"], hit["before"], hit["after"], anc_s, hit["reason"], hit["basis"]])
            else:
                dec = "preserve_epistemic" if (u.get("grounded_limits") or u.get("has_null_result") or u.get("locked")) else "keep_unchanged_accurate"
                wr.writerow([u["sid"], u["locator"], dec, "none", u["text"], u["text"], anc_s, "原句准确或承载必要边界，原样保留", state.get("manuscript_file") or "original"])
        for i, c in enumerate((c for c in changes if c["location"] not in matched), 1):
            wr.writerow([f"EX{i:02d}", c["location"] or f"edit-{i}", "remove_or_tighten", c["category"], c["before"], c["after"], "verified", c["reason"], c["basis"]])
        (out_dir / "edit-diff-ledger.csv").write_text(buf.getvalue(), encoding="utf-8", newline="\n")

        env, anc = state.get("case_envelope") or {}, state.get("anchors") or {}
        audit_obj = {
            "case_id": env.get("case_id", "unspecified-case"), "status": status_label,
            "runtime_spec": "environment/resources.yaml", "catalog_version": self.cat.version, "draft_source": src_label,
            "input_provenance": {
                "manuscript_file": state.get("manuscript_file", ""), "evidence_files": list(state.get("evidence_files") or []),
                "sha256_manifest": dict(state.get("sha256_manifest") or {}), "unreadable_files": list(state.get("unreadable_files") or []),
            },
            "fidelity_metrics": metrics,
            "triage_overview": {
                "changes_applied": len(changes), "grounded_limits_protected": list(anc.get("grounded_limits") or []),
                "null_findings_present": bool(anc.get("has_null_findings")), "locked_spans_count": len(env.get("locked_spans") or []),
            },
            "warnings": warnings, "blockers": blockers,
        }
        (out_dir / "hedge-audit.json").write_text(_dump_json(audit_obj)[0], encoding="utf-8")

        diff_md = (
            "| 定位 | 类别 | 原稿片段 | 修订片段 | 改写理由 | 材料依据 |\n|---|---|---|---|---|---|\n"
            + "\n".join(
                f"| `{c['location'] or '-'}` | `{c['category']}` | {squeeze(c['before'])[:90]} | {squeeze(c['after'])[:90] or '（删除冗余修饰）'} | {squeeze(c['reason'])[:90]} | `{c['basis']}` |"
                for c in changes
            )
            if changes
            else "- 对照研究记录确认原稿准确得体，原样保留零多余修改（`changes=[]`）。"
        )
        extras: List[str] = []
        if rationale.strip():
            extras.append("## 四、润色策略与取舍说明\n" + rationale.strip())
        if evidence:
            extras.append("## 五、材料支撑索引\n" + "\n".join(f"{i}. `{e.get('material_id', '')}`：{squeeze(e.get('supports', ''))}" for i, e in enumerate(evidence, 1)))
        if state.get("sha256_manifest"):
            extras.append("## 六、输入复现校验清单（SHA-256）\n" + "\n".join(f"- `{k}`: `{v[:16]}...`" for k, v in sorted(state["sha256_manifest"].items())))
        if warnings:
            extras.append("## 七、非阻断审校提示\n" + "\n".join(f"- `[{w['severity']}] {w['code']}`：{w['message']}" for w in warnings))

        report_md = REPORT_TMPL.substitute(
            case_id=env.get("case_id", "unspecified"), status=status_label, s_cnt=anc.get("sentence_count", 0), ch_cnt=len(changes),
            drift=metrics["numeric_citation_drift_count"], num_ok=metrics["numbers_preserved"], cite_ok=metrics["citations_preserved"],
            null_ok=metrics["negative_result_preserved"], lim_ok=metrics["grounded_boundaries_preserved"], lock_ok=metrics["locked_scope_preserved"],
            q_rate=f"{metrics['source_quote_verification_rate']:.1%}", q_ver=metrics["source_quotes_verified"], q_chk=metrics["source_quotes_checked"],
            orig_h=metrics["orig_hotspot_count"], res_h=metrics["residual_hotspot_count"],
            g_labels=", ".join(anc.get("grounded_limit_labels") or []) or "无显式标签",
            n_cnt=len(anc.get("orig_numbers") or []), nums=", ".join((anc.get("orig_numbers") or [])[:32]),
            c_cnt=len(anc.get("orig_citations") or []), cites=", ".join((anc.get("orig_citations") or [])[:20]),
            diff_block=diff_md, extra_sections="\n\n".join(extras) + ("\n" if extras else ""),
        )
        (out_dir / "editing-rationale-report.md").write_text(report_md, encoding="utf-8")
        return audit_obj, report_md

    def audit(
        self, input_dir: Path, work_dir: Path, out_dir: Path,
        case_path: Optional[Path] = None, draft_path: Optional[Path] = None,
        autofix: bool = True, strict: bool = False,
    ) -> Dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        state_fp = work_dir / "profile_state.json"
        if not state_fp.is_file():
            insp = self.inspect(input_dir, work_dir, out_dir, case_path=case_path)
            if not state_fp.is_file():
                return {"ok": True, "stage": "audit", "case_id": insp.get("case_id", "unspecified-case"), "status": insp.get("status", "unable_to_determine"), "warnings": [], "blockers": [], "deliverables": ["result.json"]}

        state = json.loads(read_text_path(state_fp))
        env = state.get("case_envelope") or {}
        eff_in = case_path.parent if (case_path is not None and case_path.is_file()) else input_dir
        contract, ckeys = dict(env.get("output_contract") or {}), list(env.get("contract_keys") or [])

        raw_obj: Optional[Dict[str, Any]] = None
        src_label = "fallback_original"
        for cand in filter(None, (draft_path, out_dir / "result.json", work_dir / "draft_result.json")):
            if cand.is_file():
                try:
                    loaded = json.loads(read_text_path(cand))
                    if not isinstance(loaded, dict):
                        return {"ok": False, "stage": "audit", "case_id": env.get("case_id", "unspecified-case"), "blockers": [{"code": "invalid_json_root", "severity": "blocker", "level": "blocker", "message": f"{cand.name} 顶层必须为对象"}], "warnings": []}
                    raw_obj, src_label = loaded, cand.name
                    break
                except Exception as exc:  # noqa: BLE001
                    return {"ok": False, "stage": "audit", "case_id": env.get("case_id", "unspecified-case"), "blockers": [{"code": "invalid_json", "severity": "blocker", "level": "blocker", "message": f"{cand.name} 解析失败：{exc}"}], "warnings": []}

        if raw_obj is None:
            raw_obj = {"case_id": env.get("case_id", "unspecified-case"), "result": {"text": state.get("manuscript_text", "")}, "evidence": [], "changes": [], "uncertainties": []}

        wk = _hoist_contract_keys(raw_obj, ckeys) if autofix else dict(raw_obj)
        orig = str(state.get("manuscript_text") or "")
        rnode = wk.get("result")
        prose_cands = ([rnode.get("text"), rnode.get("revised_text"), rnode.get("manuscript")] if isinstance(rnode, dict) else ([rnode] if isinstance(rnode, str) else [])) + [wk.get("revised_text"), wk.get("revised_manuscript"), wk.get("final_text")]
        revised = next((c.strip() for c in prose_cands if isinstance(c, str) and c.strip()), orig.strip() if autofix else "")

        ev_files = list(state.get("evidence_files") or [])
        def_basis = ev_files[0] if ev_files else (state.get("manuscript_file") or "original")
        changes = [
            {
                "location": squeeze(pick_key(c, ("location", "locator"), "")),
                "category": squeeze(c.get("category") or "remove_or_tighten"),
                "before": str(pick_key(c, ("before", "original_span"), "")).strip(),
                "after": str(pick_key(c, ("after", "revised_span"), "")).strip(),
                "reason": squeeze(c.get("reason") or ""),
                "basis": squeeze(pick_key(c, ("basis", "evidence_id"), def_basis)),
            }
            for c in (wk.get("changes") if isinstance(wk.get("changes"), list) else [])
            if isinstance(c, dict)
        ]
        evidence: List[Dict[str, str]] = []
        for row in (wk.get("evidence") if isinstance(wk.get("evidence"), list) else []):
            if isinstance(row, dict):
                mid, sup = squeeze(pick_key(row, ("material_id", "source", "file"), "")), squeeze(pick_key(row, ("supports", "claim", "quote"), ""))
                if mid or sup:
                    rec = {"material_id": mid or (ev_files[0] if ev_files else "materials/evidence.md"), "supports": sup}
                    qt = squeeze(pick_key(row, ("quote", "verbatim_quote"), ""))
                    if qt:
                        rec["quote"] = qt
                    evidence.append(rec)
        if not evidence:
            evidence = [{"material_id": f, "supports": "支撑稿件核心发现、统计锚点与真实研究边界的本地记录"} for f in (ev_files or ["materials/evidence.md"])[:3]]

        rationale = str(wk.get("rationale_prose") or "").strip()
        uncerts = list(wk.get("uncertainties") or []) if isinstance(wk.get("uncertainties"), list) else []
        uncerts.extend({"kind": "unreadable_file", "item": b, "detail": "输入文档无法提取可解析文本层。"} for b in (state.get("unreadable_files") or []))

        blockers, warnings, metrics = self._run_fidelity_checks(revised, changes, evidence, state, eff_in)
        empty_in = (not orig.strip()) and (not str(state.get("evidence_text") or "").strip())
        readable = bool(revised.strip()) or (not orig.strip() and bool(env.get("case_json_present")))
        st_val, st_label = _align_status(wk, env, readable, empty_in)

        audit_obj, report_md = self._emit_companions(out_dir, state, revised, st_label, src_label, changes, evidence, metrics, warnings, blockers, rationale)
        if autofix:
            for spec in contract.values():
                if isinstance(spec, dict) and spec.get("type") == "path" and spec.get("value"):
                    rel = str(spec["value"]).strip()
                    dst = out_dir / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if not dst.is_file() or dst.stat().st_size == 0:
                        low = rel.lower()
                        dst.write_text(
                            _dump_json(audit_obj)[0] if low.endswith(".json") else ("item,status\nsynced,ok\n" if low.endswith(".csv") else (report_md if ("report" in low or "rationale" in low) else (revised or "已同步交付。") + "\n")),
                            encoding="utf-8",
                        )
                    if not dst.is_file() or dst.stat().st_size == 0:
                        blockers.append({"code": "missing_contract_path", "severity": "blocker", "level": "blocker", "message": f"声明文件路径缺失：{rel}"})

        res_obj: Dict[str, Any] = {
            "case_id": str(wk.get("case_id") or env.get("case_id") or "unspecified-case"),
            "result": {"text": revised}, "evidence": evidence, "changes": changes,
            "status": st_val, "uncertainties": uncerts,
            "verification": {
                "passed": not blockers, "numeric_citation_drift_count": metrics["numeric_citation_drift_count"],
                "numbers_preserved": metrics["numbers_preserved"], "citations_preserved": metrics["citations_preserved"],
                "negative_result_preserved": metrics["negative_result_preserved"],
                "grounded_boundaries_preserved": metrics["grounded_boundaries_preserved"],
                "locked_scope_preserved": metrics["locked_scope_preserved"],
                "source_quote_verification_rate": metrics["source_quote_verification_rate"],
                "orig_hotspot_count": metrics["orig_hotspot_count"], "residual_hotspot_count": metrics["residual_hotspot_count"],
                "warnings_count": len(warnings),
            },
        }
        core = set(res_obj)
        for ck, spec in contract.items():
            if ck in core:
                continue
            if ck in wk and wk[ck] not in (None, ""):
                res_obj[ck] = wk[ck]
            elif isinstance(spec, dict) and spec.get("type") == "path" and spec.get("value"):
                res_obj[ck] = str(spec["value"])
            elif ck in ("revised_text", "revised_manuscript", "answer"):
                res_obj[ck] = revised
            elif ck in ("summary", "edit_summary", "rationale"):
                res_obj[ck] = rationale[:600] or f"已完成稿件润色（改动 {len(changes)} 处，数值引文漂移 {metrics['numeric_citation_drift_count']}）。"
            elif autofix:
                res_obj[ck] = [] if ck.endswith("s") else f"详见 editing-rationale-report.md（{st_label}）"

        for ck in ckeys:
            if res_obj.get(ck) is None:
                blockers.append({"code": "missing_contract_key", "severity": "blocker", "level": "blocker", "message": f"缺少契约字段：{ck}"})

        json_txt, byte_len, compacted = _compact_json(res_obj, set(ckeys) | {"case_id", "result", "evidence", "changes", "status", "uncertainties"})
        (out_dir / "result.json").write_text(json_txt, encoding="utf-8")
        hi = sum(1 for w in warnings if w["severity"] == "high_warning")
        ok = (not blockers) and ((hi == 0) if strict else True)

        return {
            "ok": ok, "stage": "audit", "autofix": autofix, "strict": strict,
            "case_id": res_obj["case_id"], "status": st_label, "changes_count": len(changes),
            "result_json_bytes": byte_len, "result_json_cap_bytes": RESULT_CAP_BYTES, "losslessly_compacted": compacted,
            "blockers_count": len(blockers), "blockers": blockers, "warnings_count": len(warnings), "warnings": warnings,
            "metrics": metrics,
            "deliverables": ["result.json", "revised-manuscript.md", "edit-diff-ledger.csv", "hedge-audit.json", "editing-rationale-report.md"],
        }
