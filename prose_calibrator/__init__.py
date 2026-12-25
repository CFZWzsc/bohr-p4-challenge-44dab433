"""ProseCalibrator: clean-room scientific manuscript de-hedging & fidelity calibration engine."""

from __future__ import annotations

ENGINE_NAME = "ProseCalibrator"
ENGINE_VERSION = "2.0.0"

from .boundary_guard import evaluate_fidelity
from .clause_scanner import scan_workspace
from .contract_publisher import publish_and_audit
from .selftest_suite import run_offline_selftest

__all__ = [
    "ENGINE_NAME",
    "ENGINE_VERSION",
    "evaluate_fidelity",
    "publish_and_audit",
    "run_offline_selftest",
    "scan_workspace",
]
