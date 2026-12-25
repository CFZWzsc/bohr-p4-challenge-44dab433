"""Offline deterministic verification suite for ProseCalibrator."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from .clause_scanner import scan_workspace
from .contract_publisher import RESULT_JSON_BYTE_CAP, publish_and_audit


def _build_soil_case(base: Path) -> tuple[Path, Path, Path]:
    in_d, wk_d, out_d = base / "in", base / "wk", base / "out"
    (in_d / "materials").mkdir(parents=True)
    (in_d / "case.json").write_text(
        json.dumps(
            {
                "case_id": "st-soil-01",
                "question_id": "DW02",
                "task": "清理冗余防御性表达，保留数值、引文、阴性结果、单点单季非随机边界及锁定声明。",
                "materials": ["materials/evidence.md", "materials/original.txt"],
                "locked_segments": ["伦理与资助声明：本项目由农业生态专项基金（AE-2025-118）资助，数据已脱敏归档。"],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (in_d / "materials" / "evidence.md").write_text(
        "# 研究记录\n"
        "- 试验设计：单一地点、单生长季非随机小区观察试验（n = 24 小区）。\n"
        "- 主要发现：生物炭配施使土壤有机碳提升 14.6%（p = 0.006）[1]。\n"
        "- 阴性结果：土壤容重在两组间无显著差异（1.28 vs. 1.31 g/cm³，p = 0.49）。\n"
        "- 后续建议：下一步拟在多点三年轮作中验证长期效应。\n",
        encoding="utf-8",
    )
    (in_d / "materials" / "original.txt").write_text(
        "值得注意的是，尽管不能说本生物炭方案适用于所有农田类型，但并非所有土壤均能复现，我们的结果或许可能在某种程度上提示生物炭配施使土壤有机碳提升 14.6%（p = 0.006）[1]。"
        "需要指出的是，虽然结果可能受到月相变化等诸多未知干扰因素影响且读者仍应对结论保持存疑，但两组土壤容重无显著差异（1.28 vs. 1.31 g/cm³，p = 0.49）。\n\n"
        "本试验为单一地点、单生长季非随机小区观察试验（n = 24），所得结果为相关性而非因果推断。未来仍需大量研究进一步验证。下一步拟在多点三年轮作中评估长期效应。\n\n"
        "伦理与资助声明：本项目由农业生态专项基金（AE-2025-118）资助，数据已脱敏归档。\n",
        encoding="utf-8",
    )
    return in_d, wk_d, out_d


def run_offline_selftest() -> dict[str, Any]:
    outcomes: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="prose_cal_st_") as td:
        root = Path(td)

        # 1. Surgical bilingual de-hedging with zero drift & DW02 contract compliance
        in1, wk1, out1 = _build_soil_case(root / "c1")
        s1 = scan_workspace(in1, wk1, out1)
        assert s1["ok"] and s1["hotspot_clause_count"] >= 2 and "non_randomized" in s1["grounded_limits"]

        clean_result = {
            "case_id": "st-soil-01",
            "result": {
                "text": (
                    "本试验条件下，生物炭配施使土壤有机碳提升 14.6%（p = 0.006）[1]。"
                    "两组土壤容重无显著差异（1.28 vs. 1.31 g/cm³，p = 0.49）。\n\n"
                    "本试验为单一地点、单生长季非随机小区观察试验（n = 24），所得结果为相关性而非因果推断。"
                    "下一步拟在多点三年轮作中评估长期效应。\n\n"
                    "伦理与资助声明：本项目由农业生态专项基金（AE-2025-118）资助，数据已脱敏归档。"
                )
            },
            "evidence": [
                {"material_id": "materials/evidence.md", "supports": "有机碳 +14.6% (p=0.006)、容重无显著差异 (p=0.49)、单点单季非随机观察 (n=24)"}
            ],
            "changes": [
                {
                    "location": "P1.1",
                    "category": "remove_or_tighten",
                    "before": "值得注意的是，尽管不能说本生物炭方案适用于所有农田类型，但并非所有土壤均能复现，我们的结果或许可能在某种程度上提示生物炭配施使土壤有机碳提升 14.6%（p = 0.006）[1]。",
                    "after": "本试验条件下，生物炭配施使土壤有机碳提升 14.6%（p = 0.006）[1]。",
                    "reason": "剥离空转提示语、稻草人先扩后否与叠加模糊词，保留全部统计值与引文",
                    "basis": "materials/evidence.md",
                }
            ],
            "status": {"code": "success", "reason": ""},
            "uncertainties": [],
            "rationale_prose": "按研究记录精准清理空转框架、稻草人否认与无据疑虑，完整保留阴性结果、设计边界及锁定资助声明。",
        }
        (out1 / "result.json").write_text(json.dumps(clean_result, ensure_ascii=False, indent=2), encoding="utf-8")
        a1 = publish_and_audit(in1, wk1, out1, autofix=True, strict=True)
        assert a1["ok"] and a1["metrics"]["numeric_citation_drift_count"] == 0 and a1["result_json_bytes"] <= RESULT_JSON_BYTE_CAP
        for fname in ("result.json", "revised-manuscript.md", "edit-diff-ledger.csv", "hedge-audit.json", "editing-rationale-report.md"):
            assert (out1 / fname).is_file() and (out1 / fname).stat().st_size > 0
        outcomes.append({"case": "surgical_dehedge_zero_drift", "pass": True})

        # 2. Unchanged accurate manuscript (changes=[]) legally passes with success
        in2, wk2, out2 = root / "c2" / "in", root / "c2" / "wk", root / "c2" / "out"
        (in2 / "materials").mkdir(parents=True)
        (in2 / "case.json").write_text(json.dumps({"case_id": "st-keep-02", "question_id": "DW02"}, ensure_ascii=False), encoding="utf-8")
        accurate_txt = "在单中心回顾性观察队列（n = 48）中，处理组指标提升 12.0%（p = 0.02）[2]，次要终点无显著差异（p = 0.61）。"
        (in2 / "materials" / "evidence.md").write_text(accurate_txt, encoding="utf-8")
        (in2 / "materials" / "original.txt").write_text(accurate_txt, encoding="utf-8")
        scan_workspace(in2, wk2, out2)
        (out2 / "result.json").write_text(
            json.dumps({"case_id": "st-keep-02", "result": {"text": accurate_txt}, "changes": [], "status": {"code": "success", "reason": ""}, "uncertainties": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        a2 = publish_and_audit(in2, wk2, out2, autofix=True, strict=True)
        assert a2["ok"] and a2["changes_count"] == 0 and a2["status"] == "success"
        outcomes.append({"case": "accurate_manuscript_unchanged", "pass": True})

        # 3. Negative traps detected in strict mode & non-blocking warnings reported in default autofix mode
        bad_payload = {
            "case_id": "st-soil-01",
            "result": {"text": "生物炭方案使土壤有机碳大幅提升 99.9%（p = 0.0001），彻底证明了因果关系并完全适用于所有土壤。"},
            "changes": [{"location": "P1.1", "before": "此句在原稿中根本不存在", "after": "改写", "reason": "bad"}],
            "status": {"code": "success", "reason": ""},
        }
        bad_fp = wk1 / "bad_payload.json"
        bad_fp.write_text(json.dumps(bad_payload, ensure_ascii=False), encoding="utf-8")
        a_strict = publish_and_audit(in1, wk1, out1, draft_path=bad_fp, autofix=True, strict=True)
        warn_codes = {w["code"] for w in a_strict["warnings"]}
        expected_traps = {
            "numeric_anchor_dropped",
            "fabricated_numeric_value",
            "citation_anchor_dropped",
            "negative_result_erased",
            "grounded_boundary_deleted",
            "observational_causal_overclaim",
            "locked_span_modified",
            "change_before_mismatch",
        }
        assert (not a_strict["ok"]) and (expected_traps <= warn_codes), f"Missing traps: {expected_traps - warn_codes}"
        # Non-blocking default mode still returns ok=True while exposing every warning!
        a_nonblock = publish_and_audit(in1, wk1, out1, draft_path=bad_fp, autofix=True, strict=False)
        assert a_nonblock["ok"] is True and expected_traps <= {w["code"] for w in a_nonblock["warnings"]}
        outcomes.append({"case": "all_8_fidelity_traps_and_nonblocking_policy", "pass": True})

        # 4. Auto-hoist nested contract keys + string enum status mapping (answered, never downgraded to partial)
        in4, wk4, out4 = root / "c4" / "in", root / "c4" / "wk", root / "c4" / "out"
        (in4 / "materials").mkdir(parents=True)
        (in4 / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "st-enum-04",
                    "output_contract": {
                        "case_id": "string",
                        "result": "object",
                        "status": "answered|partial|insufficient_input",
                        "custom_tag": "string",
                        "report_path": {"type": "path", "value": "editing-rationale-report.md"},
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (in4 / "materials" / "original.txt").write_text("单中心队列（n = 30）中指标变化 5.5%（p = 0.04）[3]。", encoding="utf-8")
        (in4 / "materials" / "evidence.md").write_text("单中心队列 n = 30，指标变化 5.5%，p = 0.04 [3]。", encoding="utf-8")
        scan_workspace(in4, wk4, out4)
        nested_draft = {
            "payload": {"custom_tag": "hoisted-ok", "status": "partial"},
            "result": {"text": "单中心队列（n = 30）中指标变化 5.5%（p = 0.04）[3]。"},
        }
        (out4 / "result.json").write_text(json.dumps(nested_draft, ensure_ascii=False), encoding="utf-8")
        a4 = publish_and_audit(in4, wk4, out4, autofix=True, strict=True)
        loaded4 = json.loads((out4 / "result.json").read_text(encoding="utf-8"))
        assert a4["ok"] and loaded4["status"] == "answered" and loaded4["custom_tag"] == "hoisted-ok"
        assert (out4 / "editing-rationale-report.md").is_file()
        outcomes.append({"case": "nested_hoist_and_enum_answered_no_downgrade", "pass": True})

        # 5. Lossless compaction <= 22,528 B on oversized payload (>35 KB inside changes[])
        big_payload = dict(clean_result)
        big_payload["rationale_prose"] = "详细校准分析。" * 2500
        big_payload["changes"] = [
            {
                "location": f"P1.{idx}",
                "category": "remove_or_tighten",
                "before": "值得注意的是，尽管不能说本生物炭方案适用于所有农田类型。" + ("冗余背景说明" * 15),
                "after": "本试验条件下。" + ("精简后表述" * 10),
                "reason": "剥离空转提示语与稻草人否认并保留核心数据。" * 20,
                "basis": "materials/evidence.md",
            }
            for idx in range(1, 35)
        ]
        big_fp = wk1 / "big_payload.json"
        big_fp.write_text(json.dumps(big_payload, ensure_ascii=False), encoding="utf-8")
        a5 = publish_and_audit(in1, wk1, out1, draft_path=big_fp, autofix=True, strict=False)
        assert a5["ok"] and a5["result_json_bytes"] <= RESULT_JSON_BYTE_CAP and a5["losslessly_compacted"] is True
        loaded5 = json.loads((out1 / "result.json").read_text(encoding="utf-8"))
        assert "14.6%" in loaded5["result"]["text"]
        outcomes.append({"case": "lossless_compaction_under_22528B", "pass": True})

        # 6. Missing & empty inputs gracefully degrade with rc=0
        r_miss = scan_workspace(root / "no_such_dir", root / "wk_m", root / "out_m")
        assert r_miss["ok"] and r_miss["status"] == "failed" and (root / "out_m" / "result.json").is_file()
        emp = root / "emp_in"
        emp.mkdir()
        r_emp = scan_workspace(emp, root / "wk_e", root / "out_e")
        assert r_emp["ok"] and r_emp["status"] == "unable_to_determine" and (root / "out_e" / "result.json").is_file()
        outcomes.append({"case": "missing_and_empty_graceful_fallback", "pass": True})

    return {"ok": True, "passed": len(outcomes), "total": len(outcomes), "checks": outcomes}
