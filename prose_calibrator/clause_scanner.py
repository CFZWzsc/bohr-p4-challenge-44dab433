"""Offline manuscript & evidence scanner with bilingual clause splitting and anchor freezing."""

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
from pathlib import Path
from typing import Any, Iterator

from .models import (
    CaseEnvelope,
    ClauseRecord,
    ContractStatusStyle,
    HedgePattern,
    HotspotHit,
    LimitationType,
)

for _noisy in ("pypdf", "pypdf._reader", "pypdf._page", "pdfminer", "fitz"):
    logging.getLogger(_noisy).setLevel(logging.CRITICAL)

LIMITATION_TABLE: tuple[tuple[LimitationType, str, re.Pattern[str]], ...] = (
    (
        LimitationType.NON_RANDOMIZED,
        "非随机/准实验设计",
        re.compile(r"(?:非随机|未随机|准实验|未进行随机分组|non-?randomi[sz]ed|quasi-?experimental)", re.I),
    ),
    (
        LimitationType.OBSERVATIONAL,
        "观察性/回顾性/横断面研究",
        re.compile(r"(?:观察(?:性|试验|研究)|观测(?:性|试验|研究)|横断面|回顾性|队列观察|observational|cross-?sectional|retrospective)", re.I),
    ),
    (
        LimitationType.SMALL_SAMPLE,
        "样本量有限/小样本",
        re.compile(r"(?:小样本|样本量(?:有限|偏小|较小)|样本数(?:有限|偏少)|small\s+sample|limited\s+sample|pilot\s+cohort)", re.I),
    ),
    (
        LimitationType.SINGLE_SITE,
        "单中心/单一地点范围",
        re.compile(r"(?:单中心|单点|单一地点|单一机构|单一地块|单一土壤|单一产地|single-?center|single-?site|single\s+cohort)", re.I),
    ),
    (
        LimitationType.ATTRITION_MISSING,
        "失访/脱落/缺失数据",
        re.compile(r"(?:失访|脱落|缺失(?:值|数据|率)|样点缺失|随访不全|attrition|loss\s+to\s+follow-?up|missing\s+data|dropout)", re.I),
    ),
    (
        LimitationType.SELF_REPORTED,
        "自报/主观问卷测量",
        re.compile(r"(?:自报|自我报告|问卷自填|主观报告|self-?report(?:ed)?)", re.I),
    ),
    (
        LimitationType.UNBLINDED,
        "未设盲/开放标签",
        re.compile(r"(?:未盲法|未设盲|开放标签|非盲|unblinded|open-?label)", re.I),
    ),
    (
        LimitationType.SHORT_HORIZON,
        "短期观察/单生长季周期",
        re.compile(r"(?:随访(?:期|时间)(?:较短|有限)|短期(?:试验|观察|循环)|单(?:个)?生长季|单季|short-?term|short\s+follow-?up|single\s+season)", re.I),
    ),
    (
        LimitationType.BENCH_OR_IN_VITRO,
        "体外/台架小试/未放大验证",
        re.compile(r"(?:体外|实验室规模|台架小试|小试|放大验证|in\s+vitro|bench-?scale|lab-?scale|scale-?up)", re.I),
    ),
    (
        LimitationType.REPORTED_CONFOUNDING,
        "已记录混杂因素/基线差异",
        re.compile(r"(?:混杂因素|协变量|基线差异|未测混杂|confound(?:er|ing)|baseline\s+imbalance)", re.I),
    ),
    (
        LimitationType.UNDERPOWERED,
        "检验效能有限/探索性分析",
        re.compile(r"(?:检验效能(?:不足|有限)|统计效能(?:不足|偏低)|探索性分析|underpowered|exploratory\s+analysis)", re.I),
    ),
)

LIMITATION_LABELS: dict[str, str] = {lt.value: zh for lt, zh, _ in LIMITATION_TABLE}

