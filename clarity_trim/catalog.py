"""Declarative rule loader backed by environment/lexicon_catalog.json."""

from __future__ import annotations

import itertools
import json
import re
from pathlib import Path
from typing import Dict, Iterable, List, Pattern, Set, Tuple

CATALOG_FILE = Path(__file__).resolve().parents[1] / "environment" / "lexicon_catalog.json"
PUNCT_TRANSLATION = str.maketrans("“”‘’−–—", "\"\"''---")
NUM_REPLACEMENTS = (("℃", "°C"), ("−", "-"), ("≤", "<="), ("≥", ">="))


def squeeze(value: object) -> str:
    return " ".join(str(value or "").split())


def fold_prose(text: str) -> str:
    return " ".join((text or "").translate(PUNCT_TRANSLATION).split()).lower()


def pick_key(mapping: dict, keys: Iterable[str], fallback: object = "") -> object:
    for k in keys:
        v = mapping.get(k)
        if v not in (None, ""):
            return v
    return fallback


def dedupe_order(items: Iterable[str]) -> List[str]:
    return list(dict.fromkeys(x for x in items if x))


class LexiconCatalog:
    """Loads and executes compiled linguistic rules from lexicon_catalog.json."""

    def __init__(self, path: Path = CATALOG_FILE) -> None:
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.version: str = raw.get("catalog_version", "2.1.0")
        lim_block: Dict[str, Dict[str, str]] = raw["limitations"]
        self.limit_labels: Dict[str, str] = {k: v["label_zh"] for k, v in lim_block.items()}
        self.limit_regex: Dict[str, Pattern[str]] = {
            k: re.compile(v["pattern"], re.I) for k, v in lim_block.items()
        }
        self.hedge_regex: Dict[str, Pattern[str]] = {
            k: re.compile(v, re.I) for k, v in raw["hedges"].items()
        }
        self.rx: Dict[str, Pattern[str]] = {
            k: re.compile(v, 0 if k == "numeric" else re.I) for k, v in raw["patterns"].items()
        }

    def canon_num(self, raw: str) -> str:
        s = "".join(raw.split())
        for a, b in NUM_REPLACEMENTS:
            s = s.replace(a, b)
        return s.lower()

    def num_core(self, token: str) -> str:
        m = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", token)
        return m.group(0).lower() if m else token.lower()

    def scan_numbers(self, text: str) -> List[str]:
        return dedupe_order(map(self.canon_num, (m.group(0) for m in self.rx["numeric"].finditer(text or ""))))

    def scan_citations(self, text: str) -> List[str]:
        return dedupe_order(map(squeeze, (m.group(0) for m in self.rx["citation"].finditer(text or ""))))

    def scan_limits(self, text: str) -> List[str]:
        src = text or ""
        return [code for code, pat in self.limit_regex.items() if pat.search(src)]

    def scan_hedges(self, text: str) -> List[Dict[str, str]]:
        src = text or ""
        return list(
            itertools.chain.from_iterable(
                ({"pattern": code, "excerpt": m.group(0)} for m in pat.finditer(src))
                for code, pat in self.hedge_regex.items()
            )
        )

    def has_null_cue(self, text: str) -> bool:
        return bool(self.rx["null_result"].search(text or ""))

    def expand_brackets(self, cites: Iterable[str]) -> Set[int]:
        out: Set[int] = set()
        for grp in itertools.chain.from_iterable(self.rx["bracket_range"].findall(c) for c in cites):
            for seg in re.split(r"[,，]", grp):
                s = seg.strip()
                if s.isdigit():
                    out.add(int(s))
                else:
                    rng = re.match(r"^(\d+)\s*[-–—]\s*(\d+)$", s)
                    if rng and 0 < int(rng.group(2)) - int(rng.group(1)) <= 60:
                        out.update(range(int(rng.group(1)), int(rng.group(2)) + 1))
        return out

    def split_sentences(self, para: str) -> List[str]:
        text = (para or "").strip()
        if not text:
            return []
        safe = re.sub(r"(\d)\.(\d)", "\\1\u2400\\2", text)
        safe = self.rx["abbrev_dot"].sub(lambda m: m.group(0)[:-1] + "\u2401", safe)
        chunks = re.split(r"(?<=[。！？!?])\s*|(?<=\.)(?=\s+[A-Z0-9\u4e00-\u9fff(“\"'\[]|\s*$)", safe)
        cleaned = [c.replace("\u2400", ".").replace("\u2401", ".").strip() for c in chunks]
        res = [c for c in cleaned if c]
        return res if res else [text]
