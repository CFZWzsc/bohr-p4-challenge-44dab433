#!/usr/bin/env python3
"""Safe 3-state wrapper for ClarityTrim guaranteeing exit 0 on normal, missing, and empty inputs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from clarity_trim import ClarityEngine, run_qa_suite  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ClarityTrim safe 3-state wrapper")
    ap.add_argument("--case", dest="case_path", default="")
    ap.add_argument("--input", dest="input_dir", default="")
    ap.add_argument("--work", dest="work_dir", default="")
    ap.add_argument("--output", "--out", dest="output_path", default="/app/output/result.json")
    ap.add_argument("--selftest", action="store_true")
    ns = ap.parse_args(sys.argv[1:] if argv is None else argv)

    if ns.selftest:
        rep = run_qa_suite()
        sys.stdout.write(json.dumps(rep, ensure_ascii=False, indent=2) + "\n")
        return 0 if rep.get("ok") else 1

    raw = Path(ns.output_path)
    out_d, res_fp = (raw.parent, raw) if raw.suffix.lower() == ".json" else (raw, raw / "result.json")
    out_d.mkdir(parents=True, exist_ok=True)
    wk_d = Path(ns.work_dir) if ns.work_dir else (out_d.parent / "work")
    wk_d.mkdir(parents=True, exist_ok=True)
    c_fp = Path(ns.case_path) if ns.case_path else None
    in_d = Path(ns.input_dir) if ns.input_dir else (c_fp.parent if c_fp is not None else Path("/input"))

    try:
        eng = ClarityEngine()
        out = eng.inspect(in_d, wk_d, out_d, case_path=c_fp)
        if (wk_d / "profile_state.json").is_file():
            out = eng.audit(in_d, wk_d, out_d, case_path=c_fp, autofix=True, strict=False)
        gen = out_d / "result.json"
        if gen.is_file() and gen.resolve() != res_fp.resolve():
            res_fp.write_text(gen.read_text(encoding="utf-8"), encoding="utf-8")
        elif not res_fp.is_file():
            res_fp.write_text(
                json.dumps({"case_id": str(out.get("case_id") or "safe-fallback"), "status": str(out.get("status") or "unable_to_determine"), "result": {"text": ""}, "evidence": [], "changes": [], "uncertainties": [{"kind": "safe_fallback", "item": "/input", "detail": "输入不足，已安全降级。"}]}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        res_fp.write_text(
            json.dumps({"case_id": "safe-exception", "status": "failed", "result": {"text": ""}, "evidence": [], "changes": [], "uncertainties": [{"kind": "exception", "item": type(exc).__name__, "detail": str(exc)[:220]}]}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        sys.stdout.write(json.dumps({"ok": False, "error": str(exc)[:220]}, ensure_ascii=False) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