HOTSPOT_RULES: tuple[tuple[HedgePattern, re.Pattern[str]], ...] = (
    (
        HedgePattern.STRAWMAN_RETRACTION,
        re.compile(
            r"(?:"
            r"(?:适用于所有|覆盖全部|彻底解决|完全普适|放之四海).{0,50}(?:但并非|然而并非|并不能|不适用于所有|难以在所有)|"
            r"(?:虽然|尽管)(?:不|未)能(?:说|断言|宣称|认为)(?:适用于所有|完全解决|毫无例外)|"
            r"(?:universally\s+applicable|applicable\s+to\s+all|completely\s+solves?).{0,65}(?:however|nevertheless|not\s+in\s+all|cannot\s+be\s+generalized)"
            r")",
            re.I,
        ),
    ),
    (
        HedgePattern.STACKED_HEDGES,
        re.compile(
            r"(?:"
            r"(?:或许可能|可能或许|在一定程度上可能|似乎可能|或许在一定程度上|大概也许|某种程度上似乎|初步倾向于暗示|或许勉强提示)|"
            r"\b(?:may|might|could)\s+(?:perhaps|possibly|potentially|tentatively|conceivably)\b|"
            r"\b(?:seems?|appears?)\s+to\s+(?:tentatively|possibly|potentially|somewhat)\s+(?:suggest|indicate|imply)\b|"
            r"\b(?:somewhat|arguably|tentatively)\s+(?:may|might|could)\b"
            r")",
            re.I,
        ),
    ),
    (
        HedgePattern.HOLLOW_FRAMING,
        re.compile(
            r"(?:"
            r"(?:值得注意的是|需要指出的是|应当指出的是|必须强调的是|不可否认的是|毋庸置疑|显而易见的是|顺便一提|客观而言必须承认)|"
            r"\b(?:it\s+is\s+(?:important|worth|necessary|crucial)\s+to\s+(?:note|point\s+out|emphasize)\s+that)\b|"
            r"\b(?:it\s+should\s+be\s+noted\s+that|needless\s+to\s+say|as\s+is\s+well\s+known)\b"
            r")",
            re.I,
        ),
    ),
    (
        HedgePattern.UNGROUNDED_SKEPTICISM,
        re.compile(
            r"(?:"
            r"(?:需谨慎解读|应当谨慎看待|仍应对(?:上述)?(?:结果|结论|发现)(?:保持|继续)存疑|不可避免地存在一定局限|"
            r"仍存在诸多未知(?:干扰|混杂)?因素|尚不能得出(?:任何)?明确结论|未来仍需(?:大量|大规模|更多)研究(?:进一步)?验证)|"
            r"\b(?:should\s+be\s+interpreted\s+with\s+(?:extreme\s+)?caution|readers\s+should\s+remain\s+skeptical|"
            r"inevitably\s+(?:has|suffers\s+from)\s+(?:certain|some)\s+limitations|various\s+(?:unknown|unmeasured)\s+factors|"
            r"more\s+(?:large-?scale\s+)?(?:studies|research)\s+(?:are|is)\s+(?:urgently\s+)?(?:needed|warranted))\b"
            r")",
            re.I,
        ),
    ),
)

NULL_RESULT_RE = re.compile(
    r"(?:"
    r"无(?:统计学)?显著(?:性)?差异|差异(?:无|不具有)统计学意义|未达(?:到)?(?:统计学)?显著|"
    r"未见明显(?:改善|变化|差异)|未观察到(?:显著|明显)|阴性结果|未优于|并无显著变化|"
    r"\bno\s+(?:statistically\s+)?significant\s+(?:difference|effect|improvement|change|association)\b|"
    r"\bnot\s+statistically\s+significant\b|\bdid\s+not\s+(?:significantly\s+)?differ\b|"
    r"\bfailed\s+to\s+reach\s+(?:statistical\s+)?significance\b|\bnull\s+(?:result|effect|finding)\b|"
    r"\bp\s*[>=≥]\s*0?\.0[5-9]\d*|\bp\s*[>=≥]\s*0?\.[1-9]\d*"
    r")",
    re.I,
)

NUMERIC_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    r"(?:p|P|r|R|n|N|HR|OR|RR)\s*[=<>≤≥]\s*[-−+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?|"
    r"[-−+]?\d+(?:\.\d+)?\s*(?:%|°C|℃|K|mV|V|mA|A|cm-2|cm²|m²|g/cm³|mg/kg|mS|mg|μg|ug|kg|g|mL|μL|uL|L|mm|μm|um|nm|h|min|s|d|days?|weeks?|months?|years?|fold|×|x)|"
    r"[-−+]?\d+\.\d+(?:[eE][-+]?\d+)?|"
    r"\b\d{2,}\b"
    r")(?![A-Za-z0-9_])"
)

