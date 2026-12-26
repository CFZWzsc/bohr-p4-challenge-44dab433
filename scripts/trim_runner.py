#!/usr/bin/env python3
"""CLI entrypoint for ClarityTrim (inspect / audit / selftest / auto)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from clarity_trim import APP_NAME, APP_VERSION, ClarityEngine, run_qa_suite  # noqa: E402


def _out(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=f"{APP_NAME} v{APP_VERSION}")
    ap.add_argument("action", nargs="?", choices=("inspect", "audit", "selftest", "auto"), default="auto")
    ap.add_argument("--input", dest="input_dir", default="/input")
    ap.add_argument("--case", dest="case_path", default="")
    ap.add_argument("--work", dest="work_dir", default="")
    ap.add_argument("--out", "--output", dest="out_dir", default="/app/output")
    ap.add_argument("--draft", dest="draft_path", default="")
    ap.add_argument("--autofix", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ns = ap.parse_args(sys.argv[1:] if argv is None else argv)

    if ns.selftest or ns.action == "selftest":
        rep = run_qa_suite()
        _out(rep)
        return 0 if rep.get("ok") else 1

    eng = ClarityEngine()
    in_d = Path(ns.input_dir)
    c_fp = Path(ns.case_path) if ns.case_path else None
    o_raw = Path(ns.out_dir)
    o_d = o_raw.parent if o_raw.suffix.lower() == ".json" else o_raw
    w_d = Path(ns.work_dir) if ns.work_dir else (o_d.parent / "work")
    d_fp = Path(ns.draft_path) if ns.draft_path else None

    if ns.action == "inspect":
        _out(eng.inspect(in_d, w_d, o_d, case_path=c_fp))
        return 0
    if ns.action == "audit":
        res = eng.audit(in_d, w_d, o_d, case_path=c_fp, draft_path=d_fp, autofix=True, strict=ns.strict)
        _out(res)
        return 0 if res.get("ok") else 1

    insp = eng.inspect(in_d, w_d, o_d, case_path=c_fp)
    res = eng.audit(in_d, w_d, o_d, case_path=c_fp, draft_path=d_fp, autofix=True, strict=ns.strict) if (w_d / "profile_state.json").is_file() else insp
    _out(res)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
