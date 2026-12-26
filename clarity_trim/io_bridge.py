"""Offline document bridge, SHA-256 provenance manifest, and case contract reader."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import logging
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import namedtuple
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .catalog import LexiconCatalog, pick_key

for _name in ("pypdf", "pypdf._reader", "pypdf._page", "pdfminer", "fitz"):
    logging.getLogger(_name).setLevel(logging.CRITICAL)

PLAIN_EXTS = frozenset({".txt", ".md", ".tex", ".json", ".yaml", ".yml", ".csv", ".tsv"})
LOCK_FIELDS = ("locked_segments", "locked_paragraphs", "preserve_verbatim", "locked_sections", "out_of_scope_segments")
MANUSCRIPT_TOKENS = ("original", "manuscript", "draft", "discussion", "article", "paper")
EVIDENCE_TOKENS = ("evidence", "record", "protocol", "result", "data", "fact", "note", "source")

CorpusPayload = namedtuple(
    "CorpusPayload",
    "missing dir_ok envelope input_files sha_map unreadable manuscript_file manuscript_text evidence_files evidence_text task_text",
)


def decode_utf_fallback(raw: bytes) -> str:
    for codec in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(codec)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", errors="replace")


def read_text_path(fp: Path) -> str:
    return decode_utf_fallback(fp.read_bytes())


def sha256_hex(fp: Path) -> str:
    h = hashlib.sha256()
    with fp.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_docx_lib(fp: Path) -> Tuple[str, str]:
    try:
        import docx  # type: ignore

        text = "\n\n".join(p.text.strip() for p in docx.Document(str(fp)).paragraphs if p.text and p.text.strip())
        return (text, "python_docx") if text else ("", "")
    except ImportError:
        return "", ""
    except Exception:  # noqa: BLE001
        return "", ""


def _read_docx_stdlib(fp: Path) -> Tuple[str, str]:
    try:
        with zipfile.ZipFile(fp, "r") as zf:
            tree = ET.fromstring(zf.read("word/document.xml"))
        lines = [
            "".join(x.text or "" for x in p.iter() if x.tag.endswith("}t") or x.tag == "t").strip()
            for p in tree.iter()
            if p.tag.endswith("}p") or p.tag == "p"
        ]
        joined = "\n\n".join(filter(None, lines))
        return (joined, "stdlib_zip_xml") if joined else ("", "")
    except Exception:  # noqa: BLE001
        return "", ""


def _read_pdf_fitz(fp: Path) -> Tuple[str, str]:
    try:
        import fitz  # type: ignore

        with contextlib.redirect_stderr(io.StringIO()):
            if hasattr(fitz, "TOOLS") and hasattr(fitz.TOOLS, "mupdf_display_errors"):
                fitz.TOOLS.mupdf_display_errors(False)
            with fitz.open(str(fp)) as pdf:
                joined = "\n\n".join(filter(None, ((pg.get_text("text") or "").strip() for pg in pdf)))
        return (joined, "pymupdf") if joined else ("", "")
    except ImportError:
        return "", ""
    except Exception:  # noqa: BLE001
        return "", ""


def _read_pdf_pypdf(fp: Path) -> Tuple[str, str]:
    try:
        from pypdf import PdfReader  # type: ignore

        with contextlib.redirect_stderr(io.StringIO()):
            joined = "\n\n".join(filter(None, ((pg.extract_text() or "").strip() for pg in PdfReader(str(fp), strict=False).pages)))
        return (joined, "pypdf") if joined else ("", "")
    except ImportError:
        return "", ""
    except Exception:  # noqa: BLE001
        return "", ""


def _read_pdf_bin(fp: Path) -> Tuple[str, str]:
    exe = shutil.which("pdftotext")
    if not exe:
        return "", ""
    try:
        run = subprocess.run([exe, str(fp), "-"], capture_output=True, timeout=15, check=False)
        return (run.stdout.decode("utf-8", errors="replace"), "pdftotext") if run.returncode == 0 and run.stdout.strip() else ("", "")
    except Exception:  # noqa: BLE001
        return "", ""


def _read_pdf_flate(fp: Path) -> Tuple[str, str]:
    try:
        blob = fp.read_bytes()
        if not blob.startswith(b"%PDF"):
            return "", ""
        frags: List[str] = []
        for sm in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", blob, flags=re.S):
            buf = sm.group(1)
            with contextlib.suppress(Exception):
                buf = zlib.decompress(buf)
            frags.extend(m.group(1).decode("latin-1", errors="ignore") for m in re.finditer(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj", buf))
        joined = "\n".join(frags).strip()
        return (joined, "stdlib_flate") if joined else ("", "")
    except Exception:  # noqa: BLE001
        return "", ""


READER_TABLE: Dict[str, Tuple[str, Tuple[Callable[[Path], Tuple[str, str]], ...]]] = {
    ".docx": ("unreadable_docx", (_read_docx_lib, _read_docx_stdlib)),
    ".pdf": ("unreadable_pdf", (_read_pdf_fitz, _read_pdf_pypdf, _read_pdf_bin, _read_pdf_flate)),
}


def extract_document(fp: Path) -> Tuple[str, str]:
    suf = fp.suffix.lower()
    if suf in PLAIN_EXTS:
        return read_text_path(fp), suf.lstrip(".")
    if suf == ".pdf" and fp.stat().st_size == 0:
        return "", "empty_pdf"
    entry = READER_TABLE.get(suf)
    if entry is None:
        return "", "unsupported_ext"
    fail_tag, handlers = entry
    for fn in handlers:
        txt, tag = fn(fp)
        if txt:
            return txt, tag
    return "", fail_tag


def detect_status_mode(contract: Dict[str, Any]) -> Tuple[str, List[str]]:
    val = contract.get("status")
    if isinstance(val, list):
        items = [str(x).strip() for x in val if str(x).strip()]
        return ("string_enum", items) if items else ("string_free", [])
    if isinstance(val, dict):
        if isinstance(val.get("enum"), list) and val["enum"]:
            return "string_enum", [str(x).strip() for x in val["enum"] if str(x).strip()]
        return ("string_free", []) if str(val.get("type") or "").lower() == "string" else ("dw02_object", [])
    if isinstance(val, str):
        s = val.strip()
        if "|" in s:
            return "string_enum", [p.strip() for p in s.split("|") if p.strip()]
        return ("dw02_object", []) if s.lower() in ("object", "dict", "dw02") else ("string_free", [])
    return "dw02_object", []


def parse_case_file(case_fp: Path) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    raw: Dict[str, Any] = {}
    if case_fp.is_file():
        with contextlib.suppress(Exception):
            obj = json.loads(read_text_path(case_fp))
            if isinstance(obj, dict) and obj:
                raw = obj
    if not raw:
        return {
            "case_id": "unspecified-case",
            "question_id": "DW02",
            "instruction": "",
            "case_json_present": False,
            "output_contract": {},
            "contract_keys": [],
            "status_style": "dw02_object",
            "allowed_statuses": [],
            "locked_spans": [],
            "has_lock_or_translation_rule": False,
        }, {}

    oc = raw.get("output_contract")
    contract = dict(oc) if isinstance(oc, dict) else ({str(k).strip(): "required" for k in oc if str(k).strip()} if isinstance(oc, list) else {})
    st_mode, st_vals = detect_status_mode(contract)
    locks: List[str] = []
    for lk in LOCK_FIELDS:
        lv = raw.get(lk)
        if isinstance(lv, list):
            locks.extend(str(x).strip() for x in lv if str(x).strip())
        elif isinstance(lv, str) and lv.strip():
            locks.append(lv.strip())

    env = {
        "case_id": str(pick_key(raw, ("case_id", "id"), "unspecified-case")),
        "question_id": str(raw.get("question_id") or "DW02"),
        "instruction": str(pick_key(raw, ("task", "task_instruction", "instruction"), "")),
        "case_json_present": True,
        "output_contract": contract,
        "contract_keys": list(contract.keys()),
        "status_style": st_mode,
        "allowed_statuses": st_vals,
        "locked_spans": locks,
        "has_lock_or_translation_rule": bool(locks),
    }
    return env, raw


def load_workspace_corpus(input_dir: Path, rules: LexiconCatalog, case_path: Optional[Path] = None) -> CorpusPayload:
    base = case_path.parent if (case_path is not None and case_path.is_file()) else input_dir
    cpath = case_path if case_path is not None else (base / "case.json")
    dir_ok = base.is_dir()
    files = sorted(p for p in base.rglob("*") if p.is_file()) if dir_ok else []
    env, raw = parse_case_file(cpath)

    inline_text = str(pick_key(raw, ("original_text", "manuscript", "draft"), "")).strip()
    extras = [p for p in files if p.name.lower() not in ("case.json", "task.md")]
    if (not dir_ok) or (not files) or (not env["case_json_present"] and not extras and not inline_text):
        return CorpusPayload(True, dir_ok, env, [], {}, [], "", "", [], "", "")

    sha_map: Dict[str, str] = {}
    ms_text, ms_file = inline_text, ("case.json:inline" if inline_text else "")
    ev_parts: List[str] = [str(raw["evidence_text"])] if raw.get("evidence_text") else []
    ev_files: List[str] = ["case.json:evidence_text"] if raw.get("evidence_text") else []
    aux: Dict[str, str] = {}
    task_md = ""
    unreadable: List[str] = []

    for fp in files:
        rel = fp.relative_to(base).as_posix()
        if any(seg.startswith(".") or seg == "__pycache__" for seg in Path(rel).parts):
            continue
        sha_map[rel] = sha256_hex(fp)
        if fp.name.lower() == "case.json":
            continue
        body, tag = extract_document(fp)
        if not body:
            if tag.startswith("unreadable") or tag == "empty_pdf":
                unreadable.append(rel)
            continue
        if fp.name.lower() == "task.md":
            task_md = body
            continue
        low = rel.lower()
        if any(t in low for t in MANUSCRIPT_TOKENS) and "evidence" not in low and not ms_text:
            ms_text, ms_file = body, rel
        elif any(t in low for t in EVIDENCE_TOKENS):
            ev_parts.append(f"=== {rel} ===\n{body}")
            ev_files.append(rel)
        else:
            aux[rel] = body

    if not ms_text and aux:
        best = max(aux, key=lambda k: len(aux[k]))
        ms_text, ms_file = aux.pop(best), best
    for rel, body in aux.items():
        ev_parts.append(f"=== {rel} ===\n{body}")
        ev_files.append(rel)

    ev_joined = "\n\n".join(ev_parts)
    if rules.rx["lock_signal"].search("\n".join((env["instruction"], task_md, ev_joined[:3000]))):
        env["has_lock_or_translation_rule"] = True

    return CorpusPayload(False, True, env, sorted(sha_map), sha_map, unreadable, ms_file, ms_text, ev_files, ev_joined, task_md)