CITATION_TOKEN_RE = re.compile(
    r"(?:"
    r"\[\s*\d+(?:\s*[-–—,，]\s*\d+)*\s*\]|"
    r"\([A-Z][A-Za-z\-]+(?:\s+et\s+al\.)?(?:\s*(?:&|and)\s*[A-Z][A-Za-z\-]+)?,\s*(?:19|20)\d{2}[a-z]?(?:\s*;\s*[A-Z][A-Za-z\-]+[^()]{0,40})?\)|"
    r"（[\u4e00-\u9fff]{1,6}等[，,]\s*(?:19|20)\d{2}）|"
    r"\\cite[a-z]*\{[^}]+\}"
    r")"
)

LOCK_RULE_RE = re.compile(
    r"(?:锁定(?:范围|段落|文本|声明)|授权外(?:保留)?|原样保留|不得修改|禁止改动|忠实翻译|"
    r"do\s+not\s+(?:edit|modify|alter)|locked\s+(?:section|paragraph|text)|preserve\s+verbatim|faithful\s+translation)",
    re.I,
)

ABBREV_DOT_RE = re.compile(
    r"\b(et\s+al|Fig|Figs|Eq|Eqs|Ref|Refs|Tab|Table|Dr|Prof|No|vs|e\.g|i\.e|ca|approx)\.",
    re.I,
)


def compact_spaces(val: Any) -> str:
    return re.sub(r"\s+", " ", str(val or "")).strip()


def digest_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(65536):
            h.update(chunk)
    return h.hexdigest()


def decode_text_file(path: Path) -> str:
    blob = path.read_bytes()
    for codec in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return blob.decode(codec)
        except UnicodeDecodeError:
            continue
    return blob.decode("utf-8", errors="replace")


def canonicalize_number(raw: str) -> str:
    cleaned = (
        re.sub(r"\s+", "", raw)
        .replace("℃", "°C")
        .replace("−", "-")
        .replace("≤", "<=")
        .replace("≥", ">=")
    )
    if re.match(r"^(?:p|r|n|hr|or|rr)[=<>]", cleaned, re.I):
        return cleaned.lower()
    return cleaned.lower()


def extract_numeric_tokens(text: str) -> tuple[str, ...]:
    ordered: list[str] = []
    seen: set[str] = set()
    for match in NUMERIC_TOKEN_RE.finditer(text or ""):
        tok = canonicalize_number(match.group(0))
        if tok and tok not in seen:
            seen.add(tok)
            ordered.append(tok)
    return tuple(ordered)


def extract_citation_tokens(text: str) -> tuple[str, ...]:
    ordered: list[str] = []
    seen: set[str] = set()
    for match in CITATION_TOKEN_RE.finditer(text or ""):
        tok = compact_spaces(match.group(0))
        if tok and tok not in seen:
            seen.add(tok)
            ordered.append(tok)
    return tuple(ordered)


def scan_limitation_types(text: str) -> tuple[str, ...]:
    return tuple(lt.value for lt, _, pattern in LIMITATION_TABLE if pattern.search(text or ""))


def has_null_finding(text: str) -> bool:
    return bool(NULL_RESULT_RE.search(text or ""))


def scan_hedge_hotspots(text: str) -> tuple[HotspotHit, ...]:
    hits: list[HotspotHit] = []
    for pat_kind, regex in HOTSPOT_RULES:
        for m in regex.finditer(text or ""):
            hits.append(HotspotHit(pattern=pat_kind.value, excerpt=m.group(0)))
    return tuple(hits)


def _try_docx_lib(path: Path) -> tuple[str, str]:
    try:
        import docx  # type: ignore

        doc_obj = docx.Document(str(path))
        body = "\n\n".join(p.text.strip() for p in doc_obj.paragraphs if p.text and p.text.strip())
        return (body, "python_docx") if body else ("", "")
    except ImportError:
        return "", ""
    except Exception:  # noqa: BLE001
        return "", ""


def _try_docx_zip(path: Path) -> tuple[str, str]:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            root = ET.fromstring(zf.read("word/document.xml"))
        paras = [
            "".join(t.text or "" for t in el.iter() if t.tag.endswith("}t") or t.tag == "t").strip()
            for el in root.iter()
            if el.tag.endswith("}p") or el.tag == "p"
        ]
        joined = "\n\n".join(p for p in paras if p)
        return (joined, "zip_xml_docx") if joined else ("", "")
    except Exception:  # noqa: BLE001
        return "", ""


