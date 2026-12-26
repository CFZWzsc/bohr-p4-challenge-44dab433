"""ClarityTrim declarative scientific manuscript de-hedging engine."""

from __future__ import annotations

from .pipeline import ClarityEngine, RESULT_CAP_BYTES
from .qa_suite import run_qa_suite

APP_NAME = "ClarityTrim"
APP_VERSION = "2.1.0"

__all__ = ["APP_NAME", "APP_VERSION", "RESULT_CAP_BYTES", "ClarityEngine", "run_qa_suite"]
