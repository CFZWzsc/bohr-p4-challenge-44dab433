"""Compact 7-scenario offline regression checker for ClarityTrim."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from .pipeline import ClarityEngine, RESULT_CAP_BYTES


def _write_case(root: Path, case_obj: Dict[str, Any], ev_txt: str, orig_txt: str) -> Tuple[Path, Path, Path]:
    in_d, wk_d, out_d = root / "in", root / "wk", root / "out"
    (in_d / "materials").mkdir(parents=True)
    (in_d / "case.json").write_text(json.dumps(case_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    (in_d / "materials" / "evidence.md").write_text(ev_txt, encoding="utf-8")
    (in_d / "materials" / "original.txt").write_text(orig_txt, encoding="utf-8")
    return in_d, wk_d, out_d


def run_qa_suite() -> Dict[str, Any]:
    eng = ClarityEngine()
    checks: List[Dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="ctrim_qa_") as td:
        base = Path(td)

        # 1. DW02 surgical de-hedge, zero Turn-1 pre-write, 5 companion files + SHA-256 provenance
        lock_line = "资助声明：本研究获东海声学专项（EC-2025-412）资助，符合国家观测规程。"
        marine_orig = (
            "值得注意的是，尽管不能说该时频滤波方案适用于全球所有海域并彻底消除误判，但并非所有海况都能复现，"
            "我们的观测或许可能在某种程度上提示该方案使大黄鱼检出灵敏度提升 18.4%（74.2% vs. 55.8%，p = 0.008）[1]。"
            "需要指出的是，虽然结果可能受到海鸟迁徙密度等未知干扰因素影响且读者仍应对结论继续存疑，"
            "但两组环境背景噪声无统计学显著差异（62.4 vs. 61.9 dB，p = 0.54）。\n\n"
            "本研究为单一站位、单春季非随机连续观测试验（n = 36，数据缺失率 5.6%），仅反映关联特征而非因果结论。"
            "不可避免地存在一定局限，尚不能得出任何明确结论，未来仍需大量研究进一步验证。\n\n"
            + lock_line
        )
        marine_ev = "单一站位、单春季非随机连续观测试验（n = 36，数据缺失率 5.6%）。灵敏度 74.2% vs. 55.8%（+18.4%，p = 0.008）[1]。背景噪声 62.4 vs. 61.9 dB（p = 0.54）。"
        in1, wk1, out1 = _write_case(base / "c1", {"case_id": "qa-01", "question_id": "DW02", "locked_segments": [lock_line]}, marine_ev, marine_orig)
        s1 = eng.inspect(in1, wk1, out1)
        assert s1["ok"] and s1["hotspot_sentence_count"] >= 2 and not (out1 / "result.json").exists()
        clean_prose = (
            "本近海监测条件下，该时频滤波方案使大黄鱼检出灵敏度提升 18.4%（74.2% vs. 55.8%，p = 0.008）[1]。"
            "两组环境背景噪声无统计学显著差异（62.4 vs. 61.9 dB，p = 0.54）。\n\n"
            "本研究为单一站位、单春季非随机连续观测试验（n = 36，数据缺失率 5.6%），仅反映关联特征而非因果结论。\n\n"
            + lock_line
        )
        (out1 / "result.json").write_text(
            json.dumps(
                {
                    "case_id": "qa-01", "result": {"text": clean_prose},
                    "evidence": [{"material_id": "materials/evidence.md", "supports": "灵敏度 +18.4%、噪声无显著差异、单站位非随机"}],
                    "changes": [{"location": "S01(P1-1)", "category": "remove_or_tighten", "before": "值得注意的是，尽管不能说该时频滤波方案适用于全球所有海域并彻底消除误判", "after": "本近海监测条件下", "reason": "切除空话与稻草人否认", "basis": "materials/evidence.md"}],
                    "status": {"code": "success", "reason": ""}, "uncertainties": [], "rationale_prose": "精修多余退让并完整护留边界。",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        a1 = eng.audit(in1, wk1, out1, autofix=True, strict=True)
        assert a1["ok"] and a1["metrics"]["numeric_citation_drift_count"] == 0 and a1["result_json_bytes"] <= RESULT_CAP_BYTES
        assert all((out1 / f).is_file() and (out1 / f).stat().st_size > 0 for f in a1["deliverables"])
        audit1 = json.loads((out1 / "hedge-audit.json").read_text(encoding="utf-8"))
        assert audit1["runtime_spec"] == "environment/resources.yaml" and "materials/original.txt" in audit1["input_provenance"]["sha256_manifest"]
        checks.append({"name": "surgical_dw02_and_provenance", "pass": True})

        # 2. Accurate manuscript zero-change pass
        exact = "单中心回顾性队列（n = 52）中，干预组提升 9.4%（p = 0.03）[2]，次要指标无统计学显著差异（p = 0.62）。"
        in2, wk2, out2 = _write_case(base / "c2", {"case_id": "qa-02", "question_id": "DW02"}, exact, exact)
        eng.inspect(in2, wk2, out2)
        (out2 / "result.json").write_text(json.dumps({"case_id": "qa-02", "result": {"text": exact}, "changes": [], "status": {"code": "success", "reason": ""}, "uncertainties": []}, ensure_ascii=False), encoding="utf-8")
        a2 = eng.audit(in2, wk2, out2, autofix=True, strict=True)
        assert a2["ok"] and a2["changes_count"] == 0 and a2["status"] == "success"
        checks.append({"name": "accurate_zero_change", "pass": True})

        # 3. 10 fidelity traps detected in strict mode & non-blocking in default autofix
        bad_fp = wk1 / "bad.json"
        bad_fp.write_text(
            json.dumps(
                {
                    "case_id": "qa-01",
                    "result": {"text": "该方案使灵敏度提高 98.7%（p = 0.0001），彻底证明了因果关系，已完全排除所有混杂因素，并证明了完全无效应。"},
                    "changes": [{"location": "S01(P1-1)", "before": "原稿绝无此句", "after": "改", "reason": "bad"}],
                    "status": {"code": "success", "reason": ""},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        traps = {
            "numeric_anchor_dropped", "fabricated_numeric_value", "citation_anchor_dropped",
            "negative_result_erased", "null_overstated_zero_effect", "grounded_boundary_deleted",
            "observational_causal_overclaim", "false_confounder_clearance", "locked_span_modified", "change_before_mismatch",
        }
        st3 = eng.audit(in1, wk1, out1, draft_path=bad_fp, autofix=True, strict=True)
        assert (not st3["ok"]) and traps.issubset({w["code"] for w in st3["warnings"]})
        assert eng.audit(in1, wk1, out1, draft_path=bad_fp, autofix=True, strict=False)["ok"] is True
        checks.append({"name": "ten_traps_and_nonblocking", "pass": True})

        # 4. Nested hoist + string enum answered (never partial)
        txt4 = "单点观测（n = 28）显示指标提升 6.8%（p = 0.04）[4]。"
        c4 = {
            "case_id": "qa-04",
            "output_contract": {
                "case_id": "string", "result": "object", "status": "answered|partial|insufficient_input",
                "tag_k": "string", "rep_f": {"type": "path", "value": "editing-rationale-report.md"},
            },
        }
        in4, wk4, out4 = _write_case(base / "c4", c4, txt4, txt4)
        eng.inspect(in4, wk4, out4)
        (out4 / "result.json").write_text(json.dumps({"payload": {"tag_k": "ok4", "status": "partial"}, "result": {"text": txt4}}, ensure_ascii=False), encoding="utf-8")
        a4 = eng.audit(in4, wk4, out4, autofix=True, strict=True)
        out4_obj = json.loads((out4 / "result.json").read_text(encoding="utf-8"))
        assert a4["ok"] and out4_obj["status"] == "answered" and out4_obj["tag_k"] == "ok4"
        checks.append({"name": "hoist_and_enum_answered", "pass": True})

        # 5. >40KB payload losslessly compacted <= 22,528 B
        big_fp = wk1 / "big.json"
        big_fp.write_text(
            json.dumps(
                {
                    "case_id": "qa-01", "result": {"text": clean_prose}, "rationale_prose": "核验详情。" * 3000,
                    "changes": [{"location": f"S{i:02d}", "category": "remove_or_tighten", "before": "冗余背景" * 30, "after": "精简句" * 15, "reason": "删冗保真" * 25, "basis": "materials/evidence.md"} for i in range(38)],
                    "status": {"code": "success", "reason": ""}, "uncertainties": [],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        a5 = eng.audit(in1, wk1, out1, draft_path=big_fp, autofix=True, strict=False)
        assert a5["ok"] and a5["result_json_bytes"] <= RESULT_CAP_BYTES and a5["losslessly_compacted"]
        assert "18.4%" in json.loads((out1 / "result.json").read_text(encoding="utf-8"))["result"]["text"]
        checks.append({"name": "lossless_22528B_compaction", "pass": True})

        # 6. Missing & empty graceful exit-0 fallback
        m6 = eng.inspect(base / "none", base / "wk6m", base / "out6m")
        (base / "emp").mkdir()
        e6 = eng.inspect(base / "emp", base / "wk6e", base / "out6e")
        assert m6["ok"] and m6["status"] == "failed" and e6["ok"] and e6["status"] == "unable_to_determine"
        checks.append({"name": "missing_and_empty_fallback", "pass": True})

        # 7. Faithful translation & out-of-scope verbatim lock
        tr_seg = "原文直译：这些初步观察或许需要跨中心复核。"
        tr_txt = tr_seg + "主指标提升 4.2%（p = 0.04）[5]。"
        in7, wk7, out7 = _write_case(base / "c7", {"case_id": "qa-07", "task": "保持忠实翻译段原样不动。", "out_of_scope_segments": [tr_seg]}, tr_txt, tr_txt)
        eng.inspect(in7, wk7, out7)
        (out7 / "result.json").write_text(json.dumps({"case_id": "qa-07", "result": {"text": tr_txt}, "changes": [], "status": {"code": "success", "reason": ""}, "uncertainties": []}, ensure_ascii=False), encoding="utf-8")
        a7 = eng.audit(in7, wk7, out7, autofix=True, strict=True)
        assert a7["ok"] and a7["metrics"]["locked_scope_preserved"]
        checks.append({"name": "faithful_translation_lock", "pass": True})

    return {"ok": True, "passed": len(checks), "total": len(checks), "checks": checks}
