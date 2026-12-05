"""ICD-11 (MMS) code syntax checks.

Validates syntax only — whether a code exists is checked against the local
*Medical Code* table (standard "ICD-11") or the WHO ICD API.

* Stem code: 4 characters + optional ``.`` and 1-2 characters, e.g. ``1A00``,
  ``BA00.Z``, ``2C25.0``, ``8B11.5Z``. The first character is the chapter
  (1-9, A-H, J-N, P-S, V); letters I and O are never used.
* Extension code: starts with ``X``, e.g. ``XN678``, ``XA9780``, ``XS25``.
* Post-coordination cluster: stem code followed by ``&`` (extension) or ``/``
  (another stem), e.g. ``NC72.2&XJ4F1/PB11``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, List, Optional

_L = "A-HJ-NP-Z"  # letters excluding I and O
STEM_RE = re.compile(rf"^[1-9{_L}][{_L}][0-9][0-9{_L}](?:\.[0-9{_L}]{{1,2}})?$")
EXT_RE = re.compile(rf"^X[0-9{_L}]{{2,6}}$")

CHAPTERS = {
	"1": ("01", "Certain infectious or parasitic diseases"),
	"2": ("02", "Neoplasms"),
	"3": ("03", "Diseases of the blood or blood-forming organs"),
	"4": ("04", "Diseases of the immune system"),
	"5": ("05", "Endocrine, nutritional or metabolic diseases"),
	"6": ("06", "Mental, behavioural or neurodevelopmental disorders"),
	"7": ("07", "Sleep-wake disorders"),
	"8": ("08", "Diseases of the nervous system"),
	"9": ("09", "Diseases of the visual system"),
	"A": ("10", "Diseases of the ear or mastoid process"),
	"B": ("11", "Diseases of the circulatory system"),
	"C": ("12", "Diseases of the respiratory system"),
	"D": ("13", "Diseases of the digestive system"),
	"E": ("14", "Diseases of the skin"),
	"F": ("15", "Diseases of the musculoskeletal system or connective tissue"),
	"G": ("16", "Diseases of the genitourinary system"),
	"H": ("17", "Conditions related to sexual health"),
	"J": ("18", "Pregnancy, childbirth or the puerperium"),
	"K": ("19", "Certain conditions originating in the perinatal period"),
	"L": ("20", "Developmental anomalies"),
	"M": ("21", "Symptoms, signs or clinical findings, not elsewhere classified"),
	"N": ("22", "Injury, poisoning or certain other consequences of external causes"),
	"P": ("23", "External causes of morbidity or mortality"),
	"Q": ("24", "Factors influencing health status or contact with health services"),
	"R": ("25", "Codes for special purposes"),
	"S": ("26", "Supplementary Chapter Traditional Medicine Conditions"),
	"V": ("V", "Supplementary section for functioning assessment"),
	"X": ("X", "Extension Codes"),
}


@dataclass
class ParsedCode:
	raw: str
	stem: str
	parts: List[str]
	chapter: str
	chapter_title: str


class ICD11Error(ValueError):
	pass


def normalise(code: str) -> str:
	return re.sub(r"\s+", "", (code or "")).upper()


def is_stem(code: str) -> bool:
	return bool(STEM_RE.match(normalise(code)))


def is_extension(code: str) -> bool:
	return bool(EXT_RE.match(normalise(code)))


def parse(code: str) -> ParsedCode:
	raw = normalise(code)
	if not raw:
		raise ICD11Error("Empty ICD-11 code")
	parts = re.split(r"[&/]", raw)
	stem = parts[0]
	if not is_stem(stem):
		raise ICD11Error(f"'{stem}' is not a valid ICD-11 stem code")
	for i, p in enumerate(parts[1:], 1):
		if not (is_stem(p) or is_extension(p)):
			raise ICD11Error(f"'{p}' is not a valid ICD-11 stem or extension code")
	chapter, title = CHAPTERS.get(stem[0], ("?", "Unknown"))
	return ParsedCode(raw, stem, parts, chapter, title)


def is_valid(code: str) -> bool:
	try:
		parse(code)
		return True
	except ICD11Error:
		return False


def matches_prefix(code: str, prefixes: Iterable[str]) -> bool:
	"""``matches_prefix("5A11", ["5A1"]) -> True``. Used for coverage rules
	("covered only with a diabetes diagnosis") and sensitivity rules."""
	stem = normalise(code).split("&")[0].split("/")[0]
	return any(stem.startswith(normalise(p)) for p in prefixes if p)


def any_matches(codes: Iterable[str], prefixes: Iterable[str]) -> bool:
	prefixes = [p for p in prefixes if p]
	return any(matches_prefix(c, prefixes) for c in codes)


def split_prefixes(text: Optional[str]) -> List[str]:
	return [normalise(p) for p in re.split(r"[,\n;]+", text or "") if p.strip()]
