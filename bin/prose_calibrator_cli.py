#!/usr/bin/env python3
"""Command-line interface for ProseCalibrator (scan / audit / selftest / auto)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

PKG_ROOT = Path(__file__).resolve().parents[1]
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from prose_calibrator import (  # noqa: E402
    ENGINE_NAME,
    ENGINE_VERSION,
    publish_and_audit,
    run_offline_selftest,
    scan_workspace,
)


def _print_json(data: dict) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=f"{ENGINE_NAME} CLI v{ENGINE_VERSION}")
    parser.add_argument("command", nargs="?", choices=["scan", "audit", "selftest", "auto"], default="auto")
    parser.add_argument("--input", dest="input_dir", default="/input")
    parser.add_argument("--case", dest="case_path", default="")
    parser.add_argument("--work", dest="work_dir", default="")
    parser.add_argument("--out", "--output", dest="out_dir", default="/app/output")
    parser.add_argument("--draft", dest="draft_path", default="")
    parser.add_argument("--autofix", action="store_true", help="Hoist contract keys, map status enum, sync deliverables & compact <=22528B")
    parser.add_argument("--strict", action="store_true", help="Treat high-severity fidelity warnings as non-zero exit (offline QA mode)")
    parser.add_argument("--selftest", action="store_true", help="Run built-in offline verification suite")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv if argv is not None else sys.argv[1:])

    if args.selftest or args.command == "selftest":
        report = run_offline_selftest()
        _print_json(report)
        return 0 if report.get("ok") else 1

    in_dir = Path(args.input_dir)
    case_fp = Path(args.case_path) if args.case_path else None
    out_raw = Path(args.out_dir)
    out_dir = out_raw.parent if out_raw.suffix.lower() == ".json" else out_raw
    work_dir = Path(args.work_dir) if args.work_dir else (out_dir.parent / "work")
    draft_fp = Path(args.draft_path) if args.draft_path else None

    match args.command:
        case "scan":
            res = scan_workspace(in_dir, work_dir, out_dir, case_path=case_fp)
            _print_json(res)
            return 0
        case "audit":
            res = publish_and_audit(
                in_dir,
                work_dir,
                out_dir,
                case_path=case_fp,
                draft_path=draft_fp,
                autofix=(args.autofix or True),
                strict=args.strict,
            )
            _print_json(res)
            return 0 if res.get("ok") else 1
        case _:
            scan_res = scan_workspace(in_dir, work_dir, out_dir, case_path=case_fp)
            if (work_dir / "calibration_index.json").is_file():
                res = publish_and_audit(
                    in_dir,
                    work_dir,
                    out_dir,
                    case_path=case_fp,
                    draft_path=draft_fp,
                    autofix=True,
                    strict=args.strict,
                )
                _print_json(res)
                return 0 if res.get("ok") else 1
            _print_json(scan_res)
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
