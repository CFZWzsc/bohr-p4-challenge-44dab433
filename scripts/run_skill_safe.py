#!/usr/bin/env python3
"""Safe 3-state wrapper for ProseCalibrator (normal / missing / empty exit-0 guarantee)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

PKG_ROOT = Path(__file__).resolve().parents[1]
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from prose_calibrator import publish_and_audit, run_offline_selftest, scan_workspace  # noqa: E402


def _parse_cli(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="ProseCalibrator safe wrapper")
    ap.add_argument("--case", dest="case_path", default="")
    ap.add_argument("--input", dest="input_dir", default="")
    ap.add_argument("--work", dest="work_dir", default="")
    ap.add_argument("--output", "--out", dest="output_target", default="/app/output/result.json")
    ap.add_argument("--selftest", action="store_true")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    ns = _parse_cli(argv if argv is not None else sys.argv[1:])
    if ns.selftest:
        rep = run_offline_selftest()
        sys.stdout.write(json.dumps(rep, ensure_ascii=False, indent=2) + "\n")
        return 0 if rep.get("ok") else 1

    target = Path(ns.output_target)
    if target.suffix.lower() == ".json":
        out_dir = target.parent
        result_file = target
    else:
        out_dir = target
        result_file = out_dir / "result.json"

    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path(ns.work_dir) if ns.work_dir else (out_dir.parent / "work")
    work_dir.mkdir(parents=True, exist_ok=True)

    case_fp = Path(ns.case_path) if ns.case_path else None
    if ns.input_dir:
        in_dir = Path(ns.input_dir)
    elif case_fp is not None:
        in_dir = case_fp.parent
    else:
        in_dir = Path("/input")

    try:
        scan_res = scan_workspace(in_dir, work_dir, out_dir, case_path=case_fp)
        if (work_dir / "calibration_index.json").is_file():
            audit_res = publish_and_audit(in_dir, work_dir, out_dir, case_path=case_fp, autofix=True, strict=False)
            payload = audit_res
        else:
            payload = scan_res

        generated = out_dir / "result.json"
        if generated.is_file() and generated.resolve() != result_file.resolve():
            result_file.write_text(generated.read_text(encoding="utf-8"), encoding="utf-8")
        elif not result_file.is_file():
            fallback = {
                "case_id": str(payload.get("case_id") or "smoke-fallback"),
                "status": str(payload.get("status") or "unable_to_determine"),
                "result": {"text": ""},
                "evidence": [],
                "changes": [],
                "uncertainties": [{"kind": "fallback", "item": str(in_dir), "detail": "未能生成完整修订正文，已安全降级。"}],
            }
            result_file.write_text(json.dumps(fallback, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        safe_obj = {
            "case_id": "error-fallback",
            "status": "failed",
            "result": {"text": ""},
            "evidence": [],
            "changes": [],
            "uncertainties": [{"kind": "runtime_exception", "item": type(exc).__name__, "detail": str(exc)[:240]}],
        }
        result_file.write_text(json.dumps(safe_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        sys.stdout.write(json.dumps({"ok": False, "error": str(exc)[:240]}, ensure_ascii=False) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