def _try_pdf_fitz(path: Path) -> tuple[str, str]:
    try:
        import fitz  # type: ignore

        with contextlib.redirect_stderr(io.StringIO()):
            if hasattr(fitz, "TOOLS") and hasattr(fitz.TOOLS, "mupdf_display_errors"):
                fitz.TOOLS.mupdf_display_errors(False)
            with fitz.open(str(path)) as pdf:
                joined = "\n\n".join((pg.get_text("text") or "").strip() for pg in pdf if (pg.get_text("text") or "").strip())
        return (joined, "pymupdf") if joined else ("", "")
    except ImportError:
        return "", ""
    except Exception:  # noqa: BLE001
        return "", ""


def _try_pdf_pypdf(path: Path) -> tuple[str, str]:
    try:
        from pypdf import PdfReader  # type: ignore

        with contextlib.redirect_stderr(io.StringIO()):
            reader = PdfReader(str(path), strict=False)
            joined = "\n\n".join((pg.extract_text() or "").strip() for pg in reader.pages if (pg.extract_text() or "").strip())
        return (joined, "pypdf") if joined else ("", "")
    except ImportError:
        return "", ""
    except Exception:  # noqa: BLE001
        return "", ""


def _try_pdf_cli(path: Path) -> tuple[str, str]:
    exe = shutil.which("pdftotext")
    if not exe:
        return "", ""
    try:
        proc = subprocess.run([exe, str(path), "-"], capture_output=True, timeout=15, check=False)
        return (proc.stdout.decode("utf-8", errors="replace"), "pdftotext") if (proc.returncode == 0 and proc.stdout.strip()) else ("", "")
    except Exception:  # noqa: BLE001
        return "", ""


def _try_pdf_flate(path: Path) -> tuple[str, str]:
    try:
        raw = path.read_bytes()
        if not raw.startswith(b"%PDF"):
            return "", ""
        chunks: list[str] = []
        for sm in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, flags=re.S):
            buf = sm.group(1)
            with contextlib.suppress(Exception):
                buf = zlib.decompress(buf)
            chunks.extend(m.group(1).decode("latin-1", errors="ignore") for m in re.finditer(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj", buf))
        return ("\n".join(chunks), "flate_fallback") if chunks else ("", "")
    except Exception:  # noqa: BLE001
        return "", ""


DOCX_CHAIN = (_try_docx_lib, _try_docx_zip)
PDF_CHAIN = (_try_pdf_fitz, _try_pdf_pypdf, _try_pdf_cli, _try_pdf_flate)


def _run_reader_chain(path: Path, chain: tuple, fail_tag: str) -> tuple[str, str]:
    return next(((txt, tag) for reader in chain for txt, tag in (reader(path),) if txt), ("", fail_tag))


def load_source_document(path: Path) -> tuple[str, str]:
    suffix = path.suffix.lower()
    match suffix:
        case ".docx":
            return _run_reader_chain(path, DOCX_CHAIN, "unreadable_docx")
        case ".pdf":
            if path.stat().st_size == 0:
                return "", "empty_pdf"
            return _run_reader_chain(path, PDF_CHAIN, "unreadable_pdf")
        case ".txt" | ".md" | ".tex" | ".json" | ".yaml" | ".yml" | ".csv" | ".tsv":
            return decode_text_file(path), suffix.lstrip(".")
        case _:
            return "", "unsupported_ext"


def split_clauses(paragraph: str) -> Iterator[str]:
    stripped = (paragraph or "").strip()
    if not stripped:
        return
    masked = re.sub(r"(\d)\.(\d)", r"\1@@DEC@@\2", stripped)
    masked = ABBREV_DOT_RE.sub(lambda m: m.group(0)[:-1] + "@@ABBR@@", masked)
    chunks = re.split(
        r"(?<=[。！？!?])\s*|(?<=\.)(?=\s+[A-Z0-9\u4e00-\u9fff(“\"'\[]|\s*$)",
        masked,
    )
    emitted = False
    for chunk in chunks:
        restored = chunk.replace("@@DEC@@", ".").replace("@@ABBR@@", ".").strip()
        if restored:
            emitted = True
            yield restored
    if not emitted:
        yield stripped


def segment_manuscript(
    manuscript_text: str,
    evidence_text: str,
    locked_spans: tuple[str, ...],
) -> tuple[list[ClauseRecord], dict[str, Any]]:
    ev_limit_set = set(scan_limitation_types(evidence_text))
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", (manuscript_text or "").strip()) if p.strip()]

    records: list[ClauseRecord] = []
    all_nums: list[str] = []
    all_cites: list[str] = []
    grounded_set: set[str] = set()
    suspect_set: set[str] = set()
    any_null = False
    flagged: list[dict[str, Any]] = []

    seq = 0
    for p_idx, para in enumerate(paragraphs, start=1):
        for c_idx, clause in enumerate(split_clauses(para), start=1):
            seq += 1
            nums = extract_numeric_tokens(clause)
            cites = extract_citation_tokens(clause)
            for n in nums:
                if n not in all_nums:
                    all_nums.append(n)
            for c in cites:
                if c not in all_cites:
                    all_cites.append(c)

            null_hit = has_null_finding(clause)
            any_null = any_null or null_hit

            clause_limits = scan_limitation_types(clause)
            grounded = tuple(x for x in clause_limits if x in ev_limit_set)
            suspect = tuple(x for x in clause_limits if x not in ev_limit_set)
            grounded_set.update(grounded)
            suspect_set.update(suspect)

            hits = scan_hedge_hotspots(clause)
            locked = any(sp and (sp in clause or clause in sp) for sp in locked_spans)

            rec = ClauseRecord(
                unit_id=f"U{seq:02d}",
                locator=f"P{p_idx}.{c_idx}",
                para_no=p_idx,
                clause_no=c_idx,
                text=clause,
                numeric_tokens=nums,
                citation_tokens=cites,
                contains_null_finding=null_hit,
                grounded_limits=grounded,
                suspect_ungrounded_limits=suspect,
                hotspots=hits,
                is_locked=locked,
            )
            records.append(rec)

            if hits or suspect:
                flagged.append(
                    {
                        "unit_id": rec.unit_id,
                        "locator": rec.locator,
                        "patterns": sorted({h.pattern for h in hits}),
                        "excerpts": [h.excerpt for h in hits],
                        "suspect_ungrounded_limits": list(suspect),
                        "protected": {
                            "numbers": list(nums),
                            "citations": list(cites),
                            "null_finding": null_hit,
                            "grounded_limits": list(grounded),
                            "locked": locked,
                        },
                    }
                )

    obs_guard = bool(
        {LimitationType.NON_RANDOMIZED.value, LimitationType.OBSERVATIONAL.value}
        & (ev_limit_set | grounded_set)
    )
    summary = {
        "clause_count": len(records),
        "orig_numbers": all_nums,
        "orig_citations": all_cites,
        "has_null_findings": any_null,
        "evidence_limits": sorted(ev_limit_set),
        "grounded_limits": sorted(grounded_set),
        "grounded_limit_labels": [LIMITATION_LABELS.get(k, k) for k in sorted(grounded_set)],
        "suspect_ungrounded_limits": sorted(suspect_set),
        "observational_guard": obs_guard,
        "hotspot_clause_count": len(flagged),
        "flagged_clauses": flagged,
    }
    return records, summary


def _parse_status_contract(oc: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
    spec = oc.get("status")
    if spec is None:
        return ContractStatusStyle.DW02_OBJECT.value, ()
    if isinstance(spec, list):
        vals = tuple(str(x).strip() for x in spec if str(x).strip())
        return (ContractStatusStyle.STRING_ENUM.value, vals) if vals else (ContractStatusStyle.STRING_FREE.value, ())
    if isinstance(spec, dict):
        enum_vals = spec.get("enum")
        if isinstance(enum_vals, list) and enum_vals:
            return ContractStatusStyle.STRING_ENUM.value, tuple(str(x).strip() for x in enum_vals if str(x).strip())
        if str(spec.get("type") or "").lower() == "string":
            return ContractStatusStyle.STRING_FREE.value, ()
        return ContractStatusStyle.DW02_OBJECT.value, ()
    if isinstance(spec, str):
        raw = spec.strip()
        if "|" in raw:
            vals = tuple(part.strip() for part in raw.split("|") if part.strip())
            return ContractStatusStyle.STRING_ENUM.value, vals
        if raw.lower() in ("object", "dict", "dw02"):
            return ContractStatusStyle.DW02_OBJECT.value, ()
        return ContractStatusStyle.STRING_FREE.value, ()
    return ContractStatusStyle.DW02_OBJECT.value, ()


def parse_case_envelope(case_file: Path) -> tuple[CaseEnvelope, dict[str, Any]]:
    raw_obj: dict[str, Any] = {}
    if case_file.is_file():
        try:
            loaded = json.loads(decode_text_file(case_file))
            if isinstance(loaded, dict) and loaded:
                raw_obj = loaded
        except Exception:  # noqa: BLE001
            raw_obj = {}

    if not raw_obj:
        return (
            CaseEnvelope(
                case_id="unspecified-case",
                question_id="DW02",
                instruction="",
                case_json_present=False,
            ),
            {},
        )

    oc_raw = raw_obj.get("output_contract")
    oc_dict: dict[str, Any] = {}
    if isinstance(oc_raw, dict):
        oc_dict = oc_raw
    elif isinstance(oc_raw, list):
        oc_dict = {str(k): "required" for k in oc_raw if str(k).strip()}

    st_style, allowed_st = _parse_status_contract(oc_dict)
    locks: list[str] = []
    for k in ("locked_segments", "locked_paragraphs", "preserve_verbatim", "locked_sections"):
        val = raw_obj.get(k)
        if isinstance(val, list):
            locks.extend(str(x).strip() for x in val if str(x).strip())
        elif isinstance(val, str) and val.strip():
            locks.append(val.strip())

    mats = raw_obj.get("materials")
    declared = tuple(str(m).strip() for m in mats if str(m).strip()) if isinstance(mats, list) else ()

    env = CaseEnvelope(
        case_id=str(raw_obj.get("case_id") or raw_obj.get("id") or "unspecified-case"),
        question_id=str(raw_obj.get("question_id") or "DW02"),
        instruction=str(raw_obj.get("task") or raw_obj.get("task_instruction") or raw_obj.get("instruction") or ""),
        case_json_present=True,
        output_contract=oc_dict,
        contract_keys=tuple(oc_dict.keys()),
        status_style=st_style,
        allowed_statuses=allowed_st,
        locked_spans=tuple(locks),
        has_lock_or_translation_rule=bool(locks),
        declared_materials=declared,
    )
    return env, raw_obj


def _classify_material_role(rel_path: str) -> str:
    low = rel_path.lower()
    if any(k in low for k in ("original", "manuscript", "draft", "discussion", "article", "paper")) and "evidence" not in low:
        return "manuscript"
    if any(k in low for k in ("evidence", "record", "protocol", "result", "data", "fact", "note", "source")):
        return "evidence"
    return "other"


def format_calibration_brief(index_data: dict[str, Any], byte_cap: int = 5400) -> str:
    env = index_data["case_envelope"]
    anc = index_data["anchor_inventory"]
    lines: list[str] = [
        f"# 科研稿件校准简报（`{env['case_id']}`）",
        "",
        f"- **任务类型 / 契约键**: `{env['question_id']}` | 契约键=`{env['contract_keys'] or ['case_id','result','evidence','changes','status','uncertainties']}` | 状态格式=`{env['status_style']}`",
        f"- **编辑指令摘要**: {compact_spaces(env['instruction'])[:260]}",
        f"- **待改原稿**: `{index_data['manuscript_file'] or '未提供'}`（共 `{anc['clause_count']}` 句，{len(index_data['manuscript_text'])} 字符）",
        f"- **研究记录材料**: `{', '.join(index_data['evidence_files']) or '未提供'}`",
        f"- **锁定/忠实翻译约束信号**: `{env['has_lock_or_translation_rule']}`（显式锁定片段={len(env['locked_spans'])}）",
        "",
        "## 一、刚性冻结科学锚点（改后必须 100% 保留）",
        f"- **统计数值与单位 ({len(anc['orig_numbers'])})**: `{', '.join(anc['orig_numbers'][:32])}`",
        f"- **引文标识 ({len(anc['orig_citations'])})**: `{', '.join(anc['orig_citations'][:20])}`",
        f"- **含阴性/无显著差异结果**: `{anc['has_null_findings']}`",
        f"- **材料有据的设计边界 ({len(anc['grounded_limits'])})**: `{', '.join(anc['grounded_limit_labels']) or '无显式标签'}`",
        f"- **观察性/非随机防因果过强守卫**: `{anc['observational_guard']}`",
        f"- **疑似无据局限（原稿出现但材料未载）**: `{', '.join(anc['suspect_ungrounded_limits']) or '无'}`",
        "",
        f"## 二、候选过度设防热点（共检出 {anc['hotspot_clause_count']} 句，仅供参考请结合全文判断）",
    ]
    if anc["flagged_clauses"]:
        for item in anc["flagged_clauses"][:16]:
            prot = item["protected"]
            guards: list[str] = []
            if prot["numbers"]:
                guards.append(f"数值={prot['numbers']}")
            if prot["citations"]:
                guards.append(f"引文={prot['citations']}")
            if prot["null_finding"]:
                guards.append("阴性结果")
            if prot["grounded_limits"]:
                guards.append(f"保留边界={prot['grounded_limits']}")
            if prot["locked"]:
                guards.append("锁定原样")
            lines.append(
                f"- `{item['unit_id']}` (`{item['locator']}`) | 热点=`{item['patterns']}` | "
                f"命中=`{item['excerpts'][:3]}` | 疑似无据=`{item['suspect_ungrounded_limits']}` | 同句保护=({'; '.join(guards) or '无'})"
            )
    else:
        lines.append("- 未命中启发式防御热点；请直接核对研究记录，若原稿已准确得体，保持原样（`changes=[]`）完全合法。")

    lines.append("")
    lines.append("## 三、逐句定位索引")
    for cl in index_data["clauses"][:24]:
        tag = " [锁定]" if cl["is_locked"] else ""
        lines.append(f"- `{cl['unit_id']}` (`{cl['locator']}`){tag}: {compact_spaces(cl['text'])[:180]}")

    body = "\n".join(lines).strip() + "\n"
    encoded = body.encode("utf-8")
    if len(encoded) > byte_cap:
        body = encoded[: byte_cap - 72].decode("utf-8", errors="ignore").rstrip() + "\n\n...（简报已截断，请直接阅读 `/input` 原始材料）\n"
    return body


def _degraded_status_value(env: CaseEnvelope, code: str, reason: str) -> Any:
    match env.status_style:
        case ContractStatusStyle.STRING_ENUM.value:
            allowed = list(env.allowed_statuses)
            for cand in (code, "insufficient_input", "unable_to_determine", "failed", "partial"):
                if cand in allowed:
                    return cand
            return allowed[0] if allowed else code
        case ContractStatusStyle.STRING_FREE.value:
            return code
        case _:
            return {"code": code, "reason": reason}


def scan_workspace(
    input_dir: Path,
    work_dir: Path,
    out_dir: Path,
    case_path: Path | None = None,
) -> dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    eff_dir = case_path.parent if (case_path and case_path.is_file()) else input_dir
    cpath = case_path if case_path is not None else (eff_dir / "case.json")

    dir_exists = eff_dir.is_dir()
    file_list = sorted(p for p in eff_dir.rglob("*") if p.is_file()) if dir_exists else []
    env, raw_case = parse_case_envelope(cpath)

    material_files = [p for p in file_list if p.name.lower() not in ("case.json", "task.md")]
    inline_draft = str(raw_case.get("original_text") or raw_case.get("manuscript") or raw_case.get("draft") or "").strip()

    if (not dir_exists) or (not file_list) or (not env.case_json_present and not material_files and not inline_draft):
        cause = "input_directory_missing" if not dir_exists else "empty_or_unreadable_input"
        st_code = "failed" if not dir_exists else "unable_to_determine"
        st_val = _degraded_status_value(env, st_code, f"无法执行稿件去冗扫描：{cause}")
        fallback_result: dict[str, Any] = {
            "case_id": env.case_id,
            "result": {"text": ""},
            "evidence": [],
            "changes": [],
            "status": st_val,
            "uncertainties": [
                {
                    "kind": cause,
                    "item": "/input",
                    "detail": f"缺少可用的原稿或研究记录输入（{cause}），未编造内容。",
                }
            ],
        }
        for ck in env.contract_keys:
            if ck not in fallback_result:
                fallback_result[ck] = [] if ck in ("evidence", "changes", "uncertainties") else ""
        (out_dir / "result.json").write_text(
            json.dumps(fallback_result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (work_dir / "calibration_brief.md").write_text(
            f"# 科研稿件校准简报\n\n- 状态：`{st_code}`（`{cause}`）\n",
            encoding="utf-8",
        )
        return {
            "ok": True,
            "stage": "scan",
            "status": st_code,
            "reason": cause,
            "clause_count": 0,
        }

    digests: dict[str, str] = {}
    manuscript_text = inline_draft
    manuscript_file = "case.json:inline" if inline_draft else ""
    evidence_blobs: list[str] = []
    evidence_files: list[str] = []
    task_md_body = ""
    extra_docs: dict[str, str] = {}
    unreadable: list[str] = []

    if raw_case.get("evidence_text"):
        evidence_blobs.append(str(raw_case["evidence_text"]))
        evidence_files.append("case.json:evidence_text")

    for fp in file_list:
        rel = fp.relative_to(eff_dir).as_posix()
        if any(part.startswith(".") or part == "__pycache__" for part in Path(rel).parts):
            continue
        digests[rel] = digest_file(fp)
        if fp.name.lower() == "case.json":
            continue
        content, reader_tag = load_source_document(fp)
        if not content:
            if reader_tag.startswith("unreadable") or reader_tag == "empty_pdf":
                unreadable.append(rel)
            continue
        if fp.name.lower() == "task.md":
            task_md_body = content
            continue
        role = _classify_material_role(rel)
        if role == "manuscript" and not manuscript_text:
            manuscript_text = content
            manuscript_file = rel
        elif role == "evidence":
            evidence_blobs.append(f"=== {rel} ===\n{content}")
            evidence_files.append(rel)
        else:
            extra_docs[rel] = content

    if not manuscript_text and extra_docs:
        chosen_rel, chosen_txt = max(extra_docs.items(), key=lambda kv: len(kv[1]))
        manuscript_text = chosen_txt
        manuscript_file = chosen_rel
        extra_docs.pop(chosen_rel, None)
    for rel, txt in extra_docs.items():
        evidence_blobs.append(f"=== {rel} ===\n{txt}")
        evidence_files.append(rel)

    evidence_text = "\n\n".join(evidence_blobs)
    directive_scan = "\n".join((env.instruction, task_md_body, evidence_text[:3000]))
    lock_detected = bool(env.locked_spans or LOCK_RULE_RE.search(directive_scan))
    env_dict = env.to_dict()
    env_dict["has_lock_or_translation_rule"] = lock_detected

    clauses, anchor_inv = segment_manuscript(manuscript_text, evidence_text, env.locked_spans)

    index_payload: dict[str, Any] = {
        "case_envelope": env_dict,
        "input_files": sorted(digests.keys()),
        "file_digests": digests,
        "unreadable_files": unreadable,
        "manuscript_file": manuscript_file,
        "manuscript_text": manuscript_text,
        "evidence_files": evidence_files,
        "evidence_text": evidence_text,
        "task_md_text": task_md_body,
        "clauses": [cl.to_dict() for cl in clauses],
        "anchor_inventory": anchor_inv,
    }

    (work_dir / "calibration_index.json").write_text(
        json.dumps(index_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    brief_md = format_calibration_brief(index_payload)
    (work_dir / "calibration_brief.md").write_text(brief_md, encoding="utf-8")

    return {
        "ok": True,
        "stage": "scan",
        "case_id": env.case_id,
        "manuscript_file": manuscript_file,
        "evidence_files": evidence_files,
        "clause_count": anchor_inv["clause_count"],
        "hotspot_clause_count": anchor_inv["hotspot_clause_count"],
        "orig_numbers_count": len(anchor_inv["orig_numbers"]),
        "orig_citations_count": len(anchor_inv["orig_citations"]),
        "has_null_findings": anchor_inv["has_null_findings"],
        "grounded_limits": anchor_inv["grounded_limits"],
        "brief_path": str(work_dir / "calibration_brief.md"),
        "brief_bytes": len(brief_md.encode("utf-8")),
        "next_step": "READ_BRIEF_AND_MATERIALS_THEN_AUTHOR_RESULT_JSON",
    }
